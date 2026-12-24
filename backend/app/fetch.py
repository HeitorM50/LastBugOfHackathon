"""Downloads the skill repo from GitHub, with limits. Never executes its files.

Everything that comes from the link or from GitHub is untrusted. Files are
handled in memory and nothing is written to disk, so no file or link is ever
created, followed or run.

The archive alone is not the repository: .gitattributes can leave files out of
it (export-ignore) or rewrite them (export-subst). So the ref is resolved to one
commit, the commit's file tree is the source of truth, and every file is checked
against its git blob hash. What the archive lacks or changed is downloaded
again; what still cannot be obtained is reported in `skipped`.

When the link is to a folder and the repository is over the limits, no archive is
used: the files of that folder are downloaded one by one from the same commit,
and the limits apply to the folder.

GitHub shares commits between a repository and its forks, so an address with a
commit does not prove whose commit it is. check_commit looks for it.
"""

import hashlib
import io
import json
import os
import re
import tarfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import httpx

from app.schemas import CommitOrigin

# Limits apply to the whole repository. A link to a folder of a repository over them
# is still read, with the same limits applied to the folder.
MAX_BYTES = 20 * 1024 * 1024  # compressed download, and total of extracted files
MAX_FILES = 5000  # every non-directory entry in the commit
# MAX_BYTES also covers the archive plus the files downloaded one by one.
MAX_SEPARATE_DOWNLOADS = 500
PARALLEL_DOWNLOADS = 8
MAX_API_BYTES = 8 * 1024 * 1024  # one GitHub API answer
# Room for tar headers and padding on top of MAX_BYTES while decompressing.
MAX_TAR_OVERHEAD = 16 * 1024 * 1024

TIMEOUT = httpx.Timeout(10.0)  # per network operation
DEADLINE_SECONDS = 60.0  # whole fetch, so a slow trickle cannot hang it
CHECK_TIMEOUT = httpx.Timeout(4.0)  # the same two, for check_commit: a report waits
CHECK_SECONDS = 8.0
MAX_REDIRECTS = 3
MAX_REF_SEGMENTS = 5  # how far to look for a branch name containing "/"
MAX_LINK_LENGTH = 2000

_API_HOST = "api.github.com"  # the only host that ever receives the token
_RAW_HOST = "raw.githubusercontent.com"
_REDIRECT_HOST = "codeload.github.com"
_SHA = re.compile(r"[0-9a-f]{40}")
# Can lead to a commit outside of the repository's branches and tags: refs/pull/1/head,
# and what git reads as an expression, which a branch or tag name cannot hold.
_NOT_A_NAME = re.compile(r"(refs|pull)/|.*([\x00-\x20~^:?*\[\\]|\.\.|@\{)", re.DOTALL | re.I)
_TOKEN = re.compile(r"[\x21-\x7e]+")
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


class RateLimitError(DownloadError):
    """The GitHub API refused because too many calls were made."""


@dataclass(frozen=True)
class SkippedEntry:
    path: str
    # "symlink", "submodule", "unsafe path", "duplicate path", "download failed",
    # "content mismatch", "too many files to download", "not in the commit",
    # "hardlink" or "special file"
    reason: str


@dataclass(frozen=True)
class SkillFiles:
    owner: str
    repo: str
    ref: str  # "HEAD" when the link names no branch
    subpath: str  # "" for the repository root
    files: dict[str, bytes]  # path relative to subpath -> raw content
    skipped: tuple[SkippedEntry, ...]
    commit: str = ""  # SHA of the commit that was read


@dataclass(frozen=True)
class _Entry:
    path: str
    mode: str
    sha: str
    size: int


@dataclass(frozen=True)
class _Link:
    owner: str
    repo: str
    tree: tuple[str, ...]  # segments after /tree/: the ref, then the folder


@dataclass(frozen=True)
class Target:
    """What a link points to now: one folder at one commit."""

    owner: str
    repo: str
    ref: str
    subpath: str
    commit: str


def resolve_link(link: str, *, client: httpx.Client | None = None) -> Target:
    """Ask GitHub for the commit of a link, without downloading anything.

    Raises the errors of fetch_skill.
    """
    parsed = _parse_link(link)
    deadline = time.monotonic() + DEADLINE_SECONDS
    if client is None:
        with httpx.Client() as own_client:
            found = _resolve(parsed, own_client, deadline)
    else:
        found = _resolve(parsed, client, deadline)
    return Target(parsed.owner, parsed.repo, *found)


def names_commit(target: Target) -> bool:
    """Whether the link names a commit, and not a branch or tag of the repository.

    The answer of GitHub gives a hash away in any disguise: a short one, or
    "anything-0-g<hash>", which git also takes. A branch with such a name only
    costs a check that it passes.
    """
    hashes = re.findall(r"[0-9a-f]{4,}", target.ref.lower())
    return _NOT_A_NAME.match(target.ref) is not None or any(
        target.commit.startswith(part) for part in hashes
    )


def check_commit(target: Target, *, client: httpx.Client | None = None) -> CommitOrigin:
    """Look for the commit in the repository. One API call, and never an error.

    A commit outside of the default branch takes one more request, for the list of
    branches and tags. It uses the git protocol, which is not in the API's limit.
    """
    if client is None:
        with httpx.Client() as own_client:
            return check_commit(target, client=own_client)
    deadline = time.monotonic() + CHECK_SECONDS
    try:
        if _in_default_branch(client, target, deadline) or _is_tip(client, target, deadline):
            return CommitOrigin.REPOSITORY
    except FetchError:
        return CommitOrigin.UNKNOWN
    return CommitOrigin.NOT_FOUND


def _in_default_branch(client: httpx.Client, target: Target, deadline: float) -> bool:
    # The list of changed files, which can be long, is only on the first page.
    body = _call_api(
        client,
        f"/repos/{target.owner}/{target.repo}/compare/HEAD...{target.commit}?per_page=1&page=2",
        "application/vnd.github+json",
        deadline,
        missing=(404,),  # the two have no commit in common
        timeout=CHECK_TIMEOUT,
    )
    if body is None:
        return False
    try:
        status = json.loads(body)["status"]
    except (ValueError, KeyError, TypeError, RecursionError):
        status = None
    if status in ("behind", "identical"):
        return True
    if status in ("ahead", "diverged"):
        return False
    raise DownloadError("GitHub sent an unexpected answer.")


def _packet(line: bytes) -> bytes:
    return b"%04x" % (len(line) + 4) + line


# https://git-scm.com/docs/protocol-v2: what "git ls-remote" sends.
_LIST_REFS = (
    _packet(b"command=ls-refs\n")
    + b"0001"
    + _packet(b"peel\n")  # the commit of an annotated tag, too
    + _packet(b"ref-prefix refs/heads/\n")
    + _packet(b"ref-prefix refs/tags/\n")
    + b"0000"
)


def _is_tip(client: httpx.Client, target: Target, deadline: float) -> bool:
    """Whether it is the latest commit of a branch, or the commit of a tag."""
    _check_deadline(deadline)
    kind = "application/x-git-upload-pack"
    headers = _headers(f"{kind}-result")
    headers |= {"Content-Type": f"{kind}-request", "Git-Protocol": "version=2"}
    try:
        with client.stream(
            "POST",
            f"https://github.com/{target.owner}/{target.repo}.git/git-upload-pack",
            content=_LIST_REFS,
            headers=headers,
            follow_redirects=False,
            timeout=CHECK_TIMEOUT,
        ) as response:
            if response.status_code != 200:
                raise DownloadError(f"GitHub answered with status {response.status_code}.")
            too_big = LimitExceededError("The repository has too many branches and tags.")
            body = _read_body(response, deadline, MAX_API_BYTES, too_big)
    except httpx.HTTPError:
        raise DownloadError("Could not reach GitHub. Try again.") from None

    commit = target.commit.encode()
    at = 0
    while (size := body[at : at + 4]) != b"0000":  # the end of a complete list
        if not re.fullmatch(rb"[0-9a-f]{4}", size) or int(size, 16) <= 4:
            raise DownloadError("GitHub sent an unexpected answer.")
        # "<hash> <name>", and " peeled:<hash>" for an annotated tag.
        ref, name, *more = body[at + 4 : at + int(size, 16)].split() + [b"", b""]
        # A server may list more than what was asked for, like refs/pull/.
        if name.startswith((b"refs/heads/", b"refs/tags/")):
            if commit == ref or b"peeled:" + commit in more:
                return True
        at += int(size, 16)
    return False


def fetch_skill(
    link: str, *, client: httpx.Client | None = None, target: Target | None = None
) -> SkillFiles:
    """Download the files behind a GitHub repository, branch or folder link.

    Raises InvalidLinkError, LimitExceededError, NotFoundError or DownloadError,
    all subclasses of FetchError.

    With `target`, from resolve_link, the commit is not asked for again.
    """
    parsed = _parse_link(link)
    if client is None:
        with httpx.Client() as own_client:
            return _fetch(parsed, own_client, target)
    return _fetch(parsed, client, target)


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


def _fetch(link: _Link, client: httpx.Client, target: Target | None) -> SkillFiles:
    deadline = time.monotonic() + DEADLINE_SECONDS
    if target is None:
        ref, subpath, commit = _resolve(link, client, deadline)
    else:
        ref, subpath, commit = target.ref, target.subpath, target.commit
    tree = _read_tree(client, link, commit, deadline)
    # Oversized repositories are found before anything big is downloaded.
    excess = _excess([entry for entry in tree if entry.mode != "040000"])
    if excess and not subpath:
        raise LimitExceededError(f"The repository {excess}.")
    wanted = _select_folder(tree, subpath)
    if not excess:
        try:
            return _from_archive(link, client, ref, subpath, commit, wanted, deadline)
        except LimitExceededError:  # the archive holds more than the tree shows
            if not subpath:
                raise
    return _from_folder(link, client, ref, subpath, commit, wanted, deadline)


def _excess(files: list[_Entry]) -> str | None:
    """Why these files are over the limits, to end a sentence, or None."""
    if len(files) > MAX_FILES:
        return f"has more than {MAX_FILES} files"
    if sum(entry.size for entry in files) > MAX_BYTES:
        return f"is larger than {MAX_BYTES // 1024**2} MB"
    return None


def _from_folder(
    link: _Link,
    client: httpx.Client,
    ref: str,
    subpath: str,
    commit: str,
    wanted: list[_Entry],
    deadline: float,
) -> SkillFiles:
    """Only the files of the folder, each from the resolved commit. No API calls."""
    excess = _excess(wanted)
    # Every file is a separate download here, so that limit holds too.
    most = min(MAX_FILES, MAX_SEPARATE_DOWNLOADS)
    if len(wanted) > most:
        excess = f"has more than {most} files"
    if excess:
        raise LimitExceededError(f"The folder {excess}.")
    files, skipped = _verify(client, link, commit, subpath, wanted, {}, 0, deadline)
    return SkillFiles(link.owner, link.repo, ref, subpath, files, tuple(skipped), commit)


def _from_archive(
    link: _Link,
    client: httpx.Client,
    ref: str,
    subpath: str,
    commit: str,
    wanted: list[_Entry],
    deadline: float,
) -> SkillFiles:
    url = f"https://github.com/{link.owner}/{link.repo}/archive/{commit}.tar.gz"
    archive = _download(client, url, deadline)
    if archive is None:
        raise NotFoundError("Repository not found. Private repositories are not supported.")

    contents, oddities = _read_archive(archive, subpath)
    files, skipped = _verify(
        client, link, commit, subpath, wanted, contents, len(archive), deadline
    )

    # Keep what the archive alone can tell, without repeating the tree's report.
    known = {entry.path for entry in wanted} | {entry.path for entry in skipped}
    skipped += [
        SkippedEntry(path, "not in the commit") for path in contents if path not in known
    ]
    skipped += [entry for entry in oddities if entry.path not in known]
    return SkillFiles(link.owner, link.repo, ref, subpath, files, tuple(skipped), commit)


def _resolve(link: _Link, client: httpx.Client, deadline: float) -> tuple[str, str, str]:
    """Return (ref, folder, commit SHA)."""
    # "/tree/a/b/c" can be branch "a" with folder "b/c", or branch "a/b" with
    # folder "c". Try the shortest ref first and move on only if it is unknown.
    if link.tree:
        count = min(len(link.tree), MAX_REF_SEGMENTS)
        candidates = [
            ("/".join(link.tree[:i]), "/".join(link.tree[i:]))
            for i in range(1, count + 1)
        ]
    else:
        candidates = [("HEAD", "")]

    for ref, subpath in candidates:
        body = _call_api(
            client,
            f"/repos/{link.owner}/{link.repo}/commits/{quote(ref)}",
            "application/vnd.github.sha",
            deadline,
        )
        if body is not None:
            commit = body.decode("ascii", "replace").strip()
            if not _SHA.fullmatch(commit):
                raise DownloadError("GitHub sent an unexpected answer.")
            return ref, subpath, commit
    raise NotFoundError("Repository or branch not found. Private repositories are not supported.")


def _call_api(
    client: httpx.Client,
    path: str,
    accept: str,
    deadline: float,
    # 422: unknown ref. 409: empty repository.
    missing: tuple[int, ...] = (404, 409, 422),
    timeout: httpx.Timeout = TIMEOUT,
) -> bytes | None:
    """GET from the GitHub API, or None if not found. Redirects are never followed."""
    headers = _headers(accept)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        # Checked here because the HTTP library quotes a bad header in its error.
        if not _TOKEN.fullmatch(token):
            raise DownloadError("The server's GitHub token is malformed.")
        headers["Authorization"] = f"Bearer {token}"

    _check_deadline(deadline)
    try:
        with client.stream(
            "GET",
            f"https://{_API_HOST}{path}",
            headers=headers,
            follow_redirects=False,
            timeout=timeout,
        ) as response:
            status = response.status_code
            if status == 200:
                return _read_body(
                    response,
                    deadline,
                    MAX_API_BYTES,
                    LimitExceededError("The repository's file list is too large."),
                )
            if status in missing:
                return None
            if status == 429 or (
                status == 403
                and (
                    response.headers.get("X-RateLimit-Remaining") == "0"
                    or "Retry-After" in response.headers
                )
            ):
                raise RateLimitError("GitHub's request limit was reached. Try again later.")
            if status in (301, 302, 307, 308):
                raise DownloadError("The repository was renamed or moved. Use its current link.")
            raise DownloadError(f"The GitHub API answered with status {status}.")
    except httpx.HTTPError:
        # Not chained: the original error holds the request and its headers.
        raise DownloadError("Could not reach the GitHub API. Try again.") from None


def _read_tree(
    client: httpx.Client, link: _Link, commit: str, deadline: float
) -> list[_Entry]:
    """Every entry of the commit, folders included."""
    body = _call_api(
        client,
        f"/repos/{link.owner}/{link.repo}/git/trees/{commit}?recursive=1",
        "application/vnd.github+json",
        deadline,
    )
    if body is None:
        raise DownloadError("GitHub did not return the repository's file list.")
    unexpected = DownloadError("GitHub sent an unexpected answer.")
    try:
        data = json.loads(body)
        if data["truncated"] is not False:
            raise LimitExceededError("The repository has too many files to be listed.")
        tree = []
        for item in data["tree"]:
            size = item["size"] if item["type"] == "blob" else 0
            entry = _Entry(item["path"], item["mode"], item["sha"], size)
            if not (
                all(isinstance(v, str) for v in (entry.path, entry.mode, entry.sha))
                and type(entry.size) is int
                and entry.size >= 0
            ):
                raise unexpected
            tree.append(entry)
    except (ValueError, KeyError, TypeError, RecursionError):
        raise unexpected from None
    return tree


def _select_folder(tree: list[_Entry], subpath: str) -> list[_Entry]:
    """The non-folder entries under subpath, with paths relative to it."""
    if not subpath:
        return [entry for entry in tree if entry.mode != "040000"]
    found = next((entry for entry in tree if entry.path == subpath), None)
    if found is not None and found.mode == "160000":
        return [_Entry(".", found.mode, found.sha, 0)]
    if found is None or found.mode != "040000":
        raise NotFoundError("Folder not found in the repository.")
    prefix = f"{subpath}/"
    return [
        _Entry(entry.path[len(prefix) :], entry.mode, entry.sha, entry.size)
        for entry in tree
        if entry.path.startswith(prefix) and entry.mode != "040000"
    ]


def _verify(
    client: httpx.Client,
    link: _Link,
    commit: str,
    subpath: str,
    wanted: list[_Entry],
    contents: dict[str, bytes],
    downloaded: int,
    deadline: float,
) -> tuple[dict[str, bytes], list[SkippedEntry]]:
    """Take each file from the archive if its hash matches, else download it."""
    files: dict[str, bytes] = {}
    skipped: list[SkippedEntry] = []
    missing: list[_Entry] = []
    seen: set[str] = set()

    for entry in wanted:
        if entry.path in seen:
            skipped.append(SkippedEntry(_printable(entry.path), "duplicate path"))
            continue
        seen.add(entry.path)
        if entry.mode == "160000":
            skipped.append(SkippedEntry(_printable(entry.path), "submodule"))
        elif not _is_safe(entry.path):
            skipped.append(SkippedEntry(_printable(entry.path), "unsafe path"))
        elif entry.mode == "120000":
            skipped.append(SkippedEntry(entry.path, "symlink"))
        elif entry.path in contents and _blob_sha(contents[entry.path]) == entry.sha:
            files[entry.path] = contents[entry.path]
        else:
            missing.append(entry)

    too_big = LimitExceededError(
        f"Downloading the repository takes more than {MAX_BYTES // 1024**2} MB."
    )
    allowed = missing[:MAX_SEPARATE_DOWNLOADS]
    skipped += [
        SkippedEntry(entry.path, "too many files to download")
        for entry in missing[MAX_SEPARATE_DOWNLOADS:]
    ]
    if downloaded + sum(entry.size for entry in allowed) > MAX_BYTES:
        raise too_big

    base = f"https://{_RAW_HOST}/{link.owner}/{link.repo}/{commit}/"
    folder = f"{subpath}/" if subpath else ""

    def get(entry: _Entry) -> bytes | None:
        url = base + quote(folder + entry.path)
        return _download_file(client, url, entry.size, deadline)

    pool = ThreadPoolExecutor(PARALLEL_DOWNLOADS)
    try:
        for entry, data in zip(allowed, pool.map(get, allowed)):
            if data is None:
                skipped.append(SkippedEntry(entry.path, "download failed"))
                continue
            downloaded += len(data)
            if downloaded > MAX_BYTES:
                raise too_big
            if len(data) == entry.size and _blob_sha(data) == entry.sha:
                files[entry.path] = data
            else:
                skipped.append(SkippedEntry(entry.path, "content mismatch"))
    finally:
        pool.shutdown(cancel_futures=True)
    return files, skipped


def _download_file(
    client: httpx.Client, url: str, size: int, deadline: float
) -> bytes | None:
    """One file, or None if it cannot be had. Stops soon after `size` bytes."""
    for _ in range(2):  # one retry, for a dropped connection or a server error
        _check_deadline(deadline)
        body = bytearray()
        try:
            with client.stream(
                "GET",
                url,
                headers=_headers("*/*"),
                follow_redirects=False,  # this host serves files directly
                timeout=TIMEOUT,
            ) as response:
                if response.status_code >= 500:
                    continue
                if response.status_code != 200:
                    return None
                for chunk in response.iter_raw():
                    body += chunk
                    _check_deadline(deadline)
                    if len(body) > size:
                        break  # already wrong; the caller reports the mismatch
                return bytes(body)
        except httpx.TransportError:
            continue
        except (httpx.HTTPError, httpx.InvalidURL):
            return None
    return None


def _headers(accept: str) -> dict[str, str]:
    # identity + iter_raw: httpx must not decompress anything unbounded.
    return {"Accept": accept, "Accept-Encoding": "identity", "User-Agent": "SkillGap"}


def _check_deadline(deadline: float) -> None:
    if time.monotonic() > deadline:
        raise DownloadError("The download took too long.")


def _blob_sha(data: bytes) -> str:
    """The id git gives a file with this content."""
    digest = hashlib.sha1(b"blob %d\0" % len(data), usedforsecurity=False)
    digest.update(data)
    return digest.hexdigest()


def _printable(path: str) -> str:
    return path.encode("utf-8", "backslashreplace").decode()


def _download(client: httpx.Client, url: str, deadline: float) -> bytes | None:
    """Return the compressed archive, or None on 404. Redirects are followed by hand."""
    for _ in range(MAX_REDIRECTS + 1):
        _check_deadline(deadline)
        try:
            with client.stream(
                "GET",
                url,
                headers=_headers("*/*"),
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
                too_big = LimitExceededError(
                    f"The download is larger than {MAX_BYTES // 1024**2} MB."
                )
                return _read_body(response, deadline, MAX_BYTES, too_big)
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


def _read_body(
    response: httpx.Response, deadline: float, limit: int, too_big: LimitExceededError
) -> bytes:
    # Content-Length only allows an early refusal; the count below is what holds.
    declared = response.headers.get("Content-Length", "")
    if declared.isdecimal() and int(declared) > limit:
        raise too_big
    body = bytearray()
    for chunk in response.iter_raw():
        body += chunk
        if len(body) > limit:
            raise too_big
        _check_deadline(deadline)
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
) -> tuple[dict[str, bytes], list[SkippedEntry]]:
    """Regular files under subpath, and the entries that cannot be used."""
    data = _decompress(archive)
    files: dict[str, bytes] = {}
    skipped: list[SkippedEntry] = []
    prefix = f"{subpath}/" if subpath else ""
    entries = 0
    total = 0

    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for member in tar:
                # GitHub wraps everything in one "repo-ref/" folder: drop it.
                name = member.name.partition("/")[2]
                if member.isdir():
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
                    shown = name[len(prefix) :] if name.startswith(prefix) else ""
                    shown = _printable(shown or member.name)
                    skipped.append(SkippedEntry(shown, "unsafe path"))
                    continue
                if not name.startswith(prefix):
                    continue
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

    return files, skipped


def _is_safe(name: str) -> bool:
    """Reject traversal, absolute paths, backslashes, control and non-UTF-8 bytes."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    if re.search(r"[\x00-\x1f\x7f\\]", name):
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))
