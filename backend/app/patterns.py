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

    def __init__(self, path: str, lines: list[str]):
        self.path = path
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
        evidence = _excerpt(self.lines[line - 1], column)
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
