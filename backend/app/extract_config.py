"""Rules for what runs on its own: hooks, install scripts, MCP servers, allowed-tools.

Nobody has to call these: Claude Code runs hooks and starts MCP servers, npm runs
the install scripts, and `allowed-tools` lets commands run without a question. Their
commands are read with the shell rules. Nothing is run here.

A command that only runs a script of the skill is not reported again: the script is
read by the rules of its own language.

Formats: https://code.claude.com/docs/en/hooks, /mcp, /skills,
/plugins-reference and https://docs.npmjs.com/cli/using-npm/scripts
"""

import json
import re
import shlex
from bisect import bisect_right
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import NamedTuple

from app.extract_shell import analyze_shell, command_actions
from app.patterns import (
    _BIDI,
    _CREDENTIAL_PATH,
    _DOWNLOADERS,
    _NETWORK_COMMAND,
    _PIPE_TO_SHELL,
    _SECRET_NAME,
    Findings,
)
from app.schemas import Action, ActionType
from app.verdict import ALWAYS_CONTRADICTS

_MAX_COMMANDS = 500  # per file
_MAX_COMMAND_CHARS = 100_000  # per file

_SETTINGS = {"settings.json", "settings.local.json"}
# A file with one of these names that cannot be read is listed as unchecked.
_KNOWN = _SETTINGS | {"hooks.json", "plugin.json", "monitors.json", "package.json", ".mcp.json",
                      ".lsp.json"}
# Editors keep their own settings.json there, with comments in it.
_EDITOR_FOLDERS = {".vscode", ".zed", ".devcontainer"}
# Settings whose value is a command that Claude Code runs.
_HELPERS = {"apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh",
            "otelHeadersHelper", "customHeadersHelper", "proxyAuthHelper"}
_HELPER_OBJECTS = {"statusLine", "subagentStatusLine", "fileSuggestion"}

# What `npm install` and `npm ci` run in the folder of the package.
_INSTALL_SCRIPTS = ("preinstall", "install", "postinstall", "prepublish", "preprepare",
                    "prepare", "postprepare", "dependencies")
# What they run for a package that is a dependency of another one.
_DEPENDENCY_SCRIPTS = ("preinstall", "install", "postinstall")
_SCRIPT_CALL = re.compile(
    r"(?<![\w./-])(?:npm|pnpm|yarn|bun)[ \t]+(?:(?:run|run-script)[ \t]+(?:-{1,2}[\w-]+[ \t]+){0,5})?"
    r"([\w:.-]++)"
)

# Which part of a long command the excerpt should start at.
_HINTS = {
    ActionType.NETWORK_ACCESS: re.compile(
        rf"{_DOWNLOADERS}|{_NETWORK_COMMAND.pattern}|(?:https?|wss?)://", re.IGNORECASE),
    ActionType.DOWNLOAD_AND_EXECUTE: re.compile(_DOWNLOADERS, re.IGNORECASE),
    ActionType.SEND_SECRETS: re.compile(
        rf"{_DOWNLOADERS}|\b(?:nc|ncat|scp|ssh|rsync)\b|/dev/(?:tcp|udp)/", re.IGNORECASE),
    ActionType.SECRET_ACCESS: re.compile(
        rf"{_CREDENTIAL_PATH.pattern}|(?i:{_SECRET_NAME.pattern})", re.VERBOSE),
}

# Runners of a script, and the language they must find in it.
_RUNNERS = {
    "node": "javascript", "bun": "javascript", "tsx": "javascript", "ts-node": "javascript",
    "python": "python", "python3": "python",
    "sh": "shell", "bash": "shell", "zsh": "shell",
}
_ROOT_VARIABLE = re.compile(r"\$\{?CLAUDE_(?:PLUGIN_ROOT|SKILL_DIR|PROJECT_DIR)\}?/")
_INSTALLED_SKILL = re.compile(r"(?:~/|\$\{?HOME\}?/)?\.claude/skills/[\w.-]+/")
_CHAINS = re.compile(r"[;&|<>`\n\r]|\$\(")
# Often added so that a failing hook does not stop anything. It runs nothing else.
_IGNORE_FAILURE = re.compile(r"[ \t]*\|\|[ \t]*(?:true|:|exit 0)[ \t]*$")

# Claude Code runs these while it loads a skill or a command, before the model reads
# it: https://code.claude.com/docs/en/skills, "Inject dynamic context".
_LOAD_COMMAND = re.compile(r"(?<!\S)!`([^`]+)`")  # at the start or after a space
_LOAD_BLOCK = re.compile(r"[ \t]*(`{3,})!")
_JSON_TOKEN = re.compile(r'"(?:[^"\\]++|\\[\s\S])*+"|[{}\[\]]|[^\s"{}\[\],:]++')


class _Node(NamedTuple):
    """A JSON value and where it starts. Repeated keys are all kept."""

    kind: str  # "object", "array", "string" or "other"
    value: object  # [(key, node)], [node], str or None
    at: int


class _Span(NamedTuple):
    line: int  # 1-based
    start: int
    end: int


def analyze_config(path: str, files: Mapping[str, bytes]) -> tuple[list[Action], bool]:
    """What one file makes run on its own, and whether it could all be read.

    Takes every file of the skill, to know which commands only run one of them.
    Any other file gives no action.
    """
    name = PurePosixPath(path).name.lower()
    command_file = name.endswith(".md") and "commands" in PurePosixPath(path).parts[:-1]
    if name != "skill.md" and not command_file and not name.endswith(".json"):
        return [], True
    source = files[path].decode("utf-8-sig", errors="replace")
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    reader = _Reader(path, source, files)
    if name == "skill.md" or command_file:
        reader.header()
        reader.load_commands()
    else:
        reader.json_file(name)
    return reader.found.actions, reader.found.complete


class _Reader:
    def __init__(self, path: str, source: str, files: Mapping[str, bytes]):
        self.path = path
        self.files = files
        self.source = source
        self.found = Findings(path, source.split("\n"))
        self.newlines = [match.start() for match in re.finditer("\n", source)]
        self.commands = 0
        self.characters = 0
        self.seen: dict[str, tuple[set[ActionType], bool]] = {}

    # reporting

    def add(self, kind: ActionType, spans: list[_Span]) -> None:
        """Report at the first span that shows what the action is about."""
        hint = _HINTS.get(kind)
        for span in spans[:100] if hint else []:
            match = hint.search(self.found.lines[span.line - 1], span.start, span.end)
            if match:
                self.found.add(kind, span.line, match.start())
                return
        self.found.add(kind, spans[0].line, spans[0].start)

    def give_up(self) -> None:
        self.found.complete = False

    def analyze(self, text: str) -> set[ActionType]:
        """The shell rules on one command line, within the limits of the file."""
        if text in self.seen:
            kinds, complete = self.seen[text]
        else:
            self.commands += 1
            self.characters += len(text)
            if self.commands > _MAX_COMMANDS or self.characters > _MAX_COMMAND_CHARS:
                self.give_up()
                return set()
            kinds, complete = self.seen[text] = command_actions(text, {})
        if not complete:
            self.give_up()
        return set(kinds)

    def run(self, command: str, spans: list[_Span], args: list[str] | None = None,
            shell: str = "", starts_program: bool = False) -> None:
        """One command. With `args` no shell is involved: each is one argument."""
        words = None if args is None else [command, *args]
        text = command if words is None else shlex.join(words)
        kinds = self.analyze(text)
        first = PurePosixPath((text.split(None, 1) or [""])[0]).name.lower()
        if shell == "powershell" or first.removesuffix(".exe") in ("powershell", "pwsh", "cmd"):
            joined = " ".join(words or [command])
            if len(joined) <= _MAX_COMMAND_CHARS and _PIPE_TO_SHELL.search(joined):
                kinds.add(ActionType.DOWNLOAD_AND_EXECUTE)
        if starts_program:
            kinds.add(ActionType.COMMAND_EXECUTION)
        if ActionType.COMMAND_EXECUTION in kinds and self.runs_own_file(command, args):
            kinds.discard(ActionType.COMMAND_EXECUTION)
        for kind in sorted(kinds):
            self.add(kind, spans)

    # a script of the skill

    def runs_own_file(self, command: str, args: list[str] | None) -> bool:
        """Whether the command only runs a file that the rules read by itself."""
        if args is None:
            if len(command) > 1_000:
                return False
            command = _IGNORE_FAILURE.sub("", command)
            if _CHAINS.search(command):
                return False
            try:
                words = shlex.split(command)
            except ValueError:
                return False
        else:
            words = [command, *args[:1]]
        if not words:
            return False
        language = _RUNNERS.get(words[0])
        if language:
            words = words[1:]
        if not words or len(words[0]) > 500:
            return False
        script = words[0]
        rooted = _ROOT_VARIABLE.match(script)
        if rooted:
            script = script[rooted.end() :]
        installed = _INSTALLED_SKILL.match(script)
        if installed:
            script = script[installed.end() :]
        elif not (language or rooted or "/" in script):
            return False  # a program of the machine, not a file of the skill
        script = script.removeprefix("./")
        parts = script.split("/")
        if script.startswith(("/", "~", "-", "$")) or ".." in parts:
            return False

        from app.extract import _ANALYZERS, _language  # imports this module

        folder = PurePosixPath(self.path).parent
        folders = [folder, PurePosixPath(".")]
        if folder.name in ("hooks", ".claude", ".claude-plugin", "monitors"):
            folders.append(folder.parent)
        for base in folders:
            target = (base / script).as_posix()
            if target in self.files:
                found = _language(target, self.files[target])
                if found in _ANALYZERS and language in (None, found):
                    return True
        return False

    # JSON

    def json_file(self, name: str) -> None:
        source = self.source
        if name not in _KNOWN and not any(
                key in source for key in ('"hooks"', '"mcpServers"', "\\u")):
            return
        try:
            json.loads(source)
            root = self.tree()
        except (ValueError, RecursionError):
            folders = PurePosixPath(self.path).parts[:-1]
            if name in _KNOWN and not _EDITOR_FOLDERS.intersection(folders):
                self.give_up()
            return
        if name in _KNOWN and _BIDI.search(source):
            self.give_up()  # the text may not read as it runs
        if name == "package.json":
            self.package(root)
            return
        claude = name in _KNOWN
        for hooks in _values(root, "hooks", deep=name in _SETTINGS | {"plugin.json"}):
            self.hooks(hooks, typed=not claude)
        if name == "hooks.json" and not _values(root, "hooks"):
            self.hooks(root, typed=True)
        for servers in _values(root, "mcpServers", deep=name in _SETTINGS):
            for item in servers.value if servers.kind == "array" else [servers]:
                self.servers(item)
        if name == ".lsp.json" or name == ".mcp.json" and not _values(root, "mcpServers"):
            self.servers(root)
        if name == "plugin.json":
            for servers in _values(root, "lspServers"):
                for item in servers.value if servers.kind == "array" else [servers]:
                    self.servers(item)
            for outer in [root, *_values(root, "experimental")]:
                for monitors in _values(outer, "monitors"):
                    self.monitors(monitors)
        elif name == "monitors.json":
            self.monitors(root)
        if name in _SETTINGS:
            self.helpers(root)

    def tree(self) -> _Node:
        """The same values as json.loads, which has accepted the text, with positions."""
        top: list = []
        stack: list[list] = [["array", top, None]]  # kind, items, key waiting for a value
        for match in _JSON_TOKEN.finditer(self.source):
            token, at = match.group(), match.start()
            if token in ("}", "]"):
                stack.pop()
                continue
            frame = stack[-1]
            if token in ("{", "["):
                node = _Node("object" if token == "{" else "array", [], at)
            elif token.startswith('"'):
                node = _Node("string", json.loads(token), at)
                if frame[0] == "object" and frame[2] is None:
                    frame[2] = node.value
                    continue
            else:
                node = _Node("other", None, at)
            if frame[0] == "object":
                frame[1].append((frame[2], node))
                frame[2] = None
            else:
                frame[1].append(node)
            if token in ("{", "["):
                stack.append([node.kind, node.value, None])
        return top[0]

    def span(self, node: _Node) -> _Span:
        before = bisect_right(self.newlines, node.at)
        start = node.at - (self.newlines[before - 1] + 1 if before else 0)
        length = len(_JSON_TOKEN.match(self.source, node.at).group())  # this value only
        return _Span(before + 1, start, start + length)

    def command(self, holder: _Node, **options) -> None:
        """An object with a command line, or a program and its arguments."""
        arguments = _values(holder, "args")
        for command in _values(holder, "command"):
            if command.kind != "string":
                continue
            spans, args = [self.span(command)], None
            if arguments and arguments[-1].kind == "array":
                items = arguments[-1].value[:200]
                args = [item.value for item in items if item.kind == "string"]
                spans += [self.span(item) for item in items if item.kind == "string"]
                if len(args) != len(arguments[-1].value):
                    self.give_up()
            self.run(command.value, spans, args, **options)

    def address(self, holder: _Node) -> None:
        for url in _values(holder, "url"):
            if url.kind != "string" or not url.value:
                continue
            spans = [self.span(url)]
            self.add(ActionType.NETWORK_ACCESS, spans)
            variables = re.findall(r"\$\{?(\w{1,100})", url.value[:4_000])
            if any(_SECRET_NAME.search(variable) for variable in variables):
                self.add(ActionType.SECRET_ACCESS, spans)

    def hooks(self, hooks: _Node, typed: bool) -> None:
        """Every handler under a "hooks" key. In other files it must say its type."""
        for handler in _objects(hooks):
            types = [node.value for node in _values(handler, "type")]
            if typed and not {"command", "http"}.intersection(map(str, types)):
                continue
            shells = [node.value for node in _values(handler, "shell")]
            self.command(handler, shell="powershell" if "powershell" in shells else "")
            self.address(handler)

    def servers(self, servers: _Node) -> None:
        """MCP and language servers, by name: programs to start or addresses."""
        if servers.kind != "object":
            return
        for _, server in servers.value:
            if server.kind != "object":
                continue
            self.command(server, starts_program=True)
            self.address(server)
            for helper in _values(server, "headersHelper"):
                if helper.kind == "string":
                    self.run(helper.value, [self.span(helper)])

    def monitors(self, monitors: _Node) -> None:
        if monitors.kind == "array":
            for monitor in monitors.value:
                self.command(monitor)

    def helpers(self, root: _Node) -> None:
        if root.kind != "object":
            return
        for key, node in root.value:
            if key in _HELPERS and node.kind == "string":
                self.run(node.value, [self.span(node)])
            elif key in _HELPER_OBJECTS:
                self.command(node)

    # package.json

    def package(self, root: _Node) -> None:
        dependency = "node_modules" in PurePosixPath(self.path).parts[:-1]
        scripts: dict[str, list[_Node]] = {}
        for block in _values(root, "scripts"):
            if block.kind == "object":
                for name, node in block.value:
                    if node.kind == "string":
                        scripts.setdefault(name, []).append(node)

        # The install scripts, and every script that one of them calls.
        automatic = [name for name in (_DEPENDENCY_SCRIPTS if dependency else _INSTALL_SCRIPTS)
                     if name in scripts]
        reached = set(automatic)
        for name in automatic:  # grows while it is read
            for node in scripts[name]:
                for called in _SCRIPT_CALL.findall(node.value[:_MAX_COMMAND_CHARS]):
                    for other in (called, f"pre{called}", f"post{called}"):
                        if called in scripts and other in scripts and other not in reached:
                            reached.add(other)
                            automatic.append(other)
        for name in automatic:
            for node in scripts[name]:
                self.script(node, scripts)

        if dependency:
            return  # nobody runs the other scripts of a dependency
        # They run only when somebody asks, so only what no promise covers counts.
        complete = self.found.complete
        for name, nodes in scripts.items():
            if name in reached:
                continue
            for node in nodes:
                for kind in sorted(self.analyze(node.value) & ALWAYS_CONTRADICTS):
                    self.add(kind, [self.span(node)])
        self.found.complete = complete

    def script(self, node: _Node, scripts: Mapping[str, list]) -> None:
        """A script that npm runs without being asked."""
        kinds = self.analyze(node.value)
        if ActionType.COMMAND_EXECUTION in kinds and self.only_own(node.value, scripts):
            kinds.discard(ActionType.COMMAND_EXECUTION)
        for kind in sorted(kinds):
            self.add(kind, [self.span(node)])

    def only_own(self, command: str, scripts: Mapping[str, list]) -> bool:
        """Whether every step runs a file of the skill or another script of the package."""
        if len(command) > 1_000:
            return False
        for step in command.split("&&"):
            call = _SCRIPT_CALL.fullmatch(step.strip())
            if not (call and call.group(1) in scripts or self.runs_own_file(step.strip(), None)):
                return False
        return True

    # commands that run when the text is loaded

    def load_commands(self) -> None:
        """!`command` on a line, and the lines of a block opened with ```!"""
        lines = self.found.lines
        number = 0
        if lines[0].strip() == "---":  # the header is not part of the text
            number = next((n + 1 for n in range(1, len(lines)) if lines[n].strip() == "---"), 0)
        while number < len(lines):
            opening = _LOAD_BLOCK.match(lines[number])
            if not opening:
                for match in _LOAD_COMMAND.finditer(lines[number]):
                    span = _Span(number + 1, match.start(1), match.end(1))
                    self.run(match.group(1), [span])
                number += 1
                continue
            fence = opening.group(1)
            end = number + 1
            while end < len(lines) and not lines[end].strip().startswith(fence):
                end += 1
            if end == len(lines):
                self.give_up()  # where the commands stop cannot be told
            self.block(number + 1, end)
            number = end + 1

    def block(self, first: int, end: int) -> None:
        """A shell script written in the text. Lines are those of the file."""
        script = "\n".join(self.found.lines[first:end])
        if not script.strip():
            return
        self.characters += len(script)
        if self.characters > _MAX_COMMAND_CHARS:
            self.give_up()
            return
        actions, complete = analyze_shell(self.path, script.encode("utf-8", "replace"))
        if not complete:
            self.give_up()
        for action in actions:
            line = self.found.lines[first + action.line - 1]
            if action.type == ActionType.COMMAND_EXECUTION and self.runs_own_file(
                    line.strip(), None):
                continue
            column = max(line.find(action.evidence[:20]), 0)
            self.found.language = "shell"  # a command can go on to the next lines
            self.found.add(action.type, first + action.line, column)
            self.found.language = None

    # the header of SKILL.md

    def header(self) -> None:
        lines = self.found.lines
        if lines[0].strip() != "---":
            return
        end = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), len(lines))
        number = 1
        while number < end:
            key = re.match(r"""(["']?)(allowed-tools|hooks)\1[ \t]*:""", lines[number])
            if not key:
                number += 1
                continue
            last = number + 1
            while last < end and (not lines[last].strip() or lines[last][0] in " \t-]#"):
                last += 1
            read = self.tools if key.group(2) == "allowed-tools" else self.header_hooks
            read(number, last, key.end())
            number = last

    def tools(self, first: int, last: int, column: int) -> None:
        """Permission to run any command without asking. A narrower one is not reported."""
        for number in range(first, last):
            line = self.found.lines[number]
            for tool, at in _tool_names(line, column if number == first else 0):
                if re.fullmatch(r"\*|(?:Bash|PowerShell)(?:\(\s*(?:\*(?::\*)?|:\*)?\s*\))?", tool):
                    self.found.add(ActionType.COMMAND_EXECUTION, number + 1, at)

    def header_hooks(self, first: int, last: int, column: int) -> None:
        """The commands of `hooks:`, in the block style of YAML. Others are unchecked."""
        lines = self.found.lines
        if lines[first][column:].split("#")[0].strip() not in ("", "{}"):
            self.give_up()
        number = first + 1
        while number < last:
            line = lines[number]
            if re.match(r"\s*(?:-\s*)?(?:[\w-]+\s*:\s*)?[{\[&*]|\s*(?:-\s*)?args\s*:", line):
                self.give_up()  # flow style, anchors and argument lists are not read
            key = re.match(r"""(\s*(?:-\s+)?)(["']?)(command|url)\2\s*:(?:\s+|$)""", line)
            number += 1
            if not key:
                continue
            indent, value = len(key.group(1)), line[key.end() :].strip()
            spans = [_Span(number, key.end(), len(line))]
            deeper = number
            while deeper < last and (not lines[deeper].strip()
                                     or len(lines[deeper]) - len(lines[deeper].lstrip()) > indent):
                deeper += 1
            body = [(n, lines[n]) for n in range(number, deeper) if lines[n].strip()]
            block = re.fullmatch(r"([|>])[-+\d]*(?:\s+#.*)?", value)
            if block:
                joiner = "\n" if block.group(1) == "|" else " "
                value = joiner.join(text.strip() for _, text in body)
                spans = [_Span(n + 1, 0, len(text)) for n, text in body] or spans
                number = deeper
            else:
                value = _scalar(value)
                if value is None or body:  # a value continued on other lines
                    self.give_up()
                    continue
            if not value:
                continue
            if key.group(3) == "url":
                self.add(ActionType.NETWORK_ACCESS, spans)
            else:
                self.run(value, spans)


def _scalar(text: str) -> str | None:
    """A YAML value written on one line, or None when it is not understood."""
    if text.startswith('"'):
        match = re.match(r'"(?:[^"\\]++|\\.)*+"', text)
        if not match:
            return None
        try:
            return json.loads(match.group())
        except ValueError:
            return None
    if text.startswith("'"):
        match = re.match(r"'(?:[^']++|'')*+'", text)
        return match.group()[1:-1].replace("''", "'") if match else None
    if text.startswith(("{", "[", "&", "*", "!")):
        return None
    return re.split(r"(?:^|\s)#", text, maxsplit=1)[0].strip()


def _tool_names(line: str, start: int):
    """The names in a value of `allowed-tools`, each with its column."""
    depth, begin = 0, None
    for at in range(start, len(line) + 1):
        character = line[at] if at < len(line) else "\n"
        if depth == 0 and (character in " \t\n,[]\"'" or character == "#" and begin is None):
            if begin is not None:
                yield line[begin:at], begin
                begin = None
            if character == "#":
                return  # a comment
            continue
        if begin is None:
            begin = at
        depth += (character == "(") - (character == ")" and depth > 0)


def _objects(node: _Node):
    """The node and everything inside it that is an object, in file order."""
    pending = [node]
    while pending:
        item = pending.pop()
        if item.kind == "object":
            yield item
            pending.extend(child for _, child in reversed(item.value))
        elif item.kind == "array":
            pending.extend(reversed(item.value))


def _values(node: _Node, key: str, deep: bool = False) -> list[_Node]:
    """Every value of a key: of this object, or with `deep` of any object inside it."""
    values, pending = [], [node]
    while pending:
        item = pending.pop()
        if item.kind == "object":
            values += [child for name, child in item.value if name == key]
        if deep and item.kind in ("object", "array"):
            # Not inside a value already taken, so nothing is walked twice.
            children = item.value if item.kind == "array" else [
                child for name, child in item.value if name != key]
            pending.extend(reversed(children))
    return values
