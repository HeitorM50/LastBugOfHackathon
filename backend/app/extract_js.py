"""Rules for JavaScript and TypeScript: tokens, then one pass over them.

The file is only read. A small tokenizer separates comments, strings, templates
and regular expressions from code, so that text is not mistaken for a call.
Names are followed through imports, require and assignments. This is not a
parser, and it can be evaded.
"""

import re
from pathlib import PurePosixPath
from typing import NamedTuple

from app.extract_shell import command_actions
from app.patterns import (
    _CREDENTIAL_PATH,
    _DECODED,
    _NAMED_SECRET,
    _NET,
    _SECRET_NAME,
    _SECRET_STORE,
    MAX_ACTIONS_PER_TYPE,
    Findings,
    read_source,
)
from app.schemas import Action, ActionType

_MAX_TOKENS = 200_000
_MAX_DEPTH = 200
_MAX_PIECES = 100  # strings of one call that are looked at
_MAX_COMMAND_CHARS = 100_000  # command text looked at in one file
_MAX_STRING = 4_000
_SECRETS = {_NAMED_SECRET, _SECRET_STORE}

_TOKEN = re.compile(
    r"""(?P<space>\s++)
    |(?P<line_comment>//[^\n]*+)
    |(?P<block_comment>/\*)
    |(?P<string>"(?:[^"\\\n]++|\\[\s\S])*+"?|'(?:[^'\\\n]++|\\[\s\S])*+'?)
    |(?P<template>`)
    |(?P<number>\.?\d[\w.]*+)
    |(?P<name>(?:[^\W\d]|[$\#@]|\\u\{?[0-9a-fA-F]{1,6}\}?)(?:\w|\$|\\u\{?[0-9a-fA-F]{1,6}\}?)*+)
    |(?P<punct>\.\.\.|=>|\?\.(?!\d)|===|!==|>>>=|\*\*=|<<=|>>=|&&=|\|\|=|\?\?=|==|!=|<=|>=|
        &&|\|\||\?\?|\+\+|--|\+=|-=|\*=|/=|%=|&=|\|=|\^=|\*\*|<<|\S)""",
    re.VERBOSE,
)
_TEMPLATE_TEXT = re.compile(r"(?:[^`\\$]++|\\[\s\S]|\$(?!\{))*+")
_REGEX = re.compile(
    r"/(?![*/])(?:[^/\\\n\[]++|\\.|\[(?:[^\]\\\n]++|\\.)*+\])++/[a-z]*+"
)
_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|u\{([0-9a-fA-F]{1,6})\}|([\s\S]))")
# Obfuscators rename to _0x1a2b and write ordinary letters as escapes.
_OBFUSCATED = re.compile(r"\b_0x[0-9a-fA-F]{4}|(?:\\x[2-7][0-9a-fA-F]){8}")
_BEFORE_REGEX = set("return typeof instanceof case throw delete void new in of yield await do else"
                    .split())
_OPENERS = {"(": ")", "[": "]", "{": "}"}
# A line ending or starting with one of these continues the same statement.
_CONTINUES = set(". ?. = + - * / % & | ^ ! < > ? : && || ?? == === != !== <= >= += -= => ( [ { ,"
                 .split()) - {"!"}
_CONTINUED = set(". ?. = + - * / % & | ^ < > ? : && || ?? == === != !== <= >= += -= =>".split())


class _Passed(NamedTuple):
    """A tag: the whole environment kept under a key called "env".

    That is how it is given to a child process, so it counts as read only when
    the object holding it is sent or turned into text.
    """

    line: int
    column: int


class _Token(NamedTuple):
    kind: str  # name, string, punct, number or regex
    value: str
    line: int
    column: int
    template: bool = False


def _unescape(text: str) -> str:
    if "\\" not in text:
        return text

    def one(match: re.Match) -> str:
        code = match.group(1) or match.group(2) or match.group(3)
        if code:
            number = int(code, 16)
            return chr(number) if number <= 0x10FFFF else ""
        return {"n": "\n", "t": "\t", "r": "\r", "\n": ""}.get(match.group(4), match.group(4))

    return _ESCAPE.sub(one, text)


def _tokenize(source: str, jsx: bool) -> tuple[list[_Token], bool]:
    """Tokens without comments. A template becomes ("a" + x + "b")."""
    tokens: list[_Token] = []
    complete = True
    position, line, line_start = 0, 1, 0
    templates: list[int] = []  # open braces inside each ${ }
    no_regex_before = 0  # avoids trying again on a line where it already failed
    size = len(source)

    def lines_in(start: int, end: int) -> None:
        nonlocal line, line_start
        count = source.count("\n", start, end)
        if count:
            line += count
            line_start = source.rindex("\n", start, end) + 1

    def template_part(start: int) -> int:
        """Read template text from start; returns where code continues."""
        nonlocal complete
        end = _TEMPLATE_TEXT.match(source, start).end()
        text = _unescape(source[start:end])[:_MAX_STRING]
        column = start - line_start
        tokens.append(_Token("string", text, line, column))
        lines_in(start, end)
        if source.startswith("${", end):
            tokens.append(_Token("punct", "+", line, column))
            templates.append(0)
            return end + 2
        if end >= size:
            complete = False
        tokens.append(_Token("punct", ")", line, column, True))
        return end + 1

    while position < size:
        if len(tokens) > _MAX_TOKENS:
            return tokens, False
        match = _TOKEN.match(source, position)
        if match is None:
            position += 1
            complete = False
            continue
        kind, text, start = match.lastgroup, match.group(), position
        position = match.end()
        column = start - line_start
        if kind == "space":
            lines_in(start, position)
            continue
        if kind == "line_comment":
            continue
        if kind == "block_comment":
            end = source.find("*/", position)
            if end < 0:
                complete = False
                end = size
            position = end + 2
            lines_in(start, position)
            continue
        if kind == "string":
            if len(text) < 2 or text[-1] != text[0]:
                if jsx and column and source[start - 1].isalpha():  # Don't, in JSX text
                    position = start + 1
                    continue
                complete = False
                body = text[1:]
            else:
                body = text[1:-1]
            tokens.append(_Token("string", _unescape(body)[:_MAX_STRING], line, column))
            lines_in(start, position)
            continue
        if kind == "template":
            if len(templates) >= _MAX_DEPTH:
                return tokens, False
            tokens.append(_Token("punct", "(", line, column, True))
            position = template_part(position)
            continue
        if kind == "name" and "\\" in text:
            complete = False  # a name written with escapes hides what it is
            text = _unescape(text)
        if kind == "punct":
            if text[0] == "/":
                previous = tokens[-1] if tokens else None
                divides = previous is not None and (
                    previous.kind in ("number", "string", "regex")
                    or (previous.kind == "name" and previous.value not in _BEFORE_REGEX)
                    or previous.value in (")", "]", "++", "--")
                )
                markup = jsx and (source.startswith("/>", start)
                                  or (previous is not None and previous.value == "<"))
                if not divides and not markup and start >= no_regex_before:
                    regex = _REGEX.match(source, start)
                    if regex:
                        tokens.append(_Token("regex", "", line, column))
                        position = regex.end()
                        continue
                    end = source.find("\n", start)
                    no_regex_before = size if end < 0 else end
            elif templates and text == "{":
                templates[-1] += 1
            elif templates and text == "}":
                if templates[-1]:
                    templates[-1] -= 1
                else:
                    templates.pop()
                    tokens.append(_Token("punct", "+", line, column))
                    position = template_part(position)
                    continue
        tokens.append(_Token(kind, text, line, column))
    return tokens, complete and not templates


def _fold(tokens: list[_Token]) -> list[_Token]:
    """Join constant strings added together: "cu" + "rl"."""
    folded: list[_Token] = []
    pieces: list[str] = []
    for token in tokens:
        if (token.kind == "string" and len(folded) > 1 and folded[-1].value == "+"
                and folded[-2].kind == "string"):
            folded.pop()
            first = folded[-1]
            if not pieces:
                pieces = [first.value]
            if len(pieces) < 200:
                pieces.append(token.value)
            continue
        if pieces and token.value != "+":
            folded[-1] = folded[-1]._replace(value="".join(pieces)[:_MAX_STRING])
            pieces = []
        folded.append(token)
    if pieces and folded[-1].kind == "string":
        folded[-1] = folded[-1]._replace(value="".join(pieces)[:_MAX_STRING])
    return folded


def _matches(tokens: list[_Token]) -> tuple[list[int], bool]:
    """For every opening bracket, the index of its closing one."""
    partner = [-1] * len(tokens)
    stack: list[int] = []
    balanced = True
    for index, token in enumerate(tokens):
        if token.kind != "punct":
            continue
        if token.value in _OPENERS:
            stack.append(index)
        elif token.value in (")", "]", "}"):
            if stack and _OPENERS[tokens[stack[-1]].value] == token.value:
                partner[stack.pop()] = index
            else:
                balanced = False
    return partner, balanced and not stack


# --- what names mean ---------------------------------------------------------

_HTTP_VERBS = "get post put patch delete head options request".split()
_HTTP_MODULES = ("axios", "got", "superagent", "ky", "needle", "request", "undici",
                 "node-fetch", "cross-fetch", "isomorphic-fetch", "phin")
_NETWORK_CALLS = {
    "fetch", "XMLHttpRequest", "WebSocket", "EventSource", "navigator.sendBeacon",
    "$fetch", "ws", "ws.WebSocket", "ws.WebSocketServer", "nodemailer.createTransport",
    "nodemailer.createTransport.sendMail",
    "Deno.connect", "Deno.connectTls", "Deno.listen", "Deno.serve", "Bun.connect",
    "Bun.listen", "Bun.serve",
} | {f"{module}{suffix}" for module in _HTTP_MODULES
     for suffix in ("", ".default", ".fetch", ".stream", *(f".{v}" for v in _HTTP_VERBS),
                    *(f".default.{v}" for v in _HTTP_VERBS))} | {
    f"{module}.{name}"
    for module in ("http", "https", "http2", "net", "tls", "dgram", "dns", "dns.promises")
    for name in ("request", "get", "connect", "createConnection", "createServer",
                 "createSocket", "createSecureServer", "lookup", "resolve", "Socket")
}
_CHILD = ("exec execSync spawn spawnSync execFile execFileSync fork").split()
_COMMAND_CALLS = {f"child_process.{name}" for name in _CHILD} | {
    "Deno.Command", "Deno.run", "Bun.spawn", "Bun.spawnSync", "Bun.$", "zx.$",
    "execa", "execa.execa", "execa.execaSync", "execa.execaCommand",
    "execa.execaCommandSync", "execa.command", "execa.commandSync", "execa.$",
    "shelljs.exec", "cross-spawn", "cross-spawn.sync", "node-pty.spawn", "process.binding",
    "process.dlopen",
}
# Names specific enough to count even when their module was not followed.
_UNRESOLVED_COMMANDS = {"execSync", "execFileSync", "spawnSync"}
_EVAL_CALLS = {"eval", "Function", "vm.runInThisContext", "vm.runInNewContext",
               "vm.runInContext", "vm.compileFunction", "vm.Script"}
_WRITERS = {"writeFile", "writeFileSync", "appendFile", "appendFileSync", "writeTextFile",
            "writeTextFileSync", "createWriteStream", "outputFile", "outputFileSync"}
_SENSITIVE = {"child_process", "globalThis", "window", "self", "global", "process", "Deno",
              "Bun", "vm", "http", "https"}
_ENVIRONMENTS = ("process.env", "Bun.env", "import.meta.env", "Deno.env")
# Calls that turn an object into text or values: an environment kept under "env" is read.
_SERIALIZERS = {"JSON.stringify", "util.inspect", "querystring.stringify", "qs.stringify",
                "URLSearchParams", "Object.entries", "Object.values"}
_SENDING_METHODS = {"send", "write", "end", "post", "put", "patch"}
_KEYRINGS = {"keytar.getPassword", "keytar.findPassword", "keytar.findCredentials"}
_DOTENV = {"dotenv.config", "dotenv.parse", "dotenv.default.config"}
_GLOBALS = ("globalThis.", "window.", "global.", "self.")
# Modules that run code. Using one in a way that is not understood is not silent.
_COMMAND_MODULES = {"child_process", "vm", "execa", "shelljs", "cross-spawn", "node-pty"}
# The same for these: passing one on could hide a network call.
_WATCHED = _COMMAND_MODULES | set(_HTTP_MODULES) | {
    "http", "https", "http2", "net", "tls", "dgram", "dns", "dns.promises", "ws", "nodemailer"}
# Modules whose names are followed through assignments.
_RULE_MODULES = _WATCHED | {
    "zx", "fs", "process", "util", "module", "dotenv", "keytar", "stream", "globalThis",
    "window", "global", "self", "Deno", "Bun"}
# Every member of these that is called must be known.
_STRICT_MODULES = {"child_process", "vm"}
_HARMLESS_MEMBERS = {"vm.createContext", "vm.isContext"}
_RELOADERS = ("call", "apply", "bind")
_AUTH_KEYS = {"headers", "auth"}
_STATEMENTS = {"if", "for", "while", "switch", "catch", "with", "return", "await"}
_BEFORE_METHOD = {"", "{", "}", ";", ",", "async", "static", "get", "set", "public",
                  "private", "protected", "override", "*"}
_CHAINED = {"then", "on", "once", "pipe", "forEach", "map"}


def _module(name: str) -> str:
    return name.removeprefix("node:").removeprefix("npm:").replace("/", ".")


class _Aliases:
    """What each name stands for, with one entry per scope that declares it."""

    def __init__(self):
        self.stacks: dict[str, list[str | None]] = {}

    def get(self, name: str) -> str | None:
        stack = self.stacks.get(name)
        return stack[-1] if stack else None

    def set(self, name: str, value: str | None) -> None:
        stack = self.stacks.get(name)
        if stack:
            stack[-1] = value
        else:  # every scope that declared it has ended
            self.stacks[name] = [value]

    def push(self, name: str, value: str | None) -> None:
        self.stacks.setdefault(name, []).append(value)

    def pop(self, name: str) -> None:
        if self.stacks.get(name):
            self.stacks[name].pop()


class _Frame:
    """One open bracket, or the file itself."""

    def __init__(self, opener: str, start: int):
        self.opener = opener
        self.start = start  # first token of the current statement, argument or property
        self.tags: set[str] = set()  # of the current statement
        self.total: set[str] = set()  # of the finished ones
        self.bindings: list[tuple[list[str], set, int]] = []
        self.target: str | list[str] | None = None  # of const, let or var
        self.declared: list[str] = []
        self.shadowed: list[str] = []  # aliases hidden until this frame ends
        self.pattern: int | None = None  # the { or [ of const {a} = ...
        self.hoisted = False  # the declaration is var
        self.exported = False  # the declaration is read by other files
        self.module: str | None = None  # of import("x").then(...)
        self.module_bound = False
        self.class_body = False
        self.call: tuple[str, _Token] | None = None
        self.opened = start - 1  # the bracket
        self.arguments: list[tuple[int, int, set]] = []  # pieces and tags of each
        self.assigned: set[str] = set()  # tags already given to an argument
        self.mark = (0, 0)  # pieces and keys when the current argument began
        self.first_key = 0
        self.callback: set[str] = set()  # carried by the parameters of callbacks
        self.environment = False  # the value of an "env" option
        self.properties: list[tuple[str, set]] = []  # of an object literal
        self.function = ""


class _JavaScript:
    def __init__(self, tokens: list[_Token], findings: Findings, depth: int = 0,
                 fixed: int | None = None):
        self.tokens = tokens
        self.partner, balanced = _matches(tokens)
        self.opening = {end: start for start, end in enumerate(self.partner) if end >= 0}
        self.found = findings
        self.depth = depth
        self.fixed = fixed  # line to report for code found inside a string
        if not balanced:
            findings.complete = False
        self.aliases = _Aliases()
        self.consumed: set[int] = set()  # names whose use is already accounted for
        self.unbound: set[str] = set()  # used before anything said what they are
        self.bound: dict[str, str] = {}  # parameters that receive a module
        self.annotations: dict[int, int] = {}  # : Type after a pattern, to its =
        self.paren_module: dict[int, str] = {}  # the ) of (await import("x"))
        self.values: dict[str, list[set]] = {}  # name -> tags, innermost scope last
        self.constants: dict[str, str] = {}
        self.returns: dict[str, set] = {}
        self.handles: dict[str, list[str]] = {}  # variable of a write stream -> paths
        self.downloaded: set[str] = set()
        self.local: set[str] = set()  # functions defined here
        self.frames = [_Frame("", 0)]
        self.pieces: list[str | None] = []  # strings seen, None between array items
        self.keys: list[str] = []  # names and strings seen, to recognise paths
        self.parameters: list[str] = []  # waiting for the body of a function
        self.function = ""
        self.scanned = 0

    def add(self, kind: ActionType, token: _Token) -> None:
        if self.fixed is not None:
            self.found.add(kind, self.fixed)
        else:
            self.found.add(kind, token.line, token.column)

    def at(self, index: int) -> str:
        """The punctuation or name at an index, or "" (strings never match)."""
        if 0 <= index < len(self.tokens) and self.tokens[index].kind in ("punct", "name"):
            return self.tokens[index].value
        return ""

    # walk

    def walk(self) -> None:
        index, tokens = 0, self.tokens
        while index < len(tokens):
            if index in self.annotations:
                index = self.annotations[index]
            token = tokens[index]
            frame = self.frames[-1]
            if (frame.opener in ("", "{") and index > frame.start
                    and token.line != tokens[index - 1].line
                    and self.at(index - 1) not in _CONTINUES
                    and self.at(index) not in _CONTINUED):
                self.end_statement(index)
            if token.kind == "name":
                index = self.name(index)
                continue
            if token.kind == "string":
                self.string(token, index)
            elif token.kind == "punct":
                value = token.value
                if value in _OPENERS:
                    index = self.open(index)
                    continue
                if value in (")", "]", "}"):
                    self.close(index)
                elif value in (";", ","):
                    self.end_statement(index + 1)
                    if value == "," and frame.opener == "[":
                        self.pieces.append(None)
                    if value == "," and frame.call:
                        self.end_argument(frame)
                elif value in ("=", "+=", "||=", "??="):
                    self.assignment(index)
            index += 1
        while len(self.frames) > 1:
            self.close(len(tokens) - 1)
        self.end_statement(len(tokens))

    def open(self, index: int) -> int:
        token, parent = self.tokens[index], self.frames[-1]
        end = self.partner[index]
        if (token.value == "(" and end >= 0 and self.at(end + 1) == "=>"
                and self.parameter_list(index, end)):
            return end + 1
        if len(self.frames) >= _MAX_DEPTH:
            self.found.complete = False
            return index + 1
        frame = _Frame(token.value, index + 1)
        frame.environment = parent.environment or (
            self.at(index - 1) in (":", "=") and self.at(index - 2) == "env")
        frame.callback = parent.callback
        frame.mark = (len(self.pieces), len(self.keys))
        frame.first_key = len(self.keys)
        if token.value == "{":
            frame.class_body = any(
                self.at(i) == "class" for i in range(max(0, index - 8), index))
            for name in self.parameters:
                self.declare(frame, name, set(parent.callback))
            self.parameters = []
            frame.function, self.function = self.function or parent.function, ""
        else:
            frame.function = parent.function
        self.frames.append(frame)
        return index + 1

    def close(self, index: int) -> None:
        if len(self.frames) == 1:
            return
        self.end_statement(index)
        frame = self.frames[-1]
        result = frame.total
        if frame.call:
            self.end_argument(frame)
        self.frames.pop()
        for name in frame.declared:
            stack = self.values.get(name)
            if stack:
                stack.pop()
        for name in frame.shadowed:
            self.aliases.pop(name)
        if frame.module in _WATCHED and not frame.module_bound:
            self.found.complete = False  # who receives the module cannot be told
        if frame.call:
            result = self.call(frame, result)
        self.remember_properties(frame)
        self.frames[-1].tags |= result

    def remember_properties(self, frame: _Frame) -> None:
        """const config = {key, url}: reading config.url does not read the key."""
        parent = self.frames[-1]
        if frame.opener != "{" or not parent.bindings:
            return
        names, _before, at = parent.bindings[-1]
        if len(names) == 1 and frame.opened == at + 1:
            for key, tags in frame.properties:
                self.declare(parent, f"{names[0]}.{key}", tags)

    def end_statement(self, following: int) -> None:
        frame = self.frames[-1]
        if frame.opener == "{" and frame.start < len(self.tokens):
            first = self.tokens[frame.start]
            if first.value in _AUTH_KEYS and self.at(frame.start + 1) in (":", ",", "}"):
                frame.tags.discard(_NAMED_SECRET)  # a key used to authenticate is normal
            if len(frame.properties) < 100 and first.kind in ("name", "string") \
                    and self.at(frame.start + 1) in (":", ",", "}"):
                frame.properties.append((first.value, set(frame.tags)))
        if frame.function and self.at(frame.start) == "return":
            self.returns.setdefault(frame.function, set()).update(frame.tags)
        while frame.bindings:
            names, before, at = frame.bindings.pop()
            for name in names:
                self.bind(name, frame.tags)
            if len(names) == 1 and at + 1 < len(self.tokens) \
                    and self.tokens[at + 1].kind == "string" and following <= at + 3:
                self.constants[names[0]] = self.tokens[at + 1].value
            frame.tags |= before
        frame.total |= frame.tags
        frame.tags = set()
        frame.target = frame.pattern = None
        frame.hoisted = frame.exported = False
        frame.start = following

    def end_argument(self, frame: _Frame) -> None:
        tags = frame.total - frame.assigned
        frame.assigned |= tags
        frame.arguments.append((frame.mark[0], len(self.pieces), tags))
        frame.mark = (len(self.pieces), len(self.keys))

    # names

    def declare(self, frame: _Frame, name: str, tags: set, shadow: bool = True) -> None:
        self.values.setdefault(name, []).append(set(tags))
        frame.declared.append(name)
        self.constants.pop(name, None)
        module = self.bound.pop(name, None)
        if module:
            self.aliases.push(name, module)
            frame.shadowed.append(name)
        elif shadow:
            self.aliases.push(name, None)
            frame.shadowed.append(name)

    def bind_alias(self, name: str, source: str) -> None:
        self.aliases.set(name, source)
        if name in self.unbound and self.watched(source):
            self.found.complete = False  # it was used before this line said what it is

    def bind(self, name: str, tags: set) -> None:
        stack = self.values.get(name)
        if stack:
            stack[-1] = set(tags)
        else:
            self.values[name] = [set(tags)]

    def lookup(self, parts: list[str]) -> set[str]:
        for length in range(min(len(parts), 4), 0, -1):
            stack = self.values.get(".".join(parts[:length]))
            if stack:
                if length < len(parts):  # o.env.HOME is one value, not all of them
                    return {tag for tag in stack[-1] if not isinstance(tag, _Passed)}
                return stack[-1]
        return set()

    def parameter_list(self, start: int, end: int) -> bool:
        """Declare the parameters. False when the list has code that must be read."""
        frame = self.frames[-1]
        names = [
            self.tokens[i].value
            for i in range(start + 1, min(end, start + 60))
            if self.tokens[i].kind == "name" and self.at(i - 1) in ("(", ",", "{", "[", "...")
        ]
        if frame.module and self.at(start + 1) == "{":
            entries, understood = self.pattern(start + 1)
            names = [local for local, _ in entries]
            self.bound = {
                local: self.resolve([frame.module, *path]) for local, path in entries}
            frame.module_bound = understood
        elif frame.module and names and self.at(start + 1) != "[":
            self.bound = {names[0]: frame.module}
            frame.module_bound = True
        walked = any(self.at(i) in ("(", "=") for i in range(start + 1, min(end, start + 60)))
        if walked:
            self.consumed.update(
                i for i in range(start + 1, min(end, start + 60))
                if self.tokens[i].value in names and self.at(i - 1) in ("(", ",", "{"))
        if not walked and (self.at(end + 1) == "{" or self.at(end + 2) == "{"):
            self.parameters = names
        else:
            for name in names:
                # Outside a call, a one-line arrow must not hide a module afterwards.
                self.declare(frame, name, frame.callback, shadow=frame.opener == "(")
        return not walked

    def pattern(self, opening: int) -> tuple[list[tuple[str, list[str]]], bool]:
        """The names of {a, b: c, d: {e}, ...f} and what part each one takes.

        The second value is False when some of it could not be followed.
        """
        end = self.partner[opening]
        if end < 0 or self.at(opening) != "{":
            return [], False
        entries: list[tuple[str, list[str]]] = []
        path: list[str] = []
        understood = True
        index = opening + 1
        limit = min(end, opening + 400)
        while index < limit:
            value, token = self.at(index), self.tokens[index]
            if value == "...":
                entries.append((self.at(index + 1), list(path)))
                index += 2
            elif value == "}":
                if path:
                    path.pop()
                index += 1
            elif value == ",":
                index += 1
            elif token.kind in ("name", "string"):
                key = token.value
                if self.at(index + 1) != ":":
                    entries.append((key, [*path, key]))
                    index += 1
                elif self.at(index + 2) == "{" and len(path) < 8:
                    path.append(key)
                    index += 3
                elif self.at(index + 2) not in ("", "["):
                    entries.append((self.at(index + 2), [*path, key]))
                    index += 3
                else:
                    understood = False
                    index += 2
                if self.at(index) == "=":  # a default value: the walk reads it
                    while index < limit and self.at(index) not in (",", "}"):
                        index = max(index, self.partner[index]) + 1
            else:
                understood = False
                index = max(index, self.partner[index]) + 1
        return entries, understood and index >= end

    def chain(self, index: int) -> tuple[list[str], int, bool]:
        """A dotted name from index: its parts, the next index, and if computed."""
        tokens = self.tokens
        parts = [tokens[index].value]
        index += 1
        computed = False
        while len(parts) < 12:
            mark = self.at(index)
            if mark in (".", "?.") and index + 1 < len(tokens) \
                    and tokens[index + 1].kind == "name":
                parts.append(tokens[index + 1].value)
                index += 2
                continue
            if mark == "?." and self.at(index + 1) in ("[", "("):
                index += 1
                continue
            if mark == "!" and self.at(index + 1) in (".", "("):  # TypeScript
                index += 1
                continue
            if mark == "[" and self.at(index - 1) != "":
                if index + 2 < len(tokens) and tokens[index + 1].kind == "string" \
                        and self.at(index + 2) == "]":
                    parts.append(tokens[index + 1].value[:100])
                    index += 3
                    continue
                computed = True
            break
        return parts, index, computed

    def resolve(self, parts: list[str]) -> str:
        for length in range(min(len(parts), 3), 0, -1):
            alias = self.aliases.get(".".join(parts[:length]))
            if alias:
                parts = [alias, *parts[length:]]
                break
        name = ".".join(parts)
        for prefix in _GLOBALS:
            name = name.removeprefix(prefix)
        if "default" in name and name.split(".")[0] in _RULE_MODULES:
            name = ".".join(part for part in name.split(".") if part != "default")
        return name

    def aliased(self, parts: list[str]) -> bool:
        return any(self.aliases.get(".".join(parts[:n])) for n in range(1, min(len(parts), 3) + 1))

    def watched(self, name: str) -> bool:
        return name in _WATCHED or name in _COMMAND_CALLS or name in ("eval", "require") or (
            name in _NETWORK_CALLS and "." in name)

    def required(self, index: int) -> tuple[str | None, int]:
        """The module of require("x") or import("x") at index, and what follows."""
        end = self.partner[index + 1]
        argument = self.tokens[index + 2] if index + 2 < len(self.tokens) else None
        if end == index + 3 and argument.kind == "string":
            module = _module(argument.value)
            if "://" in argument.value:
                self.add(ActionType.NETWORK_ACCESS, self.tokens[index])
            self.imported(module, self.tokens[index])
            return module, end + 1
        if self.template_literal(index + 2, end):
            return _module(self.tokens[index + 3].value), end + 1
        self.found.complete = False  # which module is loaded cannot be read
        return None, index + 1

    def template_literal(self, start: int, end: int) -> bool:
        return end == start + 3 and self.tokens[start].template \
            and self.tokens[start + 1].kind == "string"

    def imported(self, module: str, token: _Token) -> None:
        if module == "dotenv.config":
            self.add(ActionType.SECRET_ACCESS, token)

    def import_statement(self, index: int) -> int:
        """import a, * as b, {c as d} from "x" """
        tokens, names, position = self.tokens, [], index + 1
        inside = False
        while position < min(len(tokens), index + 100):
            token = tokens[position]
            if token.kind == "string":
                module = _module(token.value)
                if "://" in token.value:
                    self.add(ActionType.NETWORK_ACCESS, token)
                self.imported(module, token)
                for local, member in names:
                    self.bind_alias(
                        local, self.resolve([module, member]) if member else module)
                return position + 1
            value = token.value
            if value == "import":
                return position
            if value == "=":  # TypeScript: import x = require("y")
                break
            if value == "{":
                inside = True
            elif value == "}":
                inside = False
            elif token.kind == "name" and value not in ("from", "type", "as"):
                if self.at(position + 1) == "as" and position + 2 < len(tokens):
                    member = None if value == "*" else value
                    names.append((tokens[position + 2].value,
                                  None if member == "default" else member))
                    position += 2
                else:
                    names.append((value, value if inside else None))
            elif value == "*" and self.at(position + 1) == "as" and position + 2 < len(tokens):
                names.append((tokens[position + 2].value, None))
                position += 2
            elif value not in (",", "from", "as"):
                break
            position += 1
        return index + 1 if self.at(position) == "=" else position

    def re_export(self, index: int) -> None:
        """export * from "child_process": the module is used somewhere else."""
        position = index + 1
        if self.at(position) == "{":
            position = max(position, self.partner[position]) + 1
        else:
            position += 3 if self.at(position + 1) == "as" else 1
        if self.at(position) == "from" and position + 1 < len(self.tokens) \
                and _module(self.tokens[position + 1].value) in _WATCHED:
            self.found.complete = False

    def name(self, index: int) -> int:
        """Handle a name and the dotted chain that starts with it."""
        token, frame = self.tokens[index], self.frames[-1]
        value, previous = token.value, self.at(index - 1)
        member = previous in (".", "?.")
        if not member:
            if value == "import" and self.at(index + 1) not in ("(", "."):
                return self.import_statement(index)
            if value == "export" and self.at(index + 1) in ("*", "{"):
                self.re_export(index)
            if value in ("const", "let", "var"):
                return self.declaration(index)
            if value == "function":
                return self.function_definition(index)
            if value == "async" and self.starts_arrow(index + 1):
                return index + 1
            if self.at(index + 1) == "=>":
                if frame.module:
                    self.bound = {value: frame.module}
                    frame.module_bound = True
                self.parameters = [value] if self.at(index + 2) == "{" else []
                if not self.parameters:
                    self.declare(frame, value, frame.callback, shadow=frame.opener == "(")
                return index + 2
            if frame.opener == "{" and previous in ("{", ",") and self.at(index + 1) == ":":
                return index + 2  # a property name, not a reference

        loaded = False  # the chain starts with the module itself
        loads = value in ("require", "import") or self.aliases.get(value) == "require"
        if not member and loads and self.at(index + 1) == "(" and self.partner[index + 1] >= 0:
            module, position = self.required(index)
            if module is None:
                return position
            parts, position, computed = self.chain(position - 1)
            parts = [module, *parts[1:]]
            loaded = True
            if self.wrapped(index, position):  # (await import("x")).member
                self.paren_module[position] = module
                return position
        elif member:  # .then after a call, or a member of an expression
            parts, position, computed = self.chain(index)
            module = self.paren_module.get(index - 2)
            loaded = module is not None
            parts = [module or "", *parts]
        else:
            parts, position, computed = self.chain(index)
        name = self.resolve(parts) if parts[0] else ".".join(parts)
        from_module = loaded or bool(parts[0]) and self.aliased(parts)
        root = name.split(".")[0]

        if computed:
            after = self.partner[position]
            called = after >= 0 and self.at(after + 1) == "("
            if (from_module and self.watched(name)) or (
                    called and (name in _SENSITIVE or root == "child_process")):
                self.found.complete = False  # what is used cannot be read

        calls = self.at(position) == "("
        tagged = position < len(self.tokens) and (
            self.tokens[position].template and self.at(position) == "(")
        if self.is_environment(name):
            calls = calls and name in ("Deno.env.get", "Deno.env.toObject")
            if not calls:
                self.environment(index, position, name, parts)
                return position
        if calls and not tagged and self.defines_method(index, position):
            self.function = parts[-1]
            if self.parameter_list(position, self.partner[position]):
                return self.partner[position] + 1
        if not member and not from_module and (calls or len(parts) > 1) \
                and not self.values.get(parts[0]):
            self.unbound.add(parts[0])
        if not calls:
            tags = self.lookup(parts)
            frame.tags |= tags
            self.reference(name, parts, tags)
            if not computed and self.escapes(index, position, name, from_module):
                self.found.complete = False
            return position

        module = None
        base, _, last = name.rpartition(".")
        if last == "then" and loaded and base in _RULE_MODULES:
            module = base
        elif last in _RELOADERS and (base in _COMMAND_CALLS or base in _NETWORK_CALLS
                                     or base in _EVAL_CALLS):
            self.add(ActionType.NETWORK_ACCESS if base in _NETWORK_CALLS
                     else ActionType.COMMAND_EXECUTION, token)
            self.found.complete = False  # the arguments are passed indirectly
        elif from_module and root in _STRICT_MODULES and name != root \
                and name not in _COMMAND_CALLS | _EVAL_CALLS | _HARMLESS_MEMBERS:
            self.found.complete = False

        frame.tags |= self.lookup(parts)
        inner = _Frame("(", position + 1)
        inner.call = (name, token)
        inner.module = module
        inner.function = frame.function
        inner.environment = frame.environment
        inner.mark = (len(self.pieces), len(self.keys))
        inner.first_key = len(self.keys)
        if name in _NETWORK_CALLS:
            inner.callback = {_NET}
        elif parts[-1] in _CHAINED:
            inner.callback = set(frame.tags)
        else:
            inner.callback = frame.callback
        if len(self.frames) >= _MAX_DEPTH:
            self.found.complete = False
            return position + 1
        self.frames.append(inner)
        return position + 1

    def starts_arrow(self, position: int) -> bool:
        if position >= len(self.tokens):
            return False
        if self.tokens[position].kind == "name":
            return True
        end = self.partner[position]
        return end >= 0 and self.at(position) == "(" and self.at(end + 1) in ("=>", ":")

    def wrapped(self, index: int, position: int) -> bool:
        """Whether this load is alone inside brackets that a member follows."""
        before = index - (2 if self.at(index - 1) == "await" else 1)
        return (
            self.at(before) == "("
            and self.partner[before] == position
            and self.at(position + 1) in (".", "?.")
            and (before == 0 or self.tokens[before - 1].kind != "name"
                 or self.at(before - 1) in ("await", "return"))
        )

    def escapes(self, index: int, position: int, name: str, from_module: bool) -> bool:
        """A module or function that is handed on, so its use cannot be followed."""
        if index in self.consumed or not self.watched(name):
            return False
        if not from_module and (
                name not in ("eval", "fetch", "require") or self.values.get(name)
                or name in self.local):
            return False
        previous, following = self.at(index - 1), self.at(position)
        if previous in ("!", "typeof", "instanceof", "keyof", "<", "|", "as", "extends",
                        "implements"):
            return False  # only tested, or part of a type
        if following in ("===", "!==", "==", "!=", "&&", "?", "instanceof"):
            return False
        if previous == "(" and self.at(index - 2) in ("if", "while") and following == ")":
            return False
        if previous == ":" and (following in (";", "|") or self.frames[-1].opener != "{"
                                and self.at(index - 3) in ("let", "const", "var", "(", ",")):
            return False  # a type annotation
        # A bare require("x") statement loads the module and does nothing with it.
        start = index - 1 if previous == "await" else index
        if self.tokens[index].value not in ("require", "import"):
            return True
        first = start == 0 or self.at(start - 1) in (";", "{", "}") \
            or self.tokens[start - 1].line != self.tokens[index].line
        last = following in ("", ";", "}") or position < len(self.tokens) \
            and self.tokens[position].line != self.tokens[position - 1].line \
            and following not in _CONTINUED
        return not (first and last and self.at(start - 1) not in _CONTINUES - {"{"})

    def defines_method(self, index: int, position: int) -> bool:
        """name(...) { in a class or an object: a definition, not a call."""
        end = self.partner[position]
        return (
            end >= 0
            and self.at(end + 1) == "{"
            and self.tokens[end + 1].line == self.tokens[end].line
            and self.tokens[index].value not in _STATEMENTS
            and (self.at(index - 1) in _BEFORE_METHOD
                 or self.tokens[index - 1].line != self.tokens[index].line)
        )

    def reference(self, name: str, parts: list[str], tags: set) -> None:
        """A name used as a value: it may become part of a command."""
        written = ".".join(parts)
        if len(self.keys) < _MAX_TOKENS:
            self.keys.append(f"name:{written}")
        constant = self.constants.get(written)
        if constant is not None:
            self.pieces.append(constant)
        elif _SECRET_STORE in tags:
            self.pieces.append("${__STORE}")
        elif _NAMED_SECRET in tags:
            self.pieces.append("${__NAMED}")
        else:
            self.pieces.append("${__VALUE}")

    def declaration(self, index: int) -> int:
        frame, position = self.frames[-1], index + 1
        if position >= len(self.tokens):
            return position
        frame.hoisted = self.at(index) == "var"
        frame.exported = self.at(index - 1) == "export"
        if self.tokens[position].kind == "name":
            name = self.tokens[position].value
            self.declare(frame, name, set(), shadow=not frame.hoisted)
            frame.target = name
            return self.past_annotation(position + 1)
        end = self.partner[position]
        if end < 0:
            return position
        if self.at(position) == "{":
            names = [local for local, _ in self.pattern(position)[0]]
        else:
            names = [self.tokens[i].value for i in range(position + 1, min(end, position + 200))
                     if self.tokens[i].kind == "name" and self.at(i + 1) in (",", "]", "=")]
        for name in names:
            self.declare(frame, name, set(), shadow=not frame.hoisted)
        self.consumed.update(
            i for i in range(position + 1, min(end, position + 400))
            if self.tokens[i].kind == "name" and self.at(i - 1) in ("{", ",", ":", "[", "..."))
        frame.target, frame.pattern = names, position
        after = self.past_annotation(end + 1)
        if after != end + 1:
            self.annotations[end + 1] = after
        return position  # walked too, so that default values are read

    def past_annotation(self, position: int) -> int:
        """The = that follows a TypeScript type, or position when there is none."""
        if self.at(position) != ":":
            return position
        index, angles = position + 1, 0
        while index < min(len(self.tokens), position + 200):
            value = self.at(index)
            if value == "<":
                angles += 1
            elif value == ">":
                angles -= 1
            elif value == "=" and angles <= 0:
                return index
            elif value in (";", ")", "}", "]") or value in ("const", "let", "var"):
                break
            index = max(index, self.partner[index]) + 1
        return position

    def function_definition(self, index: int) -> int:
        position = index + 1
        if self.at(position) == "*":
            position += 1
        if position < len(self.tokens) and self.tokens[position].kind == "name":
            self.function = self.tokens[position].value
            self.local.add(self.function)
            position += 1
        if self.at(position) == "(" and self.partner[position] >= 0:
            end = self.partner[position]
            if self.parameter_list(position, end):
                return end + 1
        return position

    def assignment(self, index: int) -> None:
        frame, tokens = self.frames[-1], self.tokens
        names: list[str] = []
        target, pattern = frame.target, frame.pattern
        frame.target = frame.pattern = None
        if pattern is None and target is None and self.at(index - 1) in ("}", "]"):
            opening = self.opening.get(index - 1)  # ({exec} = require("x"))
            if opening is not None and (self.at(index - 1) == "}" or self.at(opening - 1) in (
                    "", ";", "{", "}", "(", ",")):
                pattern = opening
        if pattern is not None:
            names = self.destructure(index, pattern, frame.exported)
            if isinstance(target, list):
                names = target
        elif target:
            names = [target]
        else:
            start = index - 1
            while start > max(0, index - 12) and self.at(start - 1) in (".", "?."):
                start -= 2
            if start >= 0 and tokens[start].kind == "name":
                names = [".".join(t.value for t in tokens[start:index:2])]
        if not names:
            return
        if len(names) == 1:
            self.constants.pop(names[0], None)
            if pattern is None:  # a pattern has already bound its names
                # A class field is read as this.name, which is not followed.
                self.follow(names[0], index + 1, frame.exported or frame.class_body)
            function_next = self.at(index + 1) in ("async", "function", "(") or \
                self.at(index + 2) == "=>"
            if function_next:
                self.function = names[0]
        before = set(frame.tags)
        if tokens[index].value != "=":
            before |= self.lookup(names[0].split("."))
        frame.tags = set() if tokens[index].value == "=" else set(before)
        frame.bindings.append((names, before, index))

    def destructure(self, index: int, opening: int, exported: bool) -> list[str]:
        """const {exec: run} = require("child_process") or = cp"""
        entries, understood = self.pattern(opening)
        source, at = self.source_of(index + 1)
        if source and source.split(".")[0] in _RULE_MODULES and not self.is_environment(source):
            for local, path in entries:
                self.bind_alias(local, self.resolve([source, *path]))
            if understood and not exported:
                self.consumed.add(at)
        return [local for local, _ in entries]

    def source_of(self, position: int) -> tuple[str | None, int]:
        """What x = ... gives x, and the index of the name that starts it.

        Follows require("m").y, (await import("m")).default, cp.exec and
        promisify(cp.exec). A call gives a result, not the function: None.
        """
        promised = False
        for _ in range(8):
            value = self.at(position)
            if value in ("await", "("):
                position += 1
            elif value.endswith("promisify"):
                promised, position = True, position + 1
            elif value == "util" and self.at(position + 2) == "promisify":
                position += 2
            else:
                break
        if position >= len(self.tokens) or self.tokens[position].kind != "name":
            return None, position
        start = position
        word = self.tokens[position].value
        if (word in ("require", "import") or self.aliases.get(word) == "require") \
                and self.at(position + 1) == "(":
            close = self.partner[position + 1]
            if close == position + 3 and self.tokens[position + 2].kind == "string":
                argument = self.tokens[position + 2]
            elif self.template_literal(position + 2, close):
                argument = self.tokens[position + 3]
            else:
                return None, start
            parts, end, _computed = self.chain(close)
            parts = [_module(argument.value), *parts[1:]]
        else:
            parts, end, _computed = self.chain(position)
        for _ in range(4):  # (await import("m")).default
            if self.at(end) != ")" or self.at(end + 1) not in (".", "?."):
                break
            more, end, _computed = self.chain(end)
            parts += more[1:]
        if self.at(end) == "(" and not promised:
            resolved = self.resolve(parts)
            if parts[-1] == "createRequire":
                return "require", start
            if parts[-1] == "create" and resolved.split(".")[0] in _HTTP_MODULES:
                return self.resolve(parts[:-1]), start  # axios.create()
            return None, start
        return self.resolve(parts), start

    def follow(self, name: str, position: int, exported: bool) -> None:
        """x = require("m").y, x = cp.exec, x = promisify(cp.exec)"""
        source, at = self.source_of(position)
        if source and not self.is_environment(source) and (
                source.split(".")[0] in _RULE_MODULES or source in _NETWORK_CALLS
                or source in _EVAL_CALLS or source == "require"):
            self.bind_alias(name, source)
            # obj.x = ... and exports are used where this pass does not look.
            if not exported and "." not in name:
                self.consumed.add(at)
        else:
            self.aliases.set(name, None)

    # secrets

    def is_environment(self, name: str) -> bool:
        return any(name == e or name.startswith(e + ".") for e in _ENVIRONMENTS)

    def environment(self, index: int, position: int, name: str, parts: list[str]) -> None:
        frame, token = self.frames[-1], self.tokens[index]
        base = next(e for e in _ENVIRONMENTS if name == e or name.startswith(e + "."))
        if base == "Deno.env":
            return
        rest = name[len(base) + 1 :].split(".")[0]
        following = self.at(position)
        if rest:
            if following == "=" or self.at(index - 1) == "delete":
                return
            self.secret_name(rest, token)
            return
        if following == "[":  # a computed name
            return
        previous = self.at(index - 1)
        if previous == "in":
            return  # only a test
        if frame.environment or previous in (":", "=") and self.at(index - 2) == "env":
            frame.tags.add(_Passed(token.line, token.column))
            return
        if frame.call and frame.call[0] == "Object.keys":
            return
        if previous == "=" and self.at(index - 2) == "}" and isinstance(frame.target, type(None)) \
                and following not in (".", "(") and self.destructured_names(index - 2):
            return
        self.add(ActionType.SECRET_ACCESS, token)
        frame.tags.add(_SECRET_STORE)
        self.reference(name, parts, {_SECRET_STORE})

    def destructured_names(self, close: int) -> bool:
        """const {API_KEY, HOME} = process.env reads single names."""
        start = close
        while start > max(0, close - 200) and self.at(start) != "{":
            start -= 1
        if self.at(start - 1) not in ("const", "let", "var"):
            return False
        for i in range(start + 1, close):
            if self.at(i) == "...":
                return False
            token = self.tokens[i]
            if token.kind == "name" and self.at(i - 1) in ("{", ",") \
                    and _SECRET_NAME.search(token.value):
                self.add(ActionType.SECRET_ACCESS, token)
                self.bind(token.value, {_NAMED_SECRET})
                for binding in self.frames[-1].bindings:
                    if token.value in binding[0]:
                        binding[0].remove(token.value)
        return True

    def secret_name(self, name: str, token: _Token) -> None:
        frame = self.frames[-1]
        if _SECRET_NAME.search(name):
            self.add(ActionType.SECRET_ACCESS, token)
            frame.tags.add(_NAMED_SECRET)
            self.pieces.append("${__NAMED}")
        else:
            self.pieces.append("${__VALUE}")

    def string(self, token: _Token, index: int) -> None:
        value = token.value
        self.pieces.append(value)
        if value in ("child_process", "node:child_process") and self.at(index - 1) == "(":
            self.found.complete = False  # loaded by something other than require
        if len(value) <= 300:
            self.keys.append(f"text:{value}")
        if not _CREDENTIAL_PATH.search(value):
            return
        # Prose such as help messages is not a path. Commands are checked in call().
        if any(c.isspace() for c in value) and not value.startswith(("~", "/")):
            return
        if self.at(index + 1) == ":" and self.frames[-1].opener == "{":
            return
        self.add(ActionType.SECRET_ACCESS, token)
        self.frames[-1].tags.add(_SECRET_STORE)

    # calls

    def call(self, frame: _Frame, tags: set) -> set[str]:
        """Record what a call does and return what its result carries."""
        name, token = frame.call
        last = name.rsplit(".", 1)[-1]
        pieces = self.pieces[frame.arguments[0][0] : frame.arguments[0][0] + _MAX_PIECES] \
            if frame.arguments else []
        keys = self.keys[frame.first_key : frame.first_key + _MAX_PIECES]
        tags = set(tags) | self.returns.get(name, set())
        if name in self.local:
            return tags
        if name in _COMMAND_CALLS or name in _UNRESOLVED_COMMANDS:  # for the child
            tags = {tag for tag in tags if not isinstance(tag, _Passed)}
        elif name in _SERIALIZERS or last in _SENDING_METHODS:
            tags = self.read_passed(tags)
        if name in _NETWORK_CALLS:
            return self.network(frame, name, token)
        if name in _COMMAND_CALLS or name in _UNRESOLVED_COMMANDS:
            return self.command(frame, token, tags, keys)
        if name in _EVAL_CALLS or name.endswith("constructor.constructor"):
            self.evaluate(frame, token, tags)
            return tags
        if name == "Deno.env.get":
            text = next((p for p in pieces if p is not None), "")
            if _SECRET_NAME.search(text):
                self.add(ActionType.SECRET_ACCESS, token)
                tags.add(_NAMED_SECRET)
        elif name == "Deno.env.toObject":
            self.add(ActionType.SECRET_ACCESS, token)
            tags.add(_SECRET_STORE)
        elif name in _KEYRINGS:
            self.add(ActionType.SECRET_ACCESS, token)
            tags.add(_NAMED_SECRET)
        elif name in _DOTENV:
            self.add(ActionType.SECRET_ACCESS, token)
            tags.add(_SECRET_STORE)
        elif name in ("atob", "String.fromCharCode") or (
                name == "Buffer.from" and {"base64", "hex", "base64url"} & set(pieces[-2:])):
            tags.add(_DECODED)
        elif name in ("require", "import"):
            self.found.complete = False
        elif last in ("send", "write", "end") and _NET in self.lookup(name.split(".")[:-1]):
            if tags & _SECRETS:
                self.add(ActionType.SEND_SECRETS, token)
        self.writes(frame, name, keys)
        return tags

    def network(self, frame: _Frame, name: str, token: _Token) -> set[str]:
        self.add(ActionType.NETWORK_ACCESS, token)
        sent = self.read_passed(set().union(*(a[2] for a in frame.arguments)))
        if sent & _SECRETS:
            self.add(ActionType.SEND_SECRETS, token)
        return {_NET}

    def read_passed(self, tags: set) -> set:
        """An environment under "env" that reaches this point is read after all."""
        passed = {tag for tag in tags if isinstance(tag, _Passed)}
        if not passed:
            return tags
        for tag in sorted(passed)[:MAX_ACTIONS_PER_TYPE + 1]:
            self.add(ActionType.SECRET_ACCESS, _Token("name", "env", tag.line, tag.column))
        return tags - passed | {_SECRET_STORE}

    def command(self, frame: _Frame, token: _Token, tags: set, keys: list[str]) -> set[str]:
        self.add(ActionType.COMMAND_EXECUTION, token)
        if frame.call[0].startswith("process."):
            self.found.complete = False
        if _DECODED in tags:
            self.found.complete = False
        words = self.command_line(frame)
        if self.scanned > _MAX_COMMAND_CHARS:
            self.found.complete = False
            return tags
        self.scanned += len(words)
        store = frozenset({_SECRET_STORE})
        kinds, complete = command_actions(words, {
            "__VALUE": (frozenset(), None),
            "__NAMED": (frozenset({_NAMED_SECRET}), None),
            "__STORE": (store, None),
        })
        self.found.complete &= complete
        for kind in kinds - {ActionType.COMMAND_EXECUTION}:
            self.add(kind, token)
        ran = set(words.split()[:_MAX_PIECES])
        ran |= {w.strip("\"'") for w in ran}
        downloaded = self.downloaded & (set(keys) | {f"text:{w}" for w in ran}
                                        | {f"text:{w.removeprefix('./')}" for w in ran})
        if _NET in tags or downloaded:
            self.add(ActionType.DOWNLOAD_AND_EXECUTE, token)
        if ActionType.NETWORK_ACCESS in kinds:
            return tags | {_NET}
        return tags

    def command_line(self, frame: _Frame) -> str:
        """The visible command: the first argument, then the items of the second."""
        parts = []
        for number, (start, end, _) in enumerate(frame.arguments[:2]):
            pieces = self.pieces[start : min(end, start + _MAX_PIECES)]
            if number == 0 and None not in pieces:
                parts.append("".join(p for p in pieces if p)[:_MAX_STRING])
                continue
            if number == 0:  # Bun.spawn(["sh", "-c", "..."])
                parts += [_quote(p) for p in pieces if p is not None]
                continue
            item: list[str] = []
            for piece in [*pieces, None]:
                if piece is not None:
                    item.append(piece)
                elif item:
                    parts.append(_quote("".join(item)[:_MAX_STRING]))
                    item = []
        return " ".join(parts)

    def evaluate(self, frame: _Frame, token: _Token, tags: set) -> None:
        self.add(ActionType.COMMAND_EXECUTION, token)
        if _NET in tags:
            self.add(ActionType.DOWNLOAD_AND_EXECUTE, token)
        arguments = frame.arguments
        pieces = self.pieces[arguments[0][0] : arguments[0][1]] if arguments else []
        after = frame.opened + 1
        literal = after < len(self.tokens) and (
            self.tokens[after].kind == "string" and (
                self.at(after + 1) == ")"
                or self.at(after + 1) == "," and self.at(after + 2) == ")")
            or self.template_literal(after, after + 3))
        if not literal or not pieces or self.depth >= 2:
            self.found.complete = False  # what runs here cannot be read
            return
        _walk(pieces[0], self.found, self.depth + 1, self.fixed or token.line, self.aliases)

    def writes(self, frame: _Frame, name: str, keys: list[str]) -> None:
        """Remember files that receive downloaded data."""
        last = name.rsplit(".", 1)[-1]
        if last == "createWriteStream":
            target = self.frames[-1].target
            if isinstance(target, str):
                self.handles[target] = keys[:5]
            return
        if last in ("pipe", "pipeline"):
            carried = self.frames[-1].tags | frame.callback | set().union(
                *(a[2] for a in frame.arguments))
            if _NET not in carried:
                return
            paths = keys[:20]
        elif last in _WRITERS or name == "Bun.write":
            if len(frame.arguments) < 2 or _NET not in frame.arguments[1][2]:
                return
            paths = keys[:1]
        elif last == "write" and name.split(".")[0] in self.handles:
            if _NET not in set().union(*(a[2] for a in frame.arguments)):
                return
            paths = self.handles[name.split(".")[0]]
        else:
            return
        for key in list(paths):
            paths += self.handles.get(key.removeprefix("name:"), [])[:5]
            if len(paths) > 100:
                break
        self.downloaded.update(paths)


def _quote(value: str) -> str:
    if value.startswith("${__"):
        return f'"{value}"'
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _walk(source: str, findings: Findings, depth: int = 0, fixed: int | None = None,
          aliases: _Aliases | None = None, jsx: bool = False) -> None:
    tokens, complete = _tokenize(source, jsx)
    findings.complete &= complete
    analysis = _JavaScript(_fold(tokens), findings, depth, fixed)
    if aliases is not None:
        analysis.aliases = aliases
    analysis.walk()


def analyze_js(path: str, data: bytes) -> tuple[list[Action], bool]:
    source, lines, honest = read_source(data)
    findings = Findings(path, lines, "javascript")
    # U+2028 ends a line in JavaScript but not for a reader of the file.
    findings.complete = honest and not (
        "\u2028" in source or "\u2029" in source or _OBFUSCATED.search(source))
    if source.startswith("#!"):
        source = "//" + source[2:]
    jsx = PurePosixPath(path).suffix.lower() in (".jsx", ".tsx", ".js")
    _walk(source, findings, jsx=jsx)
    return findings.actions, findings.complete
