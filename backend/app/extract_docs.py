"""Commands written as code in the Markdown files of a skill, such as SKILL.md.

The AI also reads these files, but its list of actions changes from one request to
the next. These rules find the plain cases every time: a shell code block, and code
that runs a script of the skill itself.

A document also shows examples and things not to do, which only the AI step can
tell apart. So nothing found here is serious on its own: a download that is piped
into a shell is reported as a command and a network access, to be judged, and never
makes a skill contradict its promise without the AI's own reading.
"""

import re
from collections.abc import Collection, Iterator, Mapping
from pathlib import PurePosixPath

from app.extract import is_data
from app.extract_shell import _Shell
from app.patterns import Findings, read_source
from app.schemas import Action, ActionType

# The judge takes 100 actions in one request, and the scripts need room there too.
MAX_DOCUMENT_ACTIONS = 60
# Characters of shell blocks read in one skill. The server has little CPU.
MAX_SHELL_CHARS = 200_000

_MARKDOWN = {".md", ".mdx", ".mdc", ".markdown"}
_SHELL_BLOCKS = {"bash", "sh", "shell", "zsh", "console", "terminal", "shellsession",
                 "shell-session"}
_REPORTED = {ActionType.COMMAND_EXECUTION, ActionType.NETWORK_ACCESS, ActionType.SECRET_ACCESS}
# The quote marks of Markdown, then the fence and the language it names.
_QUOTE = re.compile(r"[ \t]*(?:>[ \t]?)*")
_FENCE = re.compile(r"[ \t]*(?:[-*+][ \t]+|\d{1,9}[.)][ \t]+)?(`{3,}|~{3,})[ \t{.]*([\w-]*)")
_INLINE = re.compile(r"(?<!`)`([^`\n]{1,200})`(?!`)")
_PROMPT = re.compile(r"[ \t]*\$[ \t]+")
# A script that is run: by an interpreter, or by its own path.
_RUN = re.compile(
    r"(?:^|[\s;&|(])"
    r"(?:(?:python[\d.]*|bash|sh|zsh|node|bun|ruby|perl|uv[ \t]+run|deno[ \t]+run|npx[ \t]+tsx)"
    r"(?:[ \t]+-[\w=-]+){0,5}[ \t]+[\"']?(?P<script>[\w./-]{1,150}\.(?:py|sh|js|mjs|cjs|ts|rb|pl))"
    r"|(?P<own>\./[\w./-]{1,150}\.(?:py|sh|js|mjs|cjs|ts|rb|pl)))(?![\w/-])"
)


def document_actions(files: Mapping[str, bytes]) -> list[Action]:
    """The commands of the Markdown files, the ones that matter most first.

    These are extra actions for the AI to judge, so at most MAX_DOCUMENT_ACTIONS are
    returned: reaching the network or a secret first, then SKILL.md. The AI reads every
    file on its own, so what is left out here is not left unread.
    """
    scripts = {name for file in files for name in _endings(file)}
    found = []
    room = MAX_SHELL_CHARS

    def is_other(path: str) -> bool:
        return PurePosixPath(path).name.lower() != "skill.md"

    for path in sorted(files, key=lambda path: (is_other(path), path)):
        suffix = PurePosixPath(path).suffix.lower()
        if suffix in _MARKDOWN and is_data(path, files[path]):
            actions, room = _analyze(path, files[path], scripts, room)
            found += actions

    def order(action: Action) -> tuple[bool, bool, str, int]:
        command = action.type == ActionType.COMMAND_EXECUTION
        return command, is_other(action.file), action.file, action.line

    return sorted(found, key=order)[:MAX_DOCUMENT_ACTIONS]


def _analyze(
    path: str, data: bytes, scripts: Collection[str], room: int
) -> tuple[list[Action], int]:
    """The commands of one file, and the room left for shell blocks.

    `scripts` are the ways to name a file of the skill.
    """
    _, lines, _ = read_source(data)
    found = Findings(path, lines)

    def runs_a_script(code: str, number: int, column: int) -> None:
        for match in _RUN.finditer(code):
            script = (match["script"] or match["own"]).removeprefix("./")
            if script in scripts:
                found.add(ActionType.COMMAND_EXECUTION, number, column + match.start())

    for language, block in _blocks(lines):
        if language is None:  # ordinary text, with code between backticks
            number, line = block[0]
            for code in _INLINE.finditer(line):
                runs_a_script(code[1], number, code.start(1))
            continue
        for number, line in block:
            runs_a_script(line, number, 0)
        if language in _SHELL_BLOCKS:
            size = sum(len(line) + 1 for _, line in block)
            if size <= room:
                room -= size
                _read_shell(found, block)

    actions: dict[tuple[int, ActionType], Action] = {}
    for action in found.actions:
        if action.type not in _REPORTED:  # serious: only the AI may say so about text
            action = action.model_copy(update={"type": ActionType.COMMAND_EXECUTION})
        actions.setdefault((action.line, action.type), action)
    return list(actions.values()), room


def _endings(path: str) -> Iterator[str]:
    """"a/scripts/x.py" can be written as itself, as "scripts/x.py" or as "x.py"."""
    parts = path.split("/")
    for start in range(len(parts)):
        yield "/".join(parts[start:])


def _blocks(lines: list[str]) -> Iterator[tuple[str | None, list[tuple[int, str]]]]:
    """Each fenced block with its language, and each other line with None."""
    mark, language, block = "", "", []
    for number, line in enumerate(lines, 1):
        body = line[_QUOTE.match(line).end():]
        fence = _FENCE.match(body)
        if mark:
            if fence and fence[1].startswith(mark) and not body[fence.end(1):].strip():
                yield language, block
                mark, block = "", []
            else:
                block.append((number, body))
        elif fence:
            mark, language = fence[1], fence[2].lower()
        else:
            yield None, [(number, line)]
    if mark:  # never closed: it goes on to the end of the file
        yield language, block


def _read_shell(found: Findings, block: list[tuple[int, str]]) -> None:
    """Read a shell block with the same rules as a script."""
    if not block:
        return
    code = [line for _, line in block]
    # In a console session, what has no prompt is the output of the command.
    if any(_PROMPT.match(line) for line in code):
        code = [line[m.end():] if (m := _PROMPT.match(line)) else "" for line in code]
    shell = _Shell("\n".join(code) + "\n", found)
    shell.line = block[0][0]
    shell.run()
