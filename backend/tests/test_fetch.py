import gzip
import io
import tarfile

import httpx
import pytest

from app import fetch
from app.fetch import (
    DownloadError,
    InvalidLinkError,
    LimitExceededError,
    NotFoundError,
    SkippedEntry,
    fetch_skill,
)

LINK = "https://github.com/octo/skill"
CODELOAD = "https://codeload.github.com/octo/skill/tar.gz/HEAD"


def make_archive(files=None, specials=()):
    """Build a tar.gz like GitHub's: everything under one top folder."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        top = tarfile.TarInfo("skill-main")
        top.type = tarfile.DIRTYPE
        tar.addfile(top)
        for name, content in (files or {}).items():
            info = tarfile.TarInfo(f"skill-main/{name}")
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
        for name, kind, target in specials:
            info = tarfile.TarInfo(f"skill-main/{name}")
            info.type = kind
            info.linkname = target
            tar.addfile(info)
    return buffer.getvalue()


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def streamed(body, **headers):
    # An iterator keeps the response unread, like a real network stream.
    return httpx.Response(200, content=iter([body]), headers=headers)


def serving(archive, requested=None):
    """Mimic GitHub: github.com redirects to codeload, which sends the archive."""

    def handler(request):
        if requested is not None:
            requested.append(str(request.url))
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"Location": CODELOAD})
        return streamed(archive)

    return client_for(handler)


def no_network():
    def handler(request):
        raise AssertionError(f"unexpected request to {request.url}")

    return client_for(handler)


@pytest.mark.parametrize(
    "link",
    [
        "http://github.com/octo/skill",
        "git@github.com:octo/skill.git",
        "file:///etc/passwd",
        "https://gitlab.com/octo/skill",
        "https://github.com.evil.com/octo/skill",
        "https://evilgithub.com/octo/skill",
        "https://evil.com/github.com/octo/skill",
        "https://evil.com?github.com/octo/skill",
        "https://www.github.com/octo/skill",
        "https://codeload.github.com/octo/skill",
        "https://github.com./octo/skill",
        "https://user:pass@github.com/octo/skill",
        "https://github.com@evil.com/octo/skill",
        "https://github.com:443/octo/skill",
        "https://github.com:8080/octo/skill",
        "https://github.com\\@evil.com/octo/skill",
        "https://g\u0456thub.com/octo/skill",  # Cyrillic i
        "https://git\nhub.com/octo/skill",
        "https://[github.com/octo/skill",
        "https://github.com",
        "https://github.com/octo",
        "https://github.com/octo/..",
        "https://github.com/octo//skill",
        "https://github.com/octo/skill/tree",
        "https://github.com/octo/skill/blob/main/SKILL.md",
        "https://github.com/octo/skill/tree/main/../x",
        "https://github.com/octo/skill/tree/main/%2e%2e/x",
        "https://github.com/octo/skill/tree/main/a%2fb",
        "",
        None,
    ],
)
def test_rejected_links_never_reach_the_network(link):
    with pytest.raises(InvalidLinkError):
        fetch_skill(link, client=no_network())


@pytest.mark.parametrize("link", [LINK, LINK + "/", LINK + ".git", LINK + "?tab=readme"])
def test_root_link_returns_raw_files(link):
    requested = []
    archive = make_archive({"SKILL.md": b"# hi", "bin/tool": b"\x00\xff\x7f"})
    result = fetch_skill(link, client=serving(archive, requested))
    assert result.files == {"SKILL.md": b"# hi", "bin/tool": b"\x00\xff\x7f"}
    assert result.skipped == ()
    assert (result.owner, result.repo, result.ref, result.subpath) == ("octo", "skill", "HEAD", "")
    assert requested == ["https://github.com/octo/skill/archive/HEAD.tar.gz", CODELOAD]


def test_hidden_files_and_node_modules_are_listed():
    files = {
        ".env": b"A=1",
        ".hidden/run.sh": b"echo",
        "node_modules/dep/index.js": b"x",
        "node_modules/.bin/dep": b"y",
    }
    assert fetch_skill(LINK, client=serving(make_archive(files))).files == files


def test_subfolder_link_returns_only_that_folder():
    requested = []
    archive = make_archive(
        {"skills/md/SKILL.md": b"md", "skills/md-other/SKILL.md": b"no", "README.md": b"no"}
    )
    result = fetch_skill(LINK + "/tree/main/skills/md", client=serving(archive, requested))
    assert result.files == {"SKILL.md": b"md"}
    assert (result.ref, result.subpath) == ("main", "skills/md")
    assert requested[0] == "https://github.com/octo/skill/archive/main.tar.gz"


def test_branch_with_slash_is_resolved():
    def handler(request):
        if request.url.path.endswith("/archive/feature.tar.gz"):
            return httpx.Response(404)
        assert request.url.path.endswith("/archive/feature/x.tar.gz")
        return streamed(make_archive({"skills/SKILL.md": b"ok"}))

    result = fetch_skill(LINK + "/tree/feature/x/skills", client=client_for(handler))
    assert (result.ref, result.subpath, result.files) == ("feature/x", "skills", {"SKILL.md": b"ok"})


@pytest.mark.parametrize("folder", ["missing", "SKILL.md"])
def test_missing_folder(folder):
    client = serving(make_archive({"SKILL.md": b"x"}))
    with pytest.raises(NotFoundError):
        fetch_skill(f"{LINK}/tree/main/{folder}", client=client)


@pytest.mark.parametrize("path", ["", "/tree/nope", "/tree/a/b/c/d/e/f/g"])
def test_missing_repository_or_branch(path):
    requested = []

    def handler(request):
        requested.append(request.url)
        return httpx.Response(404)

    with pytest.raises(NotFoundError):
        fetch_skill(LINK + path, client=client_for(handler))
    assert len(requested) <= fetch.MAX_REF_SEGMENTS


def test_links_are_reported_and_not_followed():
    archive = make_archive(
        {"SKILL.md": b"x"},
        specials=[
            ("secret", tarfile.SYMTYPE, "/etc/passwd"),
            ("hard", tarfile.LNKTYPE, "skill-main/SKILL.md"),
            ("pipe", tarfile.FIFOTYPE, ""),
            ("dev", tarfile.CHRTYPE, ""),
        ],
    )
    result = fetch_skill(LINK, client=serving(archive))
    assert result.files == {"SKILL.md": b"x"}
    assert set(result.skipped) == {
        SkippedEntry("secret", "symlink"),
        SkippedEntry("hard", "hardlink"),
        SkippedEntry("pipe", "special file"),
        SkippedEntry("dev", "special file"),
    }


def test_symlinked_skill_folder_is_reported():
    archive = make_archive(specials=[("skills/md", tarfile.SYMTYPE, "../..")])
    result = fetch_skill(LINK + "/tree/main/skills", client=serving(archive))
    assert result.files == {}
    assert result.skipped == (SkippedEntry("md", "symlink"),)


@pytest.mark.parametrize("name", ["../evil", "a/../../evil", "/abs", "a\\..\\evil", "a\nb"])
def test_unsafe_paths_are_reported_and_left_out(name):
    archive = make_archive({"ok": b"1", name: b"evil"})
    result = fetch_skill(LINK, client=serving(archive))
    assert result.files == {"ok": b"1"}
    assert [entry.reason for entry in result.skipped] == ["unsafe path"]


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.com/x",
        "http://codeload.github.com/x",
        "https://codeload.github.com.evil.com/x",
        "https://codeload.github.com:8443/x",
        "https://user@codeload.github.com/x",
        "https://github.com/octo/other/archive/HEAD.tar.gz",
        "/relative",
        "",
    ],
)
@pytest.mark.parametrize("hop", ["first", "second"])
def test_redirects_to_other_places_are_refused(location, hop):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        target = CODELOAD if hop == "second" and len(requested) == 1 else location
        return httpx.Response(302, headers={"Location": target})

    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=client_for(handler))
    assert len(requested) == (1 if hop == "first" else 2)


def test_redirect_loop_stops():
    client = client_for(lambda request: httpx.Response(302, headers={"Location": CODELOAD}))
    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=client)


@pytest.mark.parametrize("headers", [{}, {"Content-Length": "10"}])
def test_oversized_stream_is_cut_off(monkeypatch, headers):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    sent = []

    def endless():
        while True:
            sent.append(1)
            yield b"x" * 100

    client = client_for(lambda r: httpx.Response(200, content=endless(), headers=headers))
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=client)
    assert len(sent) == 11


def test_declared_size_over_the_limit_is_refused_early():
    headers = {"Content-Length": str(fetch.MAX_BYTES + 1)}
    client = client_for(lambda r: streamed(b"", **headers))
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=client)


def test_limit_is_20_mb():
    assert fetch.MAX_BYTES == 20 * 1024 * 1024


@pytest.mark.parametrize("link", [LINK, LINK + "/tree/main/small"])
def test_oversized_extracted_total(link):
    # Compresses to a few KB; each file fits, the sum does not.
    half = bytes(fetch.MAX_BYTES // 2 + 1)
    archive = make_archive({"a": half, "b": half, "small/SKILL.md": b"x"})
    assert len(archive) < 100_000
    with pytest.raises(LimitExceededError):
        fetch_skill(link, client=serving(archive))


def test_decompression_bomb_outside_file_contents(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    monkeypatch.setattr(fetch, "MAX_TAR_OVERHEAD", 1000)
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=serving(gzip.compress(bytes(10_000_000))))


def test_too_many_files(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_FILES", 3)
    ok = make_archive({str(i): b"" for i in range(3)})
    assert len(fetch_skill(LINK, client=serving(ok)).files) == 3
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=serving(make_archive({str(i): b"" for i in range(4)})))


@pytest.mark.parametrize(
    "body",
    [b"not an archive", make_archive({"a": b"b"})[:-10], gzip.compress(b"junk" * 500)],
)
def test_broken_archive(body):
    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=serving(body))


@pytest.mark.parametrize("status", [403, 429, 500])
def test_error_status(status):
    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=client_for(lambda r: httpx.Response(status)))


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
def test_network_failure(error):
    def handler(request):
        raise error("boom", request=request)

    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=client_for(handler))


def test_slow_download_hits_the_deadline(monkeypatch):
    monkeypatch.setattr(fetch, "DEADLINE_SECONDS", -1)
    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=serving(make_archive({"a": b"b"})))


def test_entry_outside_the_top_folder_is_left_out():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        tar.addfile(tarfile.TarInfo("loose"))
    result = fetch_skill(LINK, client=serving(buffer.getvalue()))
    assert result.files == {}
    assert result.skipped == (SkippedEntry("loose", "unsafe path"),)
