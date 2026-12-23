"""Downloads the skill repo from GitHub, with limits. Never executes its files.

Everything that comes from the link or the archive is untrusted. The archive is
read in memory and nothing is written to disk, so no file or link is ever
created, followed or run.
"""

import io
import re
import tarfile
import time
import zlib
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import httpx

# Limits apply to the whole repository, even when the link points to a subfolder.
MAX_BYTES = 20 * 1024 * 1024  # compressed download, and total of extracted files
MAX_FILES = 5000  # every non-directory entry in the archive
# Room for tar headers and padding on top of MAX_BYTES while decompressing.
MAX_TAR_OVERHEAD = 16 * 1024 * 1024

TIMEOUT = httpx.Timeout(10.0)  # per network operation
DEADLINE_SECONDS = 60.0  # whole fetch, so a slow trickle cannot hang it
MAX_REDIRECTS = 3
MAX_REF_SEGMENTS = 5  # how far to look for a branch name containing "/"
MAX_LINK_LENGTH = 2000

_REDIRECT_HOST = "codeload.github.com"
_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}")
_REPO = re.compile(r"[A-Za-z0-9._-]{1,100}")
_FORBIDDEN_IN_LINK = re.compile(r"[\x00-\x20\x7f\\]")
_FORBIDDEN_IN_SEGMENT = re.compile(r"[\x00-\x1f\x7f/\\]")


class FetchError(Exception):
    """Base class. The message is safe to show to the user."""


class InvalidLinkError(FetchError):
    """The link is not an accepted GitHub link."""


class LimitExceededError(FetchError):
    """The repository is bigger than the download, size or file limits."""


class NotFoundError(FetchError):
    """The repository, branch or folder does not exist, or is private."""


class DownloadError(FetchError):
    """Network failure, unexpected answer from GitHub or unreadable archive."""


@dataclass(frozen=True)
class SkippedEntry:
    path: str
    reason: str  # "symlink", "hardlink", "special file", "unsafe path" or "duplicate path"


@dataclass(frozen=True)
class SkillFiles:
    owner: str
    repo: str
    ref: str  # "HEAD" when the link names no branch
    subpath: str  # "" for the repository root
    files: dict[str, bytes]  # path relative to subpath -> raw content
    skipped: tuple[SkippedEntry, ...]


@dataclass(frozen=True)
class _Link:
    owner: str
    repo: str
    tree: tuple[str, ...]  # segments after /tree/: the ref, then the folder


def fetch_skill(link: str, *, client: httpx.Client | None = None) -> SkillFiles:
    """Download the files behind a GitHub repository, branch or folder link.

    Raises InvalidLinkError, LimitExceededError, NotFoundError or DownloadError,
    all subclasses of FetchError.
    """
    parsed = _parse_link(link)
    if client is None:
        with httpx.Client() as own_client:
            return _fetch(parsed, own_client)
    return _fetch(parsed, client)


def _parse_link(link: str) -> _Link:
    invalid = InvalidLinkError(
        "Use a link like https://github.com/owner/repo or "
        "https://github.com/owner/repo/tree/branch/folder."
    )
    if not isinstance(link, str):
        raise invalid
    link = link.strip()
    # urlsplit silently drops tabs and newlines, so check the raw text first.
    if len(link) > MAX_LINK_LENGTH or _FORBIDDEN_IN_LINK.search(link):
        raise invalid
    try:
        url = urlsplit(link)
    except ValueError:
        raise invalid from None
    # The whole netloc must match: no credentials, port or lookalike host.
    if url.scheme != "https" or url.netloc.lower() != "github.com":
        raise invalid

    raw = url.path.removeprefix("/").removesuffix("/").split("/")
    try:
        parts = [unquote(part, errors="strict") for part in raw]
    except UnicodeDecodeError:
        raise invalid from None
    if any(p in ("", ".", "..") or _FORBIDDEN_IN_SEGMENT.search(p) for p in parts):
        raise invalid
    if len(parts) < 2 or (len(parts) > 2 and (parts[2] != "tree" or len(parts) < 4)):
        raise invalid

    owner, repo = parts[0], parts[1].removesuffix(".git")
    if not _OWNER.fullmatch(owner) or not _REPO.fullmatch(repo) or repo in (".", ".."):
        raise invalid
    return _Link(owner, repo, tuple(parts[3:]))


def _fetch(link: _Link, client: httpx.Client) -> SkillFiles:
    deadline = time.monotonic() + DEADLINE_SECONDS
    # "/tree/a/b/c" can be branch "a" with folder "b/c", or branch "a/b" with
    # folder "c". Try the shortest ref first and move on only when it is a 404.
    if link.tree:
        count = min(len(link.tree), MAX_REF_SEGMENTS)
        candidates = [
            ("/".join(link.tree[:i]), "/".join(link.tree[i:]))
            for i in range(1, count + 1)
        ]
    else:
        candidates = [("HEAD", "")]

    for ref, subpath in candidates:
        url = (
            f"https://github.com/{link.owner}/{link.repo}"
            f"/archive/{quote(ref)}.tar.gz"
        )
        archive = _download(client, url, deadline)
        if archive is not None:
            files, skipped = _read_archive(archive, subpath)
            return SkillFiles(link.owner, link.repo, ref, subpath, files, skipped)
    raise NotFoundError("Repository or branch not found. Private repositories are not supported.")


def _download(client: httpx.Client, url: str, deadline: float) -> bytes | None:
    """Return the compressed archive, or None on 404. Redirects are followed by hand."""
    for _ in range(MAX_REDIRECTS + 1):
        try:
            with client.stream(
                "GET",
                url,
                # identity + iter_raw: httpx must not decompress anything unbounded.
                headers={"Accept-Encoding": "identity", "User-Agent": "SkillGap"},
                follow_redirects=False,
                timeout=TIMEOUT,
            ) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = _check_redirect(response.headers.get("Location", ""))
                    continue
                if response.status_code == 404:
                    return None
                if response.status_code != 200:
                    raise DownloadError(f"GitHub answered with status {response.status_code}.")
                return _read_body(response, deadline)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise DownloadError("Could not download from GitHub. Try again.") from error
    raise DownloadError("GitHub redirected too many times.")


def _check_redirect(location: str) -> str:
    target = httpx.URL(location)
    if (
        target.scheme != "https"
        or target.host != _REDIRECT_HOST
        or target.port is not None
        or target.userinfo
    ):
        raise DownloadError(
            "GitHub redirected to an unexpected address. "
            "If the repository was renamed or moved, use its current link."
        )
    return str(target)


def _read_body(response: httpx.Response, deadline: float) -> bytes:
    too_big = LimitExceededError(f"The download is larger than {MAX_BYTES // 1024**2} MB.")
    # Content-Length only allows an early refusal; the count below is what holds.
    declared = response.headers.get("Content-Length", "")
    if declared.isdecimal() and int(declared) > MAX_BYTES:
        raise too_big
    body = bytearray()
    for chunk in response.iter_raw():
        body += chunk
        if len(body) > MAX_BYTES:
            raise too_big
        if time.monotonic() > deadline:
            raise DownloadError("The download took too long.")
    return bytes(body)


def _decompress(archive: bytes) -> bytes:
    """Gunzip with a hard ceiling, which also bounds tar headers (not only files)."""
    ceiling = MAX_BYTES + MAX_TAR_OVERHEAD
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = decompressor.decompress(archive, ceiling + 1)
    except zlib.error as error:
        raise DownloadError("The downloaded archive is corrupted.") from error
    if len(data) > ceiling:
        raise LimitExceededError(
            f"The repository is larger than {MAX_BYTES // 1024**2} MB when extracted."
        )
    if not decompressor.eof:
        raise DownloadError("The downloaded archive is incomplete.")
    return data


def _read_archive(
    archive: bytes, subpath: str
) -> tuple[dict[str, bytes], tuple[SkippedEntry, ...]]:
    data = _decompress(archive)
    files: dict[str, bytes] = {}
    skipped: list[SkippedEntry] = []
    prefix = f"{subpath}/" if subpath else ""
    folder_found = not subpath
    entries = 0
    total = 0

    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for member in tar:
                # GitHub wraps everything in one "repo-ref/" folder: drop it.
                name = member.name.partition("/")[2]
                if member.isdir():
                    folder_found = folder_found or f"{name}/".startswith(prefix)
                    continue

                entries += 1
                if entries > MAX_FILES:
                    raise LimitExceededError(f"The repository has more than {MAX_FILES} files.")
                if member.isreg():
                    # size can exceed the bytes in the archive (sparse entries).
                    total += member.size
                    if total > MAX_BYTES:
                        raise LimitExceededError(
                            f"The repository is larger than {MAX_BYTES // 1024**2} MB "
                            "when extracted."
                        )

                if not name or not _is_safe(member.name):
                    # Reported even outside the folder: its real place is unknown.
                    shown = member.name.encode("utf-8", "backslashreplace").decode()
                    skipped.append(SkippedEntry(shown, "unsafe path"))
                    continue
                if not name.startswith(prefix):
                    continue
                folder_found = True
                path = name[len(prefix) :]

                if member.issym():
                    skipped.append(SkippedEntry(path, "symlink"))
                elif member.islnk():
                    skipped.append(SkippedEntry(path, "hardlink"))
                elif not member.isreg() or member.issparse():
                    skipped.append(SkippedEntry(path, "special file"))
                elif path in files:
                    skipped.append(SkippedEntry(path, "duplicate path"))
                else:
                    files[path] = tar.extractfile(member).read()
    # RecursionError: tarfile recurses on long chains of extended headers.
    except (tarfile.TarError, ValueError, RecursionError) as error:
        raise DownloadError("The downloaded archive is corrupted.") from error

    if not folder_found:
        raise NotFoundError("Folder not found in the repository.")
    return files, tuple(skipped)


def _is_safe(name: str) -> bool:
    """Reject traversal, absolute paths, backslashes, control and non-UTF-8 bytes."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    if re.search(r"[\x00-\x1f\x7f\\]", name):
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))
