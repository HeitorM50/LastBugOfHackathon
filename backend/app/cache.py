"""Finished reports, in memory, by repository, folder and commit.

A commit never changes, so a report of it does not go out of date: the server
asks GitHub for the commit of the link before it looks here. A new version of the
code or of the rules is a new process, which starts empty.
"""

from collections import OrderedDict
from collections.abc import Hashable

MAX_ENTRIES = 200
MAX_BYTES = 16 * 1024 * 1024  # of the 512 MB of the server
MAX_ENTRY_BYTES = 1024 * 1024  # one report cannot push out all the others


class ReportCache:
    """The least recently used report goes first. Not for use from several threads."""

    def __init__(
        self,
        max_entries: int = MAX_ENTRIES,
        max_bytes: int = MAX_BYTES,
        max_entry_bytes: int = MAX_ENTRY_BYTES,
    ):
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.max_entry_bytes = max_entry_bytes
        self.size = 0
        self._reports: OrderedDict[Hashable, bytes] = OrderedDict()

    def __len__(self) -> int:
        return len(self._reports)

    def get(self, key: Hashable) -> bytes | None:
        report = self._reports.get(key)
        if report is not None:
            self._reports.move_to_end(key)
        return report

    def put(self, key: Hashable, report: bytes) -> None:
        if len(report) > min(self.max_entry_bytes, self.max_bytes):
            return
        self.size += len(report) - len(self._reports.pop(key, b""))
        self._reports[key] = report
        while len(self._reports) > self.max_entries or self.size > self.max_bytes:
            self.size -= len(self._reports.popitem(last=False)[1])
