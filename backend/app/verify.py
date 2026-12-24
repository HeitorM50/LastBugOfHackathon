"""Checks that AI quotes exist in the source files.

The AI can invent a quote, so code looks each one up in the file and finds its
line. Only two things may differ. Any run of spaces and line breaks counts as one
space, and the Markdown marks ` and * may be missing, because models often leave them
out. Everything else must be exactly what the file says. A quote that is not
there never becomes an action. Neither does a quote from a file too big for the
extractors to read.

A long quote of an action may also differ where the model slips when it copies
several lines: the break between two lines is gone, or one of its lines lost a
letter at the start. Every other character must still be in the file.
"""

import re
from bisect import bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.extract import MAX_FILE_BYTES
from app.patterns import _excerpt, read_source
from app.schemas import Action, ActionType


_MARKS = re.compile(r"[`*]")
_SPACED_MARKS = re.compile(r"[ `*]")
# A shorter quote with its spaces removed could match the inside of other words.
_MIN_UNSPACED_CHARS = 20


@dataclass(frozen=True)
class QuoteCheck:
    actions: list[Action]  # one per real quote, fits_promise unset
    discarded: int


class _Source:
    """One file as a single line of text that still knows where each line was."""

    def __init__(self, data: bytes):
        # The same line breaks as the extractors, so lines agree. Always UTF-8, as in
        # the text the AI receives.
        _, self.lines, _ = read_source(data)
        parts: list[str] = []
        self.starts: list[int] = []  # where each non-blank line starts in the text
        self.numbers: list[int] = []  # and its 1-based line number
        length = 0
        for number, line in enumerate(self.lines, 1):
            part = " ".join(line.split())
            if part:
                parts.append(part)
                self.starts.append(length)
                self.numbers.append(number)
                length += len(part) + 1
        self.text = " ".join(parts)
        self._plain: str | None = None  # the text without marks, made when needed
        self._unspaced: str | None = None  # also without spaces

    def find(self, quote: str) -> tuple[int, int] | None:
        """The line where the quote first starts and its position there, or None.

        The position counts single spaces; `column` turns it into the real one.
        """
        wanted = " ".join(quote.split())
        # Punctuation alone is in almost any file, so it proves nothing.
        if not any(char.isalnum() for char in wanted):
            return None
        position = self.text.find(wanted)
        if position < 0:
            position = self._find_without_marks(wanted)
        if position < 0:
            return None
        return self._place(position)

    def find_copied(self, quote: str) -> tuple[int, int] | None:
        """Like `find`, forgiving the slips of a copy of several lines."""
        found = self.find(quote)
        if found:
            return found
        wanted = _SPACED_MARKS.sub("", " ".join(quote.split()))
        if len(wanted) >= _MIN_UNSPACED_CHARS:
            if self._unspaced is None:
                self._unspaced = _SPACED_MARKS.sub("", self.text)
            position = self._unspaced.find(wanted)
            if position >= 0:
                return self._place(self._restore(position, _SPACED_MARKS))
        # Each line of the quote on its own, and all of them must be there.
        lines = [line for line in quote.splitlines() if any(c.isalnum() for c in line)]
        lines = [line for line in lines if not line.lstrip().startswith("```")]
        if len(lines) < 2:
            return None
        places = [self.find(line) for line in lines]
        return places[0] if all(places) else None

    def _place(self, position: int) -> tuple[int, int]:
        index = bisect_right(self.starts, position) - 1
        return self.numbers[index], position - self.starts[index]

    def _restore(self, position: int, removed: re.Pattern) -> int:
        """Turn a position in the text without `removed` into one in the text."""
        for character in removed.finditer(self.text):
            if character.start() > position:
                break
            position += 1  # one character that the shorter text does not have
        return position

    def _find_without_marks(self, wanted: str) -> int:
        """The position in the text of a quote that differs only in ` and *, or -1."""
        if self._plain is None:
            self._plain = _MARKS.sub("", self.text)
        position = self._plain.find(_MARKS.sub("", wanted).strip())
        return -1 if position < 0 else self._restore(position, _MARKS)

    def column(self, number: int, offset: int) -> int:
        """Turn a position counted with single spaces into one in the real line."""
        line = self.lines[number - 1]
        single = " ".join(line.split())
        before = single.count(" ", 0, offset)  # whole words ahead of the position
        rest = line.split(None, before)[before]
        inside = offset - (single.rfind(" ", 0, offset) + 1)
        return len(line) - len(rest) + inside


def _readable(files: Mapping[str, bytes], file: str) -> bool:
    return file in files and len(files[file]) <= MAX_FILE_BYTES


def find_quote(files: Mapping[str, bytes], file: str, quote: str) -> int | None:
    """The 1-based line where the quote starts, or None if the file does not have it."""
    if not _readable(files, file):
        return None
    found = _Source(files[file]).find(quote)
    return found[0] if found else None


def check_quotes(
    quotes: Iterable[tuple[ActionType, str, str]],
    files: Mapping[str, bytes],
    sources: dict[str, _Source] | None = None,
) -> QuoteCheck:
    """Turn (type, file, quote) triples into actions, counting the invented ones.

    Pass the same `sources` to several calls to prepare each file only once.
    """
    sources = {} if sources is None else sources
    actions: dict[tuple[ActionType, str, int], Action] = {}
    discarded = 0
    for kind, file, quote in quotes:
        found = None
        if _readable(files, file):
            if file not in sources:
                sources[file] = _Source(files[file])
            found = sources[file].find_copied(quote)
        if found is None:
            discarded += 1
            continue
        line, offset = found
        if (kind, file, line) not in actions:
            source = sources[file]
            evidence = _excerpt(source.lines[line - 1], source.column(line, offset))
            actions[kind, file, line] = Action(
                type=kind, file=file, line=line, evidence=evidence
            )
    return QuoteCheck(list(actions.values()), discarded)
