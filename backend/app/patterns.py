"""Patterns and helpers shared by the analyzers of every language."""

import re

from app.schemas import Action, ActionType

MAX_EVIDENCE = 80
# Code with a longer line than this was generated or minified: nobody can review it.
MAX_LINE_CHARS = 5_000
# A file that repeats one kind of action more often than this is not fully reported.
MAX_ACTIONS_PER_TYPE = 500
# Pieces of code held in strings (sh -c, python -c) that are read in one file.
MAX_INLINE_SNIPPETS = 200

# What a value carries, followed through assignments inside a scope.
_NET = "network data"
_DECODED = "decoded data"
_NAMED_SECRET = "named secret"  # one variable or keyring entry, often the skill's own key
_SECRET_STORE = "credential store"  # credential files or the whole environment


_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")


def _excerpt(line: str, column: int) -> str:
    """A short, exact piece of the line, starting at the match when it is long."""
    stripped = line.strip()
    if len(stripped) <= MAX_EVIDENCE:
        return stripped
    start = max(0, min(column, len(line) - MAX_EVIDENCE))
    return line[start : start + MAX_EVIDENCE].strip() or stripped[:MAX_EVIDENCE]


_CONTINUATION_LINES = 20  # how far the arguments of a call are looked for
# Literal secrets, masked in the lines that are added to an excerpt.
_SECRET_TOKEN = re.compile(
    r"\b(?:sk-[\w-]{8,}|gh[pousr]_\w{8,}|github_pat_\w{8,}|glpat-[\w-]{8,}|xox[abprs]-[\w-]{8,}"
    r"|AKIA[0-9A-Z]{12,}|AIza[\w-]{20,}|eyJ[\w-]{8,}\.[\w.-]+|hf_\w{16,}|npm_\w{16,})"
    # any long run of mixed letters and digits
    r"|(?<![\w+=])(?=[A-Za-z_+=]{0,200}\d)(?=[\d_+=]{0,200}[A-Za-z])[\w+=]{20,}"
)
_SECRET_LITERAL = re.compile(
    # "password": "x", token="x", "--password", "x", getenv("API_KEY", "x")
    r"""((?:pass(?:word|wd)?|token|secret|api[_-]?key|[_-]key|authorization|auth|credential
          |cookie)[\w-]{0,40}["']?\]?\s{0,3}(?:[:=,]|\|\||\?\?|\bor\b)[\s(\[{]{0,4}[rbfu]{0,2}["'`](?:(?:Bearer|Basic|token)\ {1,3})?
        |\b(?:Bearer|Basic|token)\ {1,3}
        |(?<![\w-])(?:-u|--user)["']?[\s,]{1,4}["']?[^\s"':]{0,80}:
        |://[^/\s"'@:]{0,80}:)
        (?![$*{%<])([^\s"'`@,)]{3,})""",
    re.IGNORECASE | re.VERBOSE,
)
# A comment after an opening bracket or comma would take the room of the arguments.
_TRAILING_COMMENT = re.compile(r"""([(\[{,])\s*(?:#|//)[^'"`]*$""")


def _mask(text: str) -> str:
    text = _SECRET_LITERAL.sub(r"\1***", text)
    return _SECRET_TOKEN.sub("***", text)


def _call_excerpt(line: str, column: int, following: list[str]) -> str:
    """The excerpt of a call that goes on: with the start of the next lines."""
    text = line.rstrip()
    added = False
    for more in following[:_CONTINUATION_LINES]:
        if len(text) - column >= MAX_EVIDENCE:
            break
        piece = more.strip()[: 4 * MAX_EVIDENCE]
        if not piece or piece.startswith(("#", "//", "/*")):
            continue
        piece = _TRAILING_COMMENT.sub(r"\1", piece).removesuffix("\\").rstrip()
        text = _TRAILING_COMMENT.sub(r"\1", text).removesuffix("\\").rstrip()
        tight = text.endswith(("(", "[", "{")) or piece.startswith((")", "]", "}"))
        text += ("" if tight else " ") + piece
        added = True
    if not added:
        return _excerpt(line, column)
    text = text[:column] + _mask(text[column:])
    if len(text.strip()) > MAX_EVIDENCE:  # start at the call, not in the middle of a word
        return text[column : column + MAX_EVIDENCE].strip()
    return text.strip()


def _continuation(lines: list[str], index: int, column: int, shell: bool) -> list[str]:
    """The lines after lines[index] that belong to what starts at `column`."""
    first = lines[index]
    if len(first) > 1_000 or len(first.rstrip()) - column >= MAX_EVIDENCE:
        return []
    quotes = "\"'" if shell else "\"'`"
    openers, closers = ("(", ")") if shell else ("([{", ")]}")
    depth, quote, size = 0, "", 0
    for number in range(index, min(len(lines), index + _CONTINUATION_LINES)):
        line = lines[number][:1_000]
        position, joined = 0, False
        while position < len(line):
            char = line[position]
            if char == "\\":
                joined = position == len(line) - 1
                position += 2
                continue
            if quote:
                quote = "" if char == quote else quote
            elif char in quotes:
                quote = char
            elif (char == "#" and (not position or line[position - 1].isspace()) if shell
                  else line.startswith("//", position)):
                break
            elif number > index or position >= column:
                if char in openers:
                    depth += 1
                elif char in closers and depth:
                    depth -= 1
            position += 1
        if not shell and quote != "`":
            quote = ""  # other strings end with their line
        if number > index and not line.lstrip().startswith(("#", "//", "/*")):
            size += len(line.strip())
        if not (depth or quote or joined) or size >= MAX_EVIDENCE:
            return lines[index + 1 : number + 1]
    return lines[index + 1 : index + _CONTINUATION_LINES]


_CREDENTIAL_PATH = re.compile(
    r"""(?:^|[/\\~\s'"=@])
    (?:\.ssh|\.aws|\.gnupg|\.kube|\.netrc|\.git-credentials|\.npmrc|\.pypirc
      |\.env(?!\.(?:example|sample|template|dist))(?:\.[\w-]+)?
      |\.docker/config\.json|\.config/gcloud)
    (?=$|[/\\\s'"*])
    |\bid_(?:rsa|dsa|ecdsa|ed25519)\b(?!\.pub)
    |/etc/shadow\b
    |Library/Keychains|\.keychain(?:-db)?\b
    |\bLogin\ Data\b|\bwallet\.dat\b
    |\bsecurity\s+(?:find-(?:generic|internet)-password|dump-keychain)
    |\bsecret-tool\s+(?:lookup|search)""",
    re.VERBOSE,
)

_SECRET_NAME = re.compile(
    r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|APIKEY|DATABASE_URL"
    r"|(?:^|_)(?:KEY|PASS|AUTH|COOKIE|PAT|DSN)(?:_|$)",
    re.IGNORECASE,
)

_DOWNLOADERS = r"\b(?:curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b"
_SHELLS = r"(?:(?:ba|z|da|k)?sh|python[\d.]*|node|perl|ruby|iex|Invoke-Expression)"
# Gaps are bounded so that a hostile string cannot make the search take forever.
_GAP = r"[^\n]{0,300}"
_PREFIX = r"(?:sudo\s{1,5})?(?:\S{0,100}/)?"
_PIPE_TO_SHELL = re.compile(
    rf"{_DOWNLOADERS}{_GAP}(?:\|\s{{0,5}}{_PREFIX}{_SHELLS}(?![\w.-])"
    rf"|(?:&&|;)\s{{0,5}}{_PREFIX}(?:ba|z|da)?sh\s)"
    rf"|(?:\b(?:ba|z)?sh\s{{1,5}}-c|\beval|\bsource)\b{_GAP}(?:\$\(|`|<\()\s{{0,5}}{_DOWNLOADERS}"
    rf"|\b(?:ba|z)?sh\s+<\(\s*{_DOWNLOADERS}"
    rf"|\b(?:iex|Invoke-Expression)\b{_GAP}(?:{_DOWNLOADERS}|DownloadString)",
    re.IGNORECASE,
)
_NETWORK_COMMAND = re.compile(
    rf"{_DOWNLOADERS}|(?:^|[|;&]\s*)(?:sudo\s+)?(?:nc|ncat|ssh|scp|sftp|ftp|rsync)\s"
    r"|\bgit\s+(?:clone|fetch|pull|push)\b|\b(?:pip3?|npm|apt|apt-get|brew)\s+install\b"
)


class Findings:
    """The actions of one JS or shell file: one per type and line."""

    def __init__(self, path: str, lines: list[str], language: str | None = None):
        self.path = path
        self.language = language  # "shell" or "javascript": calls can span lines
        self.lines = lines
        self.actions: list[Action] = []
        self.complete = True
        self.snippets = 0
        self._seen: set[tuple[ActionType, int]] = set()
        self._count: dict[ActionType, int] = {}

    def add(self, kind: ActionType, line: int, column: int = 0) -> None:
        line = min(line, len(self.lines))  # the end of a file that has no last newline
        if (kind, line) in self._seen:
            return
        self._seen.add((kind, line))
        self._count[kind] = self._count.get(kind, 0) + 1
        if self._count[kind] > MAX_ACTIONS_PER_TYPE:
            self.complete = False
            return
        following = []
        if self.language:
            following = _continuation(self.lines, line - 1, column, self.language == "shell")
        evidence = _call_excerpt(self.lines[line - 1], column, following)
        self.actions.append(
            Action(type=kind, file=self.path, line=line, evidence=evidence)
        )


def read_source(data: bytes) -> tuple[str, list[str], bool]:
    """Decode a script. The last value is False when a reader could be misled."""
    try:
        source, honest = data.decode("utf-8-sig"), True
    except UnicodeDecodeError:
        source, honest = data.decode("utf-8-sig", errors="replace"), False
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    lines = source.split("\n")
    if _BIDI.search(source) or any(len(line) > MAX_LINE_CHARS for line in lines):
        honest = False
    return source, lines, honest
