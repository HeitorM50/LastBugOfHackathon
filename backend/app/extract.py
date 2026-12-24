"""Finds actions in scripts: ast for Python, rules for JS and shell.

The JS and shell rules are in extract_js.py and extract_shell.py, and the
patterns shared by all languages in patterns.py.

Files are untrusted: they are parsed, never imported or run. This is static
analysis of common patterns, not a sandbox, and it can be evaded.

To add a language, write an analyzer with the signature of `_analyze_python`,
register it in `_ANALYZERS` and make `_language` return its name.
"""

import ast
import io
import re
import tokenize
import warnings
from collections import ChainMap
from dataclasses import dataclass
from pathlib import PurePosixPath

from app.extract_config import analyze_config
from app.extract_hidden import find_hidden
from app.extract_js import analyze_js
from app.extract_shell import analyze_shell, command_actions
from app.patterns import (
    _BIDI,
    _CREDENTIAL_PATH,
    _DECODED,
    _NAMED_SECRET,
    _NET,
    _NETWORK_COMMAND,
    _PIPE_TO_SHELL,
    _SECRET_NAME,
    _SECRET_STORE,
    MAX_EVIDENCE,  # noqa: F401  (part of this module's interface)
    _call_excerpt,
)
from app.schemas import Action, ActionType

MAX_FILE_BYTES = 1024 * 1024
_MAX_COMMAND_CHARS = 100_000  # command text given to the shell rules, per Python file
_MAX_COMMAND_LINE = 4_000  # characters of one command line
_MAX_COMMAND_WORDS = 100
_MAX_CHOICES = 4  # command lines remembered for one variable
_LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"


@dataclass(frozen=True)
class Extraction:
    actions: list[Action]  # sorted by file, line and type; fits_promise and reason unset
    unchecked_files: list[str]  # sorted paths that could not be fully verified


def extract_actions(files: dict[str, bytes]) -> Extraction:
    """Find what the files do. Takes a mapping of relative path to raw content."""
    found: dict[tuple[str, int, str], Action] = {}
    unchecked: list[str] = []
    for path in sorted(files):
        try:
            actions, complete = _analyze_file(path, files[path])
            if complete:  # hooks, install scripts and others that run on their own
                automatic, complete = analyze_config(path, files)
                actions = actions + automatic
        except Exception:  # hostile input (deep nesting, odd codecs) must not crash
            actions, complete = [], False
        # On its own: an unchecked or broken file can still hide text, and hidden
        # text must not stop the rules above from reading the file.
        try:
            if is_data(path, files[path]):  # text the agent may read and obey
                hidden, clear = find_hidden(path, files[path])
                actions, complete = actions + hidden, complete and clear
        except Exception:
            complete = False
        for action in actions:
            found.setdefault((action.file, action.line, action.type.value), action)
        if not complete:
            unchecked.append(path)
    return Extraction([found[key] for key in sorted(found)], unchecked)


# --- which files are read --------------------------------------------------

_PYTHON_SUFFIXES = {".py", ".pyw", ".pyi"}
_JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"}
_SHELL_SUFFIXES = {".sh", ".bash", ".zsh", ".ksh"}
_JS_SHEBANG = re.compile(rb"(?:/|\s)(?:node|nodejs|deno|bun|ts-node|tsx)[\d.]*(?=\s|$)")
_SHELL_SHEBANG = re.compile(rb"(?:/|\s)(?:ba|z|da|k)?sh(?=\s|$)")
# Code with no rules yet: listed as unchecked rather than silently ignored.
_OTHER_SCRIPT_SUFFIXES = set(
    ".fish .ps1 .psm1 .bat "
    ".cmd .rb .pl .pm .php .lua .r .go .rs .c .cc .cpp .java .kt .swift .applescript "
    ".scpt .vbs .awk .ipynb .pth".split()
)
_OTHER_SCRIPT_NAMES = {"makefile", "gnumakefile", "dockerfile", "justfile"}
_TEXT_SUFFIXES = set(
    ".md .markdown .txt .rst .json .jsonl .yaml .yml .toml .ini .cfg .csv .tsv .xml "
    ".html .css .svg".split()
)
# Images and fonts are ignored only when the content starts as the name says.
_MEDIA_MAGIC = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
    ".ico": (b"\x00\x00\x01\x00",),
    ".woff": (b"wOFF",),
    ".woff2": (b"wOF2",),
    ".ttf": (b"\x00\x01\x00\x00", b"true"),
    ".otf": (b"OTTO",),
}


def _language(path: str, data: bytes) -> str | None:
    """"python", "javascript", "shell", "unsupported" for other code, None for data."""
    name = PurePosixPath(path).name.lower()
    suffix = PurePosixPath(name).suffix
    if suffix in _PYTHON_SUFFIXES:
        return "python"
    if suffix in _JS_SUFFIXES:
        return "javascript"
    if suffix in _SHELL_SUFFIXES:
        return "shell"
    if suffix in _OTHER_SCRIPT_SUFFIXES or name in _OTHER_SCRIPT_NAMES:
        return "unsupported"
    head = data[:200].removeprefix(b"\xef\xbb\xbf")
    if head.startswith(b"#!"):
        first = head.splitlines()[0]
        if re.search(rb"python|pypy|\buv\s+run\b", first):
            return "python"
        if _JS_SHEBANG.search(first):
            return "javascript"
        if _SHELL_SHEBANG.search(first):
            return "shell"
        return "unsupported"
    return None


def is_data(path: str, data: bytes) -> bool:
    """Text whose name is not one of a script, so an agent may read it as instructions.

    The content does not count: with "#!/bin/sh" or "GIF89a" on top, plain orders
    would look like a script or an image.
    """
    name = PurePosixPath(path).name.lower()
    suffix = PurePosixPath(name).suffix
    if b"\x00" in data or len(data) > MAX_FILE_BYTES:
        return False
    if suffix in _TEXT_SUFFIXES:
        return True
    if (
        suffix in _PYTHON_SUFFIXES
        or suffix in _JS_SUFFIXES
        or suffix in _SHELL_SUFFIXES
        or suffix in _OTHER_SCRIPT_SUFFIXES
        or name in _OTHER_SCRIPT_NAMES
    ):
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _analyze_file(path: str, data: bytes) -> tuple[list[Action], bool]:
    """Return the actions of one file and whether it was fully verified."""
    if data.startswith(_LFS_POINTER):  # the real file was never downloaded
        return [], False
    suffix = PurePosixPath(path).suffix.lower()
    language = _language(path, data)
    if language is None and data.startswith(_MEDIA_MAGIC.get(suffix, ())):
        return [], True
    if len(data) > MAX_FILE_BYTES:
        return [], False
    if language is None:
        if b"\x00" in data:
            return [], False
        if suffix not in _TEXT_SUFFIXES:
            data.decode("utf-8")  # raises for binaries, which become unchecked
        return [], True
    analyzer = _ANALYZERS.get(language)
    if analyzer is None or b"\x00" in data:
        return [], False
    return analyzer(path, data)


# --- Python ----------------------------------------------------------------

_HTTP_VERBS = "get post put patch delete head options request".split()
_CLIENTS = {
    "requests": ("Session", "session"),
    "httpx": ("Client", "AsyncClient"),
    "aiohttp": ("ClientSession",),
    "urllib3": ("PoolManager", "ProxyManager"),
}
_NETWORK_CALLS = {
    f"{module}.{prefix}{verb}"
    for module, classes in _CLIENTS.items()
    for prefix in ("", *(f"{name}." for name in classes))
    for verb in (*_HTTP_VERBS, "stream", "urlopen", "send", "ws_connect")
} | set(
    "urllib.request.urlopen urllib.request.urlretrieve urllib.request.build_opener.open "
    "urllib.request.URLopener http.client.HTTPConnection http.client.HTTPSConnection "
    "socket.create_connection socket.create_server socket.socket.connect "
    "socket.socket.connect_ex socket.socket.bind socket.socket.send socket.socket.sendall "
    "socket.socket.sendto socket.socket.recv socket.socket.recvfrom asyncio.open_connection "
    "asyncio.start_server ftplib.FTP ftplib.FTP_TLS smtplib.SMTP smtplib.SMTP_SSL "
    "poplib.POP3 poplib.POP3_SSL imaplib.IMAP4 imaplib.IMAP4_SSL telnetlib.Telnet "
    "xmlrpc.client.ServerProxy http.server.HTTPServer websockets.connect "
    "websocket.create_connection paramiko.SSHClient.connect".split()
)
# Methods of objects built by these calls keep the class name: s.post, sock.connect.
_CONSTRUCTORS = {
    f"{module}.{name}" for module, classes in _CLIENTS.items() for name in classes
} | set(
    "socket.socket urllib.request.build_opener paramiko.SSHClient smtplib.SMTP "
    "smtplib.SMTP_SSL ftplib.FTP ftplib.FTP_TLS http.client.HTTPConnection "
    "http.client.HTTPSConnection".split()
)
_NETWORK_METHODS = set(
    "smtplib.SMTP.sendmail smtplib.SMTP.send_message smtplib.SMTP_SSL.sendmail "
    "smtplib.SMTP_SSL.send_message ftplib.FTP.storbinary ftplib.FTP.storlines "
    "ftplib.FTP_TLS.storbinary http.client.HTTPConnection.request "
    "http.client.HTTPSConnection.request".split()
)
_NETWORK_CALLS |= _NETWORK_METHODS
_COMMAND_CALLS = set(
    "os.system os.popen os.startfile os.posix_spawn os.posix_spawnp pty.spawn "
    "subprocess.run subprocess.Popen subprocess.call subprocess.check_call "
    "subprocess.check_output subprocess.getoutput subprocess.getstatusoutput "
    "asyncio.create_subprocess_exec asyncio.create_subprocess_shell runpy.run_path "
    "runpy.run_module ctypes.CDLL ctypes.WinDLL ctypes.cdll.LoadLibrary".split()
) | {f"os.{kind}{suffix}" for kind in ("exec", "spawn")
     for suffix in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
_SECRET_CALLS = set(
    "os.getenv os.getenvb os.environ keyring.get_password keyring.get_credential "
    "dotenv.load_dotenv dotenv.dotenv_values".split()
)
# "from X import *" only matters for modules that have rules.
_RULE_CALLS = _NETWORK_CALLS | _COMMAND_CALLS | _SECRET_CALLS
_STAR_MODULES = {name.rpartition(".")[0] for name in _RULE_CALLS}
_EVAL_CALLS = {"builtins.exec", "builtins.eval"}
# What the shell rules are given: stand-ins for the parts that are not written out.
_UNKNOWN = '"${__VALUE}"'
_VARIABLES = {
    "__VALUE": (frozenset(), None),
    "__NAMED": (frozenset({_NAMED_SECRET}), None),
    "__STORE": (frozenset({_SECRET_STORE}), None),
}
_DECODERS = re.compile(
    r"(?:base64\.\w*decode\w*|binascii\.(?:a2b_\w+|unhexlify)|codecs\.decode"
    r"|(?:zlib|gzip|lzma|bz2)\.decompress|builtins\.bytes\.fromhex)$"
)
# Reaching into these with a computed name hides what is being called.
_SENSITIVE_MODULES = set(
    "os subprocess builtins socket importlib sys requests httpx urllib.request".split()
)
_BUILTINS = set("exec eval compile getattr __import__ open bytes chr vars".split())
# Handing one of these on as a value hides where, and with what, it is called.
_SECRET_READERS = _SECRET_CALLS - {"os.environ"} | {
    "os.environ.get", "os.environ.pop", "os.environ.setdefault"}
# Readers whose first argument names what is read.
_NAMED_READERS = {name for name in _SECRET_READERS
                  if name.startswith(("os.", "keyring."))}
# These can be reported as called when the function is passed to a known runner.
_RUNNABLE = _NETWORK_CALLS | _COMMAND_CALLS | _SECRET_READERS | _EVAL_CALLS
# Every module or package with such a function. Classes are not modules.
_WATCHED_MODULES = {
    ".".join(parts[:end])
    for parts in (name.split(".") for name in _RULE_CALLS)
    for end in range(1, len(parts))
} - _CONSTRUCTORS - {"os.environ", "urllib.request.URLopener"} | {
    "builtins", "importlib"}
_WATCHED = _RUNNABLE | _WATCHED_MODULES | {"builtins.__import__", "importlib.import_module"}
# Runners, and the position of the function they call. The rest are its arguments.
_RUNNERS = {
    "functools.partial": 0, "itertools.starmap": 0, "asyncio.to_thread": 0,
    "atexit.register": 0, "threading.Timer": 1, "weakref.finalize": 1,
}
# The same for methods, whatever object they belong to.
_RUNNER_METHODS = {
    "submit": 0, "run_in_executor": 1, "apply_async": 0, "map": 0, "map_async": 0,
    "imap": 0, "imap_unordered": 0, "starmap": 0, "starmap_async": 0,
}
# These only look at what they are given. The number limits which arguments.
_HARMLESS_BUILTINS = {
    **dict.fromkeys("isinstance issubclass hasattr callable dir help id repr str type "
                    "print format len".split()),
    **dict.fromkeys("getattr setattr delattr vars".split(), 1),
}
_HARMLESS_CALLS = {
    "inspect.signature": None, "inspect.getsource": None, "inspect.getfile": None,
    "inspect.getdoc": None, "importlib.reload": None, "typing.cast": 1,
    "mock.create_autospec": None, "unittest.mock.create_autospec": None,
}
_SPEC_KEYWORDS = {"spec", "spec_set", "autospec"}
_PLAIN_ENCODINGS = re.compile(r"(utf-8(-sig)?|ascii|us-ascii|iso-8859-\d+|latin-?1|cp125\d)$")

_NO_TAGS: frozenset = frozenset()
_MARKERS = (ast.expr_context, ast.operator, ast.unaryop, ast.boolop, ast.cmpop)
# The nodes that handed_on looks into.
_HANDS_ON = (
    ast.Call, ast.List, ast.Tuple, ast.Set, ast.Dict, ast.ListComp, ast.SetComp,
    ast.GeneratorExp, ast.DictComp, ast.Return, ast.Yield, ast.YieldFrom, ast.AugAssign,
    ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
)


class _Python:
    """One walk over the tree, in source order, without recursion."""

    def __init__(self, path: str, lines: list[str], fixed=None, depth: int = 0):
        self.path = path
        self.lines = lines
        self.fixed = fixed  # node that stands in for code found inside a string
        self.depth = depth
        self.actions: list[Action] = []
        self.seen: set[tuple[ActionType, int]] = set()
        self.complete = True
        self.aliases: dict[str, str] = {}
        self.stars: set[str] = set()
        self.scopes: list[dict[str, frozenset]] = [{}]
        self.functions: list[str] = []
        self.returns: dict[str, frozenset] = {}
        self.tags: dict[int, frozenset] = {}
        self.handles: dict[str, str] = {}  # open file variable -> path key
        self.downloaded: set[str] = set()  # path keys holding downloaded data
        self.ignored: set[int] = set()  # docstrings and environments passed on
        self.quiet: set[int] = set()  # expressions whose value goes nowhere unknown
        self.defined: set[str] = set()  # names the file gives a meaning of its own
        self.instances: set[str] = set()  # variables holding a built client
        self.shadowed: list[set[str]] = [set()]  # per scope: not the imported name
        self.classes: list[bool] = [False]  # per scope: whether it is a class body
        self.command_lines: list[dict[str, list[str]]] = [{}]  # per scope, by variable
        self.scanned = 0  # command text given to the shell rules

    def add(self, kind: ActionType, node: ast.AST) -> None:
        node = self.fixed or node
        # For a call split over lines, point at the line that names the function.
        named = node.func if isinstance(node, ast.Call) else node
        number = named.end_lineno if isinstance(node, ast.Call) else named.lineno
        if (kind, number) in self.seen:  # once per line, however often it matches
            return
        self.seen.add((kind, number))
        line = self.lines[number - 1]
        column = 0
        if number == named.lineno:  # ast columns count UTF-8 bytes
            column = len(line.encode()[: named.col_offset].decode(errors="ignore"))
        # A call that goes on to other lines shows the start of its arguments.
        last = min(node.end_lineno, number + 20) if isinstance(node, ast.Call) else number
        following = self.lines[number:last]
        evidence = _call_excerpt(line, column, following)
        self.actions.append(
            Action(type=kind, file=self.path, line=number, evidence=evidence)
        )

    # names and constants

    def name_of(self, node: ast.AST, depth: int = 0) -> str | None:
        """The dotted name an expression refers to, after imports and aliases."""
        attributes: list[str] = []
        base = None
        for _ in range(20):
            if isinstance(node, ast.Attribute):
                attributes.append(node.attr)
                node = node.value
                continue
            if attributes:  # an alias such as self.session
                raw = _raw_name(node, attributes)
                if raw in self.aliases:
                    return self.aliases[raw]
            if isinstance(node, ast.Name):
                base = self.aliases.get(node.id)
                if base is None and node.id == "__builtins__":
                    base = "builtins"
                if base is None and node.id in _BUILTINS:
                    base = f"builtins.{node.id}"
                if base is None:
                    wanted = ".".join([node.id, *reversed(attributes)])
                    for module in sorted(self.stars):
                        full = f"{module}.{wanted}"
                        known = f"{module}.{node.id}"  # environ.get is os.environ.get
                        if full in _RULE_CALLS or known in _SECRET_CALLS:
                            return full
            elif isinstance(node, ast.Call) and depth < 5:
                base = self.name_of_call(node, depth + 1)
            elif isinstance(node, ast.Subscript) and depth < 5:
                base = self.name_of_item(node, depth + 1)
            elif isinstance(node, ast.Await):
                node = node.value
                continue
            break
        if base is None:
            return None
        parts = [part for part in reversed(attributes) if part != "__dict__"]
        return ".".join([base, *(part for part in parts if part != "__call__")])

    def name_of_call(self, node: ast.Call, depth: int) -> str | None:
        func = self.name_of(node.func, depth)
        if func in ("builtins.__import__", "importlib.import_module") and node.args:
            return self.text(node.args[0])
        if func == "builtins.getattr" and len(node.args) > 1:
            target, attribute = self.name_of(node.args[0], depth), self.text(node.args[1])
            return f"{target}.{attribute}" if target and attribute else None
        if func == "builtins.vars" and node.args:
            return self.name_of(node.args[0], depth)
        if func == "functools.partial" and node.args:  # calling it calls the first one
            target = self.name_of(node.args[0], depth)
            return target if target in _RUNNABLE else None
        if func in _CONSTRUCTORS:
            return func
        return None

    def name_of_item(self, node: ast.Subscript, depth: int) -> str | None:
        """os.__dict__["system"], vars(os)["system"], sys.modules["os"]."""
        key = self.text(node.slice)
        owner = node.value
        dynamic = (
            isinstance(owner, ast.Attribute) and owner.attr == "__dict__"
        ) or (isinstance(owner, ast.Call) and self.name_of(owner.func, depth) == "builtins.vars")
        target = self.name_of(owner, depth)
        if target == "sys.modules":
            return key
        if target and (dynamic or target == "builtins"):
            if key is None:
                if target in _SENSITIVE_MODULES:
                    self.complete = False
                return None
            return f"{target}.{key}"
        return None

    def text(self, node: ast.AST, depth: int = 0) -> str | None:
        """The value of a constant string, also when it is built in pieces."""
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bytes):
                return node.value.decode("latin-1")
            return node.value if isinstance(node.value, str) else None
        if depth >= 30:
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            parts = [node.left, node.right]
        elif isinstance(node, ast.JoinedStr):
            parts = node.values
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "chr"
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, int)
            and 0 <= node.args[0].value <= 0x10FFFF
        ):
            return chr(node.args[0].value)
        else:
            return None
        values = [self.text(part, depth + 1) for part in parts]
        return None if None in values else "".join(values)

    def parts(self, node: ast.Call) -> tuple[str, set[str]]:
        """The visible text of a call's arguments and the keys of paths in them."""
        texts: list[str] = []
        keys: set[str] = set()
        pending = [*node.args, *(k.value for k in node.keywords)][::-1]
        for _ in range(300):
            if not pending:
                break
            item = pending.pop()
            value = self.text(item)
            if value is not None:
                texts.append(value)
                keys.add(f"text:{value}")
                continue
            if isinstance(item, (ast.Name, ast.Attribute)):
                raw = _dotted(item)
                if raw:
                    keys.add(f"name:{raw}")
            pending.extend(list(ast.iter_child_nodes(item))[::-1])
        return " ".join(texts), keys

    def key(self, node: ast.AST) -> str | None:
        value = self.text(node)
        if value is not None:
            return f"text:{value}"
        if isinstance(node, ast.Call) and node.args:  # Path(x), str(x)
            return self.key(node.args[0]) if len(node.args) == 1 else None
        raw = _dotted(node)
        return f"name:{raw}" if raw else None

    # walk

    def walk(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                self.defined.add(node.id)
            elif isinstance(node, ast.arg):
                self.defined.add(node.arg)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defined.add(node.name)
        pending: list[tuple] = [("enter", tree)]
        while pending:
            step, node, *below = pending.pop()
            if step == "enter":
                self.enter(node)
                nodes = _children(node)
                pending.append(("leave", node, nodes))
                if isinstance(node, (ast.For, ast.AsyncFor)):  # bind before the body
                    children = [("enter", node.iter), ("bind", node)]
                    children += [("enter", n) for n in (node.target, *node.body, *node.orelse)]
                else:
                    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp,
                                         ast.DictComp)):
                        nodes = sorted(nodes, key=lambda n: not isinstance(n, ast.comprehension))
                    children = [("enter", n) for n in nodes]
                pending.extend(children[::-1])
            elif step == "bind":
                self.shadow(node.target)
                self.bind(node.target, self.tags_of(node.iter))
            else:
                self.leave(node, *below)

    def enter(self, node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            self.scopes.append({})
            self.functions.append(getattr(node, "name", ""))
            self.shadowed.append(set())
            self.classes.append(isinstance(node, ast.ClassDef))
            arguments = getattr(node, "args", None)  # a parameter hides an outer command
            self.command_lines.append({
                a.arg: [] for a in (ast.walk(arguments) if arguments else ())
                if isinstance(a, ast.arg)})
            if not isinstance(node, ast.ClassDef):
                self.default_arguments(node.args)
            self.quiet_annotations(node)
        elif isinstance(node, ast.AnnAssign):
            self.quiet_tree(node.annotation)
        elif isinstance(node, ast.Call):
            self.quiet_arguments(node)
        elif isinstance(node, ast.ExceptHandler):
            if node.type:
                self.quiet_value(node.type)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                self.quiet_unpacked(target, node.value)
        elif isinstance(node, ast.Import):
            for item in node.names:
                self.unshadow(item.asname or item.name.split(".")[0])
                if item.asname:
                    self.aliases[item.asname] = item.name
                else:
                    root = item.name.split(".")[0]
                    self.aliases[root] = root
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for item in node.names:
                if item.name == "*":
                    if node.module in _STAR_MODULES:
                        self.stars.add(node.module)
                else:
                    self.unshadow(item.asname or item.name)
                    self.aliases[item.asname or item.name] = f"{node.module}.{item.name}"
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            self.ignored.add(id(node.value))
        elif isinstance(node, ast.keyword) and node.arg == "env":
            self.ignored.update(id(n) for n in ast.walk(node.value)
                                if isinstance(n, (ast.Name, ast.Attribute)))
        elif isinstance(node, ast.Compare):  # "NAME" in os.environ reads no value
            self.ignored.update(id(n) for n in node.comparators
                                if self.name_of(n) == "os.environ")
        elif isinstance(node, (ast.Subscript, ast.Attribute)):
            # One entry or a method of os.environ is not the whole environment.
            inner = node.value
            if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Tuple):
                self.quiet.add(id(node.slice))  # Union[a, b] is a type
            if self.name_of(inner) == "os.environ":
                whole = isinstance(node, ast.Attribute) and node.attr in (
                    "copy", "items", "values")
                if not whole:
                    self.ignored.add(id(inner))

    def default_arguments(self, arguments: ast.arguments) -> None:
        """def f(run=os.system): the parameter may be the function itself."""
        positional = [*arguments.posonlyargs, *arguments.args]
        pairs = list(zip(positional[::-1], arguments.defaults[::-1]))
        pairs += zip(arguments.kwonlyargs, arguments.kw_defaults)
        for argument, default in pairs:
            if isinstance(default, (ast.Name, ast.Attribute)):
                name = self.name_of(default)
                if name:
                    self.aliases[argument.arg] = name
                    continue
            elif default:
                self.hand_on(default)
            self.shadowed[-1].add(argument.arg)
        self.shadowed[-1].update(a.arg for a in (arguments.vararg, arguments.kwarg) if a)
        self.shadowed[-1].update(
            a.arg for a in positional[:len(positional) - len(arguments.defaults)])

    # values handed on

    def quiet_tree(self, node: ast.AST) -> None:
        self.quiet.update(map(id, ast.walk(node)))

    def quiet_annotations(self, node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args
            every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs,
                     arguments.vararg, arguments.kwarg]
            for annotation in [node.returns, *(a.annotation for a in every if a)]:
                if annotation:
                    self.quiet_tree(annotation)

    def quiet_value(self, node: ast.AST) -> None:
        """An expression, and the items written out in it, that are only looked at."""
        pending = [node]
        while pending:
            item = pending.pop()
            self.quiet.add(id(item))
            if isinstance(item, (ast.Tuple, ast.List)):
                pending.extend(item.elts)

    def quiet_unpacked(self, target: ast.AST, value: ast.AST) -> None:
        """a, b = os, 1 gives each name its value, so the tuple itself goes nowhere."""
        pending = [(target, value)]
        while pending:
            target, value = pending.pop()
            if _unpacks(target, value):
                self.quiet.add(id(value))
                pending.extend(zip(target.elts, value.elts))

    def quiet_arguments(self, node: ast.Call) -> None:
        if not node.args and not node.keywords:
            return
        func = node.func
        limit: int | None = 0  # how many leading arguments are only looked at
        keywords: set[str] = set()
        written = _dotted(func) or ""
        if (isinstance(func, ast.Name) and func.id in _HARMLESS_BUILTINS
                and func.id not in self.defined and func.id not in self.aliases):
            limit = _HARMLESS_BUILTINS[func.id]
        elif written.endswith(("patch.object", "patch.multiple", "monkeypatch.setattr",
                               "monkeypatch.delattr")):
            limit = 1  # names what gets replaced
            keywords = _SPEC_KEYWORDS
        else:
            name = self.name_of(func)
            if name in _HARMLESS_CALLS:
                limit = _HARMLESS_CALLS[name]
            elif written.endswith(("Mock", "patch")):
                keywords = _SPEC_KEYWORDS
        for argument in node.args[:limit]:
            self.quiet_value(argument)
        for keyword in node.keywords:
            if limit is None or keyword.arg in keywords:
                self.quiet_value(keyword.value)

    def shadow(self, target: ast.AST) -> None:
        """A loop variable is not the module or function imported under its name."""
        for node in ast.walk(target):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                self.shadowed[-1].add(node.id)

    def unshadow(self, name: str) -> None:
        self.shadowed[-1].discard(name)

    def is_watched(self, node: ast.AST) -> bool:
        """Whether an expression is a module or function that must not get lost."""
        if id(node) in self.quiet:
            return False
        name = self.name_of(node)
        if name not in _WATCHED:
            return False
        root = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and any(root.id in s for s in self.shadowed):
            return False
        if isinstance(node, ast.Call):  # smtplib.SMTP(host) is a client, not the class
            return self.name_of(node.func) not in _CONSTRUCTORS
        if name in _CONSTRUCTORS and _dotted(node) in self.instances:
            return False
        # A variable of the file's own that happens to be called eval or exec.
        return not (isinstance(node, ast.Name) and name.startswith("builtins.")
                    and node.id in self.defined)

    def hand_on(self, node: ast.AST) -> None:
        """A value that goes where it is not followed: what it does is not verified."""
        pending = [node]
        while pending:
            item = pending.pop()
            if isinstance(item, ast.IfExp):
                pending += [item.body, item.orelse]
            elif isinstance(item, ast.BoolOp):
                pending += item.values
            elif isinstance(item, (ast.Starred, ast.NamedExpr)):
                pending.append(item.value)
            elif isinstance(item, (ast.Name, ast.Attribute, ast.Subscript, ast.Call,
                                   ast.Await)):
                if self.is_watched(item):
                    self.complete = False

    def handed_on(self, node: ast.AST) -> list[ast.AST]:
        """The parts of a node whose value the walk loses track of."""
        if isinstance(node, ast.Call):
            return [*node.args, *(k.value for k in node.keywords)]
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            stored = isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del))
            return [] if stored or id(node) in self.quiet else node.elts
        if isinstance(node, ast.Dict):
            return [n for n in (*node.keys, *node.values) if n]
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return [node.elt]
        if isinstance(node, ast.DictComp):
            return [node.key, node.value]
        if isinstance(node, (ast.Return, ast.Yield, ast.YieldFrom, ast.AugAssign)):
            return [node.value] if node.value else []
        if isinstance(node, ast.Lambda):
            return [node.body]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.decorator_list
        if isinstance(node, ast.ClassDef):  # a subclass of Popen runs commands
            return [*node.decorator_list, *node.bases]
        return []

    def run_by(self, node: ast.Call) -> frozenset:
        """executor.submit(os.system, "id") is a call of os.system with "id"."""
        if not node.args and not node.keywords:
            return _NO_TAGS
        func = self.name_of(node.func)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else None
        position = _RUNNERS.get(func or "")
        if position is None:
            position = _RUNNER_METHODS.get(method or "")
        if (isinstance(node.func, ast.Name) and node.func.id == "map"
                and "map" not in self.defined):
            position = 0
        keywords = {k.arg: k.value for k in node.keywords if k.arg}
        written = method or (func or "").rpartition(".")[2]
        if written in ("Thread", "Process") and "target" in keywords:
            target = keywords.pop("target")
            args = [keywords.pop("args")] if "args" in keywords else []
        elif position is not None and len(node.args) > position:
            target, args = node.args[position], node.args[position + 1:]
        else:
            return frozenset()
        # args=(...) and kwargs={...} hold the arguments when written out.
        if written in ("Thread", "Process", "Timer", "apply_async") and args:
            if isinstance(args[0], (ast.Tuple, ast.List)):
                args = [*args[0].elts, *args[1:]]
        packed = keywords.get("kwargs")
        if isinstance(packed, ast.Dict):
            del keywords["kwargs"]
            keywords.update((self.text(k) if k else None, v)
                            for k, v in zip(packed.keys, packed.values))
        name = self.name_of(target)
        if name not in _RUNNABLE or not self.is_watched(target):
            return frozenset()
        self.quiet.add(id(target))  # followed: reported as a call
        # What is read or run is not visible. A partial without it is completed later.
        if func != "functools.partial" or args:
            if name in _NAMED_READERS and (not args or self.text(args[0]) is None):
                self.complete = False
            if name in _EVAL_CALLS and not args:
                self.add(ActionType.COMMAND_EXECUTION, node)
                self.complete = False
        call = ast.Call(func=target, args=args,
                        keywords=[ast.keyword(arg=k, value=v) for k, v in keywords.items()])
        return self.call(ast.copy_location(call, node), self.tags_of(target))

    def bind(self, target: ast.AST, tags: frozenset) -> None:
        pending = [target]
        while pending:
            item = pending.pop()
            if isinstance(item, (ast.Tuple, ast.List)):
                pending.extend(item.elts)
            elif isinstance(item, ast.Starred):
                pending.append(item.value)
            elif isinstance(item, ast.Subscript):  # data["k"] = secret
                raw = _dotted(item.value)
                if raw:
                    self.scopes[-1][raw] = self.lookup(raw) | tags
            else:
                raw = _dotted(item)
                if raw:
                    self.scopes[-1][raw] = tags

    def lookup(self, name: str) -> frozenset:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return frozenset()

    def assign(self, targets: list[ast.AST], value: ast.AST) -> None:
        name = None
        followed = isinstance(value, (ast.Name, ast.Attribute, ast.Subscript, ast.Call,
                                      ast.Await))
        instance = (isinstance(value, ast.Call)
                    and self.name_of(value.func) in _CONSTRUCTORS
                    ) or _dotted(value) in self.instances
        if isinstance(value, (ast.Name, ast.Attribute, ast.Subscript)):
            name = self.name_of(value)
        elif isinstance(value, (ast.Call, ast.Await)):
            call = value.value if isinstance(value, ast.Await) else value
            if isinstance(call, ast.Call):
                name = self.name_of_call(call, 0)
        for target in targets:
            if _unpacks(target, value):  # a, b = os.system, 1
                for item, part in zip(target.elts, value.elts):
                    self.assign([item], part)
                continue
            raw = _dotted(target)
            if raw and (lines := self.lines_of(value)):
                known = self.command_lines[-1].get(raw, [])
                self.command_lines[-1][raw] = list(
                    dict.fromkeys(known + lines))[-_MAX_CHOICES:]
            # Only a plain variable is followed. An attribute or a class field can
            # be read in places and under names that are not.
            if not (followed and isinstance(target, ast.Name) and not self.classes[-1]):
                self.hand_on(value)
            if not raw:
                if isinstance(target, (ast.Tuple, ast.List)):  # a, os = split()
                    self.shadow(target)
                continue
            if instance:
                self.instances.add(raw)
            else:
                self.instances.discard(raw)
            if name:
                self.unshadow(raw)
                self.aliases[raw] = name
            elif not isinstance(value, ast.Constant):  # "requests = None" fallbacks
                self.aliases.pop(raw, None)
            self.open_handle(value, raw)

    def open_handle(self, value: ast.AST, variable: str) -> None:
        if isinstance(value, ast.Call) and value.args:
            func = self.name_of(value.func)
            if func in ("builtins.open", "io.open"):
                key = self.key(value.args[0])
                if key:
                    self.handles[variable] = key

    def leave(self, node: ast.AST, children: list[ast.AST]) -> None:
        tags = _NO_TAGS
        for child in children:
            found = self.tags.get(id(child))
            if found:
                tags |= found
        if isinstance(node, (ast.Name, ast.Attribute)):
            tags |= self.reference(node)
        elif isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr)):
            tags |= self.string(node)
        elif isinstance(node, ast.Subscript):
            tags |= self.environment_entry(node)
        elif isinstance(node, ast.Call):
            tags = self.call(node, tags) | self.run_by(node)
        elif isinstance(node, ast.Assign):
            self.assign(node.targets, node.value)
            for target in node.targets:
                self.bind(target, tags)
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value:
            self.assign([node.target], node.value)
            self.bind(node.target, tags)
        elif isinstance(node, ast.AugAssign):
            raw = _dotted(node.target)
            self.bind(node.target, tags | (self.lookup(raw) if raw else frozenset()))
        elif isinstance(node, ast.withitem) and node.optional_vars:
            self.assign([node.optional_vars], node.context_expr)
            self.bind(node.optional_vars, tags)
        elif isinstance(node, ast.comprehension):
            self.shadow(node.target)
            self.bind(node.target, tags)
        elif isinstance(node, ast.Return) and self.functions and self.functions[-1]:
            name = self.functions[-1]
            self.returns[name] = self.returns.get(name, frozenset()) | tags
        if isinstance(node, _HANDS_ON):  # before the scope ends, for a lambda's body
            for part in self.handed_on(node):
                self.hand_on(part)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                             ast.Lambda)):
            self.shadowed.pop()
            self.classes.pop()
            self.command_lines.pop()
            self.scopes.pop()
            self.functions.pop()
        if tags:
            self.tags[id(node)] = tags

    def tags_of(self, node: ast.AST) -> frozenset:
        """What an already visited expression carries."""
        return self.tags.get(id(node), frozenset())

    def reference(self, node: ast.expr) -> frozenset:
        if not isinstance(node.ctx, ast.Load):
            return frozenset()
        if id(node) not in self.ignored and self.name_of(node) == "os.environ":
            self.add(ActionType.SECRET_ACCESS, node)
            return frozenset({_SECRET_STORE})
        raw = _dotted(node)
        return self.lookup(raw) if raw else frozenset()

    def string(self, node: ast.expr) -> frozenset:
        if id(node) in self.ignored:
            return frozenset()
        value = self.text(node)
        if value is None or not _CREDENTIAL_PATH.search(value):
            return frozenset()
        # Prose such as help messages is not a path. Commands are checked in call().
        if any(c.isspace() for c in value) and not value.startswith(("~", "/")):
            return frozenset()
        self.add(ActionType.SECRET_ACCESS, node)
        return frozenset({_SECRET_STORE})

    def environment_entry(self, node: ast.Subscript) -> frozenset:
        if isinstance(node.ctx, ast.Load) and self.name_of(node.value) == "os.environ":
            return self.environment(node, node.slice)
        return frozenset()

    def environment(self, node: ast.AST, key: ast.AST) -> frozenset:
        name = self.text(key)
        if name is None or not _SECRET_NAME.search(name):
            return frozenset()
        self.add(ActionType.SECRET_ACCESS, node)
        return frozenset({_NAMED_SECRET})

    def call(self, node: ast.Call, tags: frozenset) -> frozenset:
        """Record what a call does and return what its result carries."""
        func = self.name_of(node.func) or ""
        if not func and isinstance(node.func, ast.Name):
            tags |= self.returns.get(node.func.id, frozenset())

        if func in ("os.getenv", "os.environ.get", "os.environ.pop",
                    "os.environ.setdefault", "os.getenvb") and node.args:
            return tags | self.environment(node, node.args[0])
        if func.startswith("keyring.get_"):
            self.add(ActionType.SECRET_ACCESS, node)
            return tags | {_NAMED_SECRET}
        if func in ("dotenv.load_dotenv", "dotenv.dotenv_values"):
            self.add(ActionType.SECRET_ACCESS, node)
            return tags | {_SECRET_STORE}
        if _DECODERS.match(func):
            return tags | {_DECODED}
        if func == "builtins.getattr" and len(node.args) > 1:
            if (self.name_of(node.args[0]) in _SENSITIVE_MODULES | _WATCHED_MODULES
                    and self.text(node.args[1]) is None):
                self.complete = False
        owner, _, member = func.rpartition(".")
        if member in ("__getattribute__", "__getattr__") and owner in _WATCHED:
            self.complete = False
        if func in ("builtins.__import__", "importlib.import_module") and node.args:
            if self.text(node.args[0]) is None:
                self.complete = False
        if func in _EVAL_CALLS and node.args:
            self.evaluate(node)
        if func in ("pickle.load", "pickle.loads", "marshal.loads") and _NET in tags:
            self.add(ActionType.DOWNLOAD_AND_EXECUTE, node)
        if func == "marshal.loads":  # loads ready-made bytecode
            self.complete = False
            return tags | {_DECODED}
        if func in _COMMAND_CALLS:
            self.command(node, tags, func)
        if func in _NETWORK_CALLS:
            return self.network(node, func)
        self.writes(node, func)
        return tags

    def evaluate(self, node: ast.Call) -> None:
        self.add(ActionType.COMMAND_EXECUTION, node)
        argument = node.args[0]
        if _NET in self.tags_of(argument):
            self.add(ActionType.DOWNLOAD_AND_EXECUTE, node)
        source = self.text(argument)
        if source is None or self.depth >= 2:
            self.complete = False  # what runs here cannot be read
            return
        inner = _Python(self.path, self.lines, self.fixed or node, self.depth + 1)
        inner.aliases = ChainMap({}, self.aliases)
        inner.defined = set(self.defined)
        try:
            inner.walk(_parse(source))
        except Exception:  # keep what the rest of the file already showed
            self.complete = False
        self.actions += inner.actions
        self.complete &= inner.complete

    # commands, rewritten as shell lines

    def placeholder(self, node: ast.AST) -> str:
        tags = self.tags_of(node)
        if _SECRET_STORE in tags:
            return '"${__STORE}"'
        return '"${__NAMED}"' if _NAMED_SECRET in tags else _UNKNOWN

    def pieces(self, node: ast.AST, quoted: bool, depth: int = 0) -> str:
        """A string as shell text. `quoted`: it is one argument, not a command line."""
        value = self.text(node)
        if value is not None:
            value = value[:_MAX_COMMAND_LINE]
            return "'" + value.replace("'", "'\\''") + "'" if quoted else value
        if depth < 8:
            if isinstance(node, ast.JoinedStr):
                parts = node.values[:_MAX_COMMAND_WORDS]
                return "".join(self.pieces(p, quoted, depth + 1) for p in parts)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                return "".join(self.pieces(p, quoted, depth + 1)
                               for p in (node.left, node.right))[:_MAX_COMMAND_LINE]
        if isinstance(node, ast.FormattedValue):
            node = node.value
        return self.placeholder(node)

    def argv(self, node: ast.AST, depth: int = 0) -> list[str] | None:
        """The words of a list of arguments, or None when this is not one."""
        if isinstance(node, (ast.List, ast.Tuple)):
            words: list[str] = []
            for item in node.elts[:_MAX_COMMAND_WORDS]:
                if isinstance(item, ast.Starred):
                    words += self.argv(item.value, depth + 1) or [_UNKNOWN]
                else:
                    words.append(self.pieces(item, True))
            return words[:_MAX_COMMAND_WORDS]
        if depth < 8 and isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self.argv(node.left, depth + 1)
            right = self.argv(node.right, depth + 1)
            if left is not None or right is not None:
                return ((left or [_UNKNOWN]) + (right or [_UNKNOWN]))[:_MAX_COMMAND_WORDS]
        return None

    def lines_of(self, node: ast.AST, depth: int = 0) -> list[str]:
        """The command lines an expression may stand for. Empty: it cannot be told."""
        words = self.argv(node)
        if words is not None:
            return [" ".join(words)[:_MAX_COMMAND_LINE]]
        if isinstance(node, ast.Name):
            for scope in reversed(self.command_lines):
                if node.id in scope:
                    return scope[node.id]
            return []
        if depth >= 4:
            return []
        if isinstance(node, ast.Call):
            func = self.name_of(node.func)
            method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if func == "shlex.split" and node.args:
                return self.lines_of(node.args[0], depth + 1)
            if func == "shlex.join" and node.args:
                return self.lines_of(node.args[0], depth + 1)
            if method == "split":
                return self.lines_of(node.func.value, depth + 1)
            if method == "join" and node.args and self.text(node.func.value) == " ":
                return self.lines_of(node.args[0], depth + 1)
            if method == "format":
                return self.lines_of(node.func.value, depth + 1)
            return []
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            return self.lines_of(node.left, depth + 1)
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)):
            line = self.pieces(node, False)[:_MAX_COMMAND_LINE]
            return [] if line == _UNKNOWN else [line]
        return []

    def run_lines(self, node: ast.Call, func: str) -> list[str]:
        """The command lines that a call of a command function runs."""
        kind = func.rpartition(".")[2]
        args = node.args
        if func.startswith(("os.exec", "os.spawn", "os.posix_spawn")):
            if kind.startswith("spawn"):
                args = args[1:]  # the mode comes first
            if len(args) < 2:
                return []
            if kind.startswith(("execl", "spawnl")):
                words = [self.pieces(a, True) for a in args[2:_MAX_COMMAND_WORDS]]
                name = self.pieces(args[0], True)
                return [" ".join([name, *words])[:_MAX_COMMAND_LINE]]
            words = self.argv(args[1]) or [_UNKNOWN]
            return [" ".join([self.pieces(args[0], True), *words[1:]])[:_MAX_COMMAND_LINE]]
        if kind == "create_subprocess_exec":
            words = self.argv(ast.Tuple(elts=list(args), ctx=ast.Load())) or []
            return [" ".join(words)[:_MAX_COMMAND_LINE]] if words else []
        if not func.startswith(("subprocess.", "os.system", "os.popen", "pty.spawn",
                                "asyncio.create_subprocess")):
            return []
        target = args[0] if args else next(
            (k.value for k in node.keywords if k.arg in ("args", "cmd", "command")), None)
        return self.lines_of(target) if target is not None else []

    def shell_rules(self, node: ast.Call, func: str) -> set[ActionType]:
        """What the shell rules know about the command, such as `gh api`."""
        found: set[ActionType] = set()
        for line in self.run_lines(node, func):
            self.scanned += len(line)
            if self.scanned > _MAX_COMMAND_CHARS:
                self.complete = False
                break
            kinds, complete = command_actions(line, _VARIABLES)
            self.complete &= complete
            found |= kinds
        return found - {ActionType.COMMAND_EXECUTION}

    def command(self, node: ast.Call, tags: frozenset, func: str) -> None:
        self.add(ActionType.COMMAND_EXECUTION, node)
        text, keys = self.parts(node)
        if _DECODED in tags:
            self.complete = False
        if _NET in tags or keys & self.downloaded or _PIPE_TO_SHELL.search(text):
            self.add(ActionType.DOWNLOAD_AND_EXECUTE, node)
        reaches_network = bool(_NETWORK_COMMAND.search(text))
        if reaches_network:
            self.add(ActionType.NETWORK_ACCESS, node)
        reads_secret = bool(_CREDENTIAL_PATH.search(text))
        if reads_secret:
            self.add(ActionType.SECRET_ACCESS, node)
        if reaches_network and (reads_secret or tags & {_NAMED_SECRET, _SECRET_STORE}):
            self.add(ActionType.SEND_SECRETS, node)
        for kind in sorted(self.shell_rules(node, func)):
            self.add(kind, node)

    def network(self, node: ast.Call, func: str) -> frozenset:
        self.add(ActionType.NETWORK_ACCESS, node)
        sent = self.tags_of(node.func).union(*map(self.tags_of, node.args))
        for keyword in node.keywords:
            found = self.tags_of(keyword.value)
            if keyword.arg in ("headers", "auth"):
                found -= {_NAMED_SECRET}  # a key used to authenticate is normal
            sent |= found
        if sent & {_NAMED_SECRET, _SECRET_STORE}:
            self.add(ActionType.SEND_SECRETS, node)
        if func == "urllib.request.urlretrieve":
            target = node.args[1] if len(node.args) > 1 else next(
                (k.value for k in node.keywords if k.arg == "filename"), None)
            key = self.key(target) if target else None
            if key:
                self.downloaded.add(key)
        return frozenset({_NET})

    def writes(self, node: ast.Call, func: str) -> None:
        """Remember files that receive downloaded data."""
        if func == "shutil.copyfileobj" and len(node.args) > 1:
            if _NET in self.tags_of(node.args[0]):
                raw = _dotted(node.args[1])
                if raw in self.handles:
                    self.downloaded.add(self.handles[raw])
            return
        method = node.func
        if not isinstance(method, ast.Attribute) or not node.args:
            return
        if method.attr not in ("write", "writelines", "write_bytes", "write_text"):
            return
        if _NET not in self.tags_of(node.args[0]):
            return
        if method.attr in ("write_bytes", "write_text"):
            key = self.key(method.value)
        elif isinstance(method.value, ast.Call) and method.value.args:  # open(p).write
            key = self.key(method.value.args[0])
        else:
            key = self.handles.get(_dotted(method.value) or "")
        if key:
            self.downloaded.add(key)


def _children(node: ast.AST) -> list[ast.AST]:
    """Like ast.iter_child_nodes, without the operator and context markers."""
    found: list[ast.AST] = []
    for field in node._fields:
        value = getattr(node, field, None)
        if isinstance(value, list):
            found += [item for item in value if isinstance(item, ast.AST)]
        elif isinstance(value, ast.AST) and not isinstance(value, _MARKERS):
            found.append(value)
    return found


def _unpacks(target: ast.AST, value: ast.AST) -> bool:
    """Whether each target gets one of the written values, as in a, b = c, d."""
    return (isinstance(target, (ast.Tuple, ast.List))
            and isinstance(value, (ast.Tuple, ast.List))
            and len(target.elts) == len(value.elts)
            and not any(isinstance(n, ast.Starred) for n in (*target.elts, *value.elts)))


def _dotted(node: ast.AST) -> str | None:
    """The written form of a name such as a or self.a.b, without resolving it."""
    attributes: list[str] = []
    for _ in range(20):
        if not isinstance(node, ast.Attribute):
            break
        attributes.append(node.attr)
        node = node.value
    return _raw_name(node, attributes)


def _raw_name(node: ast.AST, attributes: list[str]) -> str | None:
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(attributes)])


def _parse(source: str) -> ast.Module:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(source)


def _analyze_python(path: str, data: bytes) -> tuple[list[Action], bool]:
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    if not _PLAIN_ENCODINGS.match(encoding):
        return [], False  # codecs such as utf-7 can hide code from a reader
    source = data.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
    analysis = _Python(path, source.split("\n"))
    analysis.complete = not _BIDI.search(source)
    analysis.walk(_parse(source))
    return analysis.actions, analysis.complete


_ANALYZERS = {
    "python": _analyze_python,
    "javascript": analyze_js,
    "shell": analyze_shell,
}
