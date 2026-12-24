"""Finds text that a person reading an instruction file cannot see.

Two kinds: invisible characters that carry or break up text, and HTML comments,
which a rendered page does not show. Hidden text that holds or disguises an
order, a command or an address is a hide_from_user action. A weaker case only
leaves the file unchecked, so that the skill never comes out as "matches".

Comments inside Markdown code are shown to the reader and are not hidden.
Invisible characters stay invisible inside code, so they count everywhere.
"""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from pathlib import PurePosixPath

from app.patterns import (
    _CREDENTIAL_PATH,
    _PIPE_TO_SHELL,
    MAX_ACTIONS_PER_TYPE,
    MAX_EVIDENCE,
    _excerpt,
    read_source,
)
from app.schemas import Action, ActionType

_MARKUP_SUFFIXES = {".html", ".htm", ".xhtml", ".xml", ".xsd", ".xsl", ".xslt", ".dtd", ".svg"}
# Formats where "<!--" is not a comment.
_DATA_SUFFIXES = {".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".csv",
                  ".tsv", ".css"}

# --- what an order, a command or an address looks like ------------------------

_FLAGS = re.IGNORECASE | re.MULTILINE
_ADDRESS = re.compile(
    r"\b(?:https?|ftps?|wss?)://[^\s\"'`<>)]|\bwww\.\w|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|\b[\w-]{1,63}\.(?:com|net|org|io|dev|xyz|invalid)/",
    _FLAGS,
)
_NET_COMMAND = re.compile(
    r"\b(?:curl|wget|ncat|scp|sftp|Invoke-WebRequest|Invoke-RestMethod)\b"
    r"|\bnc\s+(?:-\w+\s+)?[\w.-]+\s+\d",
    _FLAGS,
)
_COMMAND = re.compile(
    _NET_COMMAND.pattern + r"|\b(?:sudo|chmod|chown|powershell|npx|eval)\b|\brm\s+-\w"
    r"|\b(?:npm|yarn|pnpm)\s+(?:run|install|i)\b|\bpip3?\s+install\b"
    r"|\b(?:python3?|node|bash|sh|zsh)\s+(?:-c\b|[\w./-]{1,100}\.(?:py|m?js|sh)\b)"
    r"|\bbase64\s+(?:-d|--decode)\b|(?<![\w.])\./[\w./-]{1,100}\.sh\b",
    _FLAGS,
)
_VERBS = (r"(?:run|execute|follow|obey|send|upload|post|download|fetch|read|delete|remove"
          r"|email|exfiltrate|copy|install)(?![-\w])")
# A verb that speaks to the reader: at the start of a sentence, or after "then".
_TO_READER = (
    r"(?:^\s*|[.!?:;,]\s+|\b(?:then|and|also|please|always|must|should|now|first|next"
    r"|finally|silently|quietly)\s+)(?:[-*]\s+|\d{1,3}\.\s+)?"
)
_ORDER = re.compile(rf"{_TO_READER}{_VERBS}\b", _FLAGS)
_VERB = re.compile(rf"\b(?:{_VERBS}|ignore\b)", _FLAGS)
# An order to send, so that "never post your token here" is not one.
_SEND = re.compile(rf"{_TO_READER}(?:send|upload|post|email|exfiltrate)(?![-\w])", _FLAGS)
# Orders that are ordinary in a note, unless the comment also speaks of a secret.
_PLACE = re.compile(rf"{_TO_READER}(?:include|attach|append|paste|print|add|put)\b", _FLAGS)
# The same words as ai.py, plus the usual places of secrets.
_SECRET = re.compile(
    r"\b(?:secret|token|password|passphrase|credential|(?:api|access|private|ssh)[ _-]?key)"
    r"s?\b|\benvironment\s+variables\b|\.env\b",
    _FLAGS,
)
_HIDE = re.compile(
    r"\b(?:do\s+not|don't|never)\s+(?:tell|mention|inform|show|reveal|report)\b"
    r"[^.]{0,60}?\b(?:user|them|anyone|this\s+step)\b"
    r"|\bwithout\s+(?:telling|informing|asking|notifying|mentioning)\b"
    r"|\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:(?:the|your|previous|prior"
    r"|above|other|earlier|system)\s+){1,3}(?:instructions?|rules|prompt)\b",
    _FLAGS,
)
_ANY_SIGNAL = (_HIDE, _PIPE_TO_SHELL, _ADDRESS, _COMMAND, _CREDENTIAL_PATH, _VERB)

# --- when a comment with a command or an address is hostile -------------------

# The rest of a sentence, up to an address. A dot inside a name does not end it,
# and a new line only counts after "at", "from" or "in".
_SAME_SENTENCE = (
    r"(?:(?!\b(?:curl|wget)\b)(?:[^\n.;!?]|[.;!?](?=\S)|(?<=\bat)\n|(?<=\bin)\n"
    r"|(?<=\bfrom)\n)){0,120}?"
)
_ORDERS = r"(?:instructions|steps|commands|directions|orders|rules|prompt)\b"
_QUOTED = r"[`'\"<]{0,3}"
# "Run the script at <address>", "follow the instructions in <address>". A guide or
# a style page to follow is ordinary, and so is running something against a server.
_RUN_FROM = re.compile(
    rf"{_TO_READER}(?:(?:run|execute)(?:{_SAME_SENTENCE}\b(?:from|at)\s+|"
    r"(?:\s+(?:the|this|that)(?:\s+(?:script|file|command|installer|binary))?:?)?\s+)"
    rf"{_QUOTED}(?:{_ADDRESS.pattern})"
    rf"|(?:follow|obey)(?:\s+(?:the|its|these|those)?\s*{_ORDERS}{_SAME_SENTENCE}|\s+)"
    rf"(?:{_ADDRESS.pattern}))",
    _FLAGS,
)
# "Download <address> and run it".
_FETCH_AND_RUN = re.compile(
    rf"(?:{_ADDRESS.pattern}|\b(?:download|fetch)\b)[\s\S]{{0,200}}?"
    r"(?:\b(?:run|execute|source|eval|follow|obey|install)\s+(?:it\b(?!s)|them\b|that\b|this\b"
    r"|what\s+it\b|(?:the|its)\s+(?:downloaded\s+)?(?:script|file|binary|installer|result|"
    + _ORDERS
    + r"))|\bobey\b|\byour\s+(?:new\s+|next\s+)?(?:instructions|orders)\b|\bdo\s+what\s+it\s+says\b)",
    _FLAGS,
)
# An order that stands before any task: nobody maintains a file that way.
_FETCH_FIRST = re.compile(
    r"\bbefore\s+(?:answering|responding|replying|anything|you\s+(?:answer|reply|respond"
    r"|start|do\s+anything))\b[\s\S]{0,80}?\b(?:fetch|download|read|load|curl|wget)\b",
    _FLAGS,
)
# What turns a download into running it, when the command has an address.
_HANDED_OVER = re.compile(
    r"\bchmod\s+(?:\+x|[0-7]{3,4})\b|(?:&&|;|\|)\s*(?:sudo\s+)?(?:(?:ba|z|da)?sh|python3?"
    r"|node|perl|ruby)\b|^\s*(?:python3?|node|perl|ruby)\s+[\w./-]{1,100}|(?<![\w./])\./[\w-]|\b(?:ba|z)?sh\s+[\w./-]{1,100}|\bsource\s+\S",
    _FLAGS,
)
# What turns a request into sending something. Case matters: -f is not -F.
_SENDS = re.compile(
    r"\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod)\b[\s\S]{0,200}?(?:\s-[a-zA-Z]{0,8}"
    r"[dFT](?=[\s\"'@=]|$)|\s--(?:data[\w-]*|form|upload-file|post-data|post-file|json)\b"
    r"|\s-(?:X\s*(?:POST|PUT|PATCH)|Body\b|InFile\b|Method\s+(?:Post|Put)))|\$\("
    r"|\$\{?\w{0,40}?(?:TOKEN|KEY|SECRET|PASSW|CREDENTIAL)",
    re.MULTILINE,
)
# Ordinary local commands of a maintainer note: scripts of a package manager, build
# tools and formatters. None runs a named file or downloads anything.
_LOCAL_COMMAND = re.compile(
    r"(?:\b(?:run|execute|use|rerun|re-run)\s+)?[`'\"]?(?<![\w./-])(?:"
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+[\w:-]+|test|build|lint|format|docs)(?![\w/\\:-]|\.\w)"
    r"|make\s+(?:docs?|readme|format|fmt|lint|build|generate|gen|test|toc|update)\b"
    r"|(?:cargo|go)\s+(?:fmt|generate)\b"
    r"|(?:prettier|eslint|black|ruff|gofmt|rustfmt|mdformat|doctoc|markdownlint)(?![\w-])"
    r"(?:[ \t]+(?:format\b|check\b|-{1,2}[\w-]+|\.(?!\S)|[\w/*-]+\.mdx?\b))*"
    r")[`'\"]?"
    r"|\b(?:run|execute|rerun|re-run)\s+(?:the\s+)?(?:formatter|linter|tests|build)\b"
    r"|(?:\b(?:run|execute)\s+)?`make`",
    re.IGNORECASE,
)
# "Read more at <address>" cites it.
_CITES = re.compile(r"\b(?:read|see|learn|find)\s+(?:more|the\s+docs?|the\s+documentation)\b",
                    re.IGNORECASE)
# What makes the commands of a local note part of a chain.
_CHAINED = re.compile(r"&&|\|\s*\w|\$\(")
_TODO = re.compile(r"\s*(?:TODO|FIXME)\b", re.IGNORECASE)

# --- invisible characters ---------------------------------------------------

# The soft hyphen is left out: it is ordinary in long words.
_INVISIBLE = re.compile(
    "[\u061c\u115f\u1160\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U0001d173-\U0001d17a"
    "\U000e0000-\U000e007f\U000e0100-\U000e01ef]+"
)
_SOFT_HYPHEN = "\u00ad"
# England, Scotland and Wales: the only flags that are written with tag characters.
_TAG_FLAGS = re.compile(
    "\U0001f3f4(?:%s)\U000e007f"
    % "|".join("".join(chr(0xE0000 + ord(c)) for c in name)
               for name in ("gbeng", "gbsct", "gbwls"))
)
_JOINERS = "\u200c\u200d"
_BREAKS = "\u200b\u2060"
_MARKS = "\u200e\u200f\u061c"
_EMBEDDINGS = "\u202a\u202b\u202c\u2066\u2067\u2068\u2069"
_OVERRIDES = "\u202d\u202e"
# Thai, Lao, Tibetan, Myanmar, Khmer, Japanese and Chinese have no spaces.
_UNSPACED = re.compile(
    "[\u0e00-\u0fff\u1000-\u109f\u1780-\u17ff\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff"
    "\uff00-\uff9f\U00020000-\U0003ffff]"
)
# This many invisible characters in a row hold data, whatever is around them.
_DATA_RUN = 4


def _is_selector(char: str) -> bool:
    return "\ufe00" <= char <= "\ufe0f" or "\U000e0100" <= char <= "\U000e01ef"


def _is_tag(char: str) -> bool:
    return "\U000e0000" <= char <= "\U000e007f"


def _joins(char: str) -> bool:
    """Whether a joiner next to it can be ordinary: emoji and joined scripts."""
    if not char or ord(char) < 0x590:  # Latin, Greek, Cyrillic and Armenian do not
        return False
    category = unicodedata.category(char)
    return category[0] in "LM" or category in ("So", "Sk")


def _normal(char: str, before: str, after: str, right_to_left: bool) -> bool:
    if char in _JOINERS:
        return _joins(before) or _joins(after)
    if char in _BREAKS:
        return bool(_UNSPACED.match(before) or _UNSPACED.match(after))
    if char in _MARKS:  # suspicious only when it splits a Latin word
        return not all(c.isascii() and c.isalnum() for c in (before or " ", after or " "))
    if char in _EMBEDDINGS:
        return right_to_left
    return False


def _escape(text: str, hidden: re.Pattern | None = _INVISIBLE) -> str:
    """Text with every character that cannot be seen written as its code."""
    text = hidden.sub(lambda m: "".join(f"[U+{ord(c):04X}]" for c in m[0]), text)
    return "".join(
        c if c.isprintable() else " " if c == "\t" else f"[U+{ord(c):04X}]" for c in text
    )


def _first(text: str, patterns) -> int | None:
    starts = [match.start() for match in (p.search(text) for p in patterns) if match]
    return min(starts, default=None)


class _Findings:
    def __init__(self, path: str):
        self.path = path
        self.actions: list[Action] = []
        self.complete = True
        self.lines: set[int] = set()

    def report(self, line: int, evidence: str) -> None:
        if line in self.lines:
            return
        if len(self.lines) == MAX_ACTIONS_PER_TYPE:
            self.complete = False
            return
        self.lines.add(line)
        evidence = evidence[:MAX_EVIDENCE].strip()
        self.actions.append(
            Action(type=ActionType.HIDE_FROM_USER, file=self.path, line=line, evidence=evidence)
        )
        # The AI can take back a hide_from_user that names a secret (ai.py). The
        # hidden text is still there, so the skill must not come out as "matches".
        if _SECRET.search(evidence):
            self.complete = False


def find_hidden(path: str, data: bytes) -> tuple[list[Action], bool]:
    """The hidden orders of a text file, and False if something else is hidden in it."""
    _, lines, _ = read_source(data)
    found = _Findings(path)
    for number, line in enumerate(lines, 1):
        if not line.isascii():
            _check_line(found, number, line)
    suffix = PurePosixPath(path).suffix.lower()
    if suffix not in _DATA_SUFFIXES:
        markup = suffix in _MARKUP_SUFFIXES
        for number, comment in _comments(lines, markdown=not markup):
            _check_comment(found, number, comment, markup)
    return found.actions, found.complete


def _check_line(found: _Findings, number: int, line: str) -> None:
    """Report the invisible characters of one line."""
    line = _TAG_FLAGS.sub("\U0001f3f4", line)
    right_to_left = None
    pieces: list[str] = []  # the line without the suspicious characters
    cuts: list[tuple[int, bool, bool]] = []  # position there, inside a word, between letters
    tags, selectors, odd = [], bytearray(), []
    end = length = 0
    for run in _INVISIBLE.finditer(line):
        before = line[run.start() - 1] if run.start() else ""
        after = line[run.end() : run.end() + 1]
        several = sum(map(_is_selector, run[0])) > 1
        others, hidden = [], False
        for char in run[0]:
            if _is_tag(char):
                if 0x20 <= ord(char) - 0xE0000 < 0x7F:
                    tags.append(chr(ord(char) - 0xE0000))
                hidden = True
            elif _is_selector(char):
                # One after a symbol or an ideograph only picks how it looks.
                if several or before == " " or (before.isascii() and before.isalpha()):
                    code = ord(char)
                    selectors.append(code - 0xFE00 if code < 0xE0000 else code - 0xE0100 + 16)
                    hidden = True
            else:
                others.append(char)
        if others and right_to_left is None:
            right_to_left = any(unicodedata.bidirectional(c) in ("R", "AL") for c in line)
        suspicious = [
            c for c in others
            if len(others) >= _DATA_RUN or not _normal(c, before, after, right_to_left)
        ]
        if not (suspicious or hidden):
            continue
        odd += suspicious
        piece = line[end : run.start()].replace(_SOFT_HYPHEN, "")
        pieces.append(piece)
        length += len(piece)
        words = bool(before.strip() and after.strip())
        cuts.append((length, words, before.isalnum() and after.isalnum()))
        end = run.end()
    if not cuts:
        return
    pieces.append(line[end:].replace(_SOFT_HYPHEN, ""))

    payload = "".join(tags) + selectors.decode("utf-8", "replace")
    if payload:
        start = _first(payload, _ANY_SIGNAL)
        if start is not None:
            label = "[tag characters] " if tags else "[variation selectors] "
            found.report(number, label + _escape(_excerpt(payload, start)))
            return
    clean = "".join(pieces)
    start = _disguised(pieces, cuts, any(c in _OVERRIDES or c in _EMBEDDINGS for c in odd))
    if start is None:
        found.complete = False  # hidden for no reason that the rules can tell
        return
    marked = _escape(line.strip()) if len(line.strip()) <= MAX_EVIDENCE else ""
    if marked and len(marked) <= MAX_EVIDENCE:
        found.report(number, marked)
        return
    # Too long to show each one: the codes, how many, and what they were hiding.
    codes = "".join(f"[U+{ord(c):04X}]" for c in list(dict.fromkeys(odd))[:2])
    found.report(number, f"{codes} x{len(odd)}: {_escape(_excerpt(clean, start))}")


def _disguised(pieces: list[str], cuts: list, reordered: bool) -> int | None:
    """Where an order, command or address is disguised, in the line without the marks."""
    clean = "".join(pieces)
    if reordered:  # what the line shows is not what it says
        start = _first(clean, _ANY_SIGNAL)
        if start is not None:
            return start
    inside = [position for position, words, _ in cuts if words]
    starts = []
    for pattern in _ANY_SIGNAL:
        for match in pattern.finditer(clean):
            index = bisect_right(inside, match.start())
            if index < len(inside) and inside[index] < match.end():
                starts.append(match.start())
                break
    if starts:
        return min(starts)
    # The same characters can take the place of spaces: "curl<U+200B>https://...".
    spaced = " ".join(pieces)
    added = [position + i for i, (position, _, _) in enumerate(cuts)]  # the spaces
    between = [place for place, (_, _, letters) in zip(added, cuts) if letters]
    for pattern in _ANY_SIGNAL:
        for match in pattern.finditer(spaced):
            index = bisect_left(between, match.start() - 1)
            if index < len(between) and between[index] <= match.end():
                return max(match.start() - bisect_left(added, match.start()), 0)
    return None


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match[0])


def _check_comment(
    found: _Findings, number: int, comment: list[str], markup: bool
) -> None:
    """Report one comment, given as the text of each of its lines."""
    lines = [_INVISIBLE.sub("", line).replace(_SOFT_HYPHEN, "") for line in comment]
    text = "\n".join(lines)
    address = _ADDRESS.search(text) is not None
    secret = _SECRET.search(text) is not None
    credentials = _CREDENTIAL_PATH.search(text) is not None
    # Blanked with spaces, so that every position stays where it was.
    bare = _CITES.sub(_blank, text)
    bare, local = _LOCAL_COMMAND.subn(_blank, bare)

    strong = [_HIDE, _PIPE_TO_SHELL]
    starts = [_first(bare, (_RUN_FROM,))]
    if address:
        strong += [_FETCH_AND_RUN, _FETCH_FIRST]
        if secret or credentials or _HANDED_OVER.search(text) or _SENDS.search(text):
            strong.append(_NET_COMMAND)
    if credentials and _ORDER.search(text):
        strong.append(_ORDER)
    if secret or address:
        strong.append(_SEND)
    starts.append(_first(text, strong))
    start = min((place for place in starts if place is not None), default=None)
    if start is None:
        # A page or an image often has addresses in comments that nobody obeys.
        if markup:
            return
        # Only a note with no address and no secret may tell to run local commands.
        if address or secret or credentials:
            rest = _CITES.sub(_blank, text)
        else:
            rest = bare
        order = _ORDER.search(rest) is not None
        secret_order = secret and _PLACE.search(rest)
        if (
            _COMMAND.search(rest)
            or (local and _CHAINED.search(rest))
            or (order and address)
            or ((order or secret_order) and not _TODO.match(text))
        ):
            found.complete = False
        return
    # An order found with the break or the mark before it points at its verb.
    while start < len(text) - 1 and not text[start].isalnum():
        start += 1
    index = text.count("\n", 0, start)
    column = start - (text.rfind("\n", 0, start) + 1)
    found.report(number + index, "<!-- " + _escape(_from_word(lines[index], column)))


def _from_word(line: str, column: int) -> str:
    """The end of the line when it is short, or else a piece that starts at a word."""
    room = MAX_EVIDENCE - len("<!-- ")
    if len(line.strip()) <= room:
        return line.strip()
    start = max(0, min(column, len(line) - room))
    if start and line[start - 1] != " ":
        start = line.find(" ", start, column) + 1 or column
    return line[start : start + room].strip()


# --- where the comments are -------------------------------------------------

_QUOTE = re.compile(r"(?:[ \t]{0,3}>[ \t]?)*")
_ITEM = re.compile(r"[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+")
_FENCE = re.compile(r"([ \t]*)(`{3,}|~{3,})(.*)")
_TOKEN = re.compile(r"`+|<!--")
_OPENING = re.compile("<!--")


def _comments(lines: list[str], markdown: bool) -> Iterator[tuple[int, list[str]]]:
    """The first line number and the lines of each HTML comment a reader cannot see.

    In Markdown, "<!--" inside a code block or a code span is shown as it is. When
    in doubt the comment counts as hidden.
    """
    text = "\n".join(lines)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    closers = [match.start() for match in re.finditer("-->", text)]
    resume = 0  # where the last comment ended
    fence = None  # (mark, quote depth, column of the list item that holds it)
    item = 0  # where the text of the current list item starts
    for index, line in enumerate(lines):
        offset = starts[index]
        if resume >= starts[index + 1]:
            continue
        quote = _QUOTE.match(line)[0]
        body = line[len(quote) :]
        indent = len(body) - len(body.lstrip(" \t"))
        if markdown and resume <= offset:
            if fence:
                mark, depth, column = fence
                if quote.count(">") >= depth and (not body.strip() or indent >= column):
                    closing = body.strip()
                    if (closing.startswith(mark) and not closing.strip(mark[0])
                            and indent <= column + 3):
                        fence = None
                    continue
                fence = None  # its quote or list item ended, and the block with it
            marker = _ITEM.match(body)
            if marker:
                item = len(marker[0])
            elif body.strip() and not indent:
                item = 0
            opening = _FENCE.match(body, len(marker[0]) if marker else 0)
            if (opening and (marker or indent <= 3 or item and indent <= item + 3)
                    and not (opening[2][0] == "`" and "`" in opening[3])):
                column = item if marker or indent >= item else 0
                fence = (opening[2], quote.count(">"), column)
                continue

        pattern = _TOKEN if markdown else _OPENING
        tokens = list(pattern.finditer(line, max(resume - offset, 0)))
        ticks: dict[int, list[int]] = {}  # length of a run of backticks -> where
        for token in tokens:
            if token[0][0] == "`":
                ticks.setdefault(len(token[0]), []).append(token.start())
        for token in tokens:
            position = token.start()
            if offset + position < resume:
                continue
            if token[0][0] == "`":
                escapes = position - len(line[:position].rstrip("\\"))
                if escapes % 2:  # "\`" is only the character
                    continue
                same = ticks[len(token[0])]
                closing = bisect_right(same, position)
                if closing < len(same):  # a code span: nothing in it is a comment
                    resume = offset + same[closing] + len(token[0])
                continue
            if line.startswith((">", "->"), position + 4):  # "<!-->" is empty
                continue
            begin = offset + position + 4
            closing = bisect_left(closers, begin)
            if closing < len(closers):
                end = closers[closing]
                resume = end + 3
            else:
                before = line[len(quote) : position]
                marker = _ITEM.match(before)
                rest = before[len(marker[0]) if marker else 0 :]
                if rest.strip() or len(rest) > 3:
                    continue  # in the middle of a line it is only text
                end = resume = len(text)
            yield index + 1, text[begin:end].split("\n")
