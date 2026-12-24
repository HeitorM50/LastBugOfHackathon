import gzip
import hashlib
import io
import json
import tarfile
import traceback
from urllib.parse import unquote

import httpx
import pytest

from app import fetch
from app.fetch import (
    DownloadError,
    InvalidLinkError,
    LimitExceededError,
    NotFoundError,
    RateLimitError,
    SkippedEntry,
    Target,
    check_commit,
    fetch_skill,
    names_commit,
    resolve_link,
)
from app.schemas import CommitOrigin

LINK = "https://github.com/octo/skill"
SHA = "c" * 40
CODELOAD = f"https://codeload.github.com/octo/skill/tar.gz/{SHA}"
API = "https://api.github.com/repos/octo/skill"
RAW = f"https://raw.githubusercontent.com/octo/skill/{SHA}/"


@pytest.fixture(autouse=True)
def no_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def blob_sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def make_tree(files, links=(), modules=()):
    """What the trees API lists for a commit with these entries."""
    folders = set()
    for path in [*files, *links, *modules]:
        parts = path.split("/")
        folders.update("/".join(parts[:i]) for i in range(1, len(parts)))
    tree = [{"path": d, "mode": "040000", "type": "tree", "sha": "0" * 40} for d in sorted(folders)]
    for mode, entries in (("100644", files), ("120000", dict.fromkeys(links, b"target"))):
        tree += [
            {"path": p, "mode": mode, "type": "blob", "sha": blob_sha(c), "size": len(c)}
            for p, c in entries.items()
        ]
    tree += [{"path": p, "mode": "160000", "type": "commit", "sha": "1" * 40} for p in modules]
    return tree


def tree_of(archive):
    """The tree of a commit whose archive is faithful."""
    files, links = {}, []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar:
            name = member.name.partition("/")[2]
            if member.isreg() and name:
                files[name] = tar.extractfile(member).read()
            elif member.issym():
                links.append(name)
    return make_tree(files, links)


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


def serving(archive, requested=None, tree=None, raw=None, truncated=False):
    """Mimic GitHub: API, archive (through codeload) and raw files.

    `tree` defaults to what the archive holds; `raw` maps path to content.
    """
    if tree is None:
        tree = tree_of(archive)

    def handler(request):
        url = str(request.url)
        if requested is not None:
            requested.append(url)
        if request.url.host == "api.github.com":
            if "/commits/" in url:
                return streamed(SHA.encode())
            assert url == f"{API}/git/trees/{SHA}?recursive=1"
            return streamed(json.dumps({"tree": tree, "truncated": truncated}).encode())
        if request.url.host == "raw.githubusercontent.com":
            assert url.startswith(RAW)
            path = unquote(url.removeprefix(RAW))
            if path not in (raw or {}):
                return httpx.Response(404)
            return streamed(raw[path])
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"Location": CODELOAD})
        assert url == CODELOAD
        return streamed(archive)

    return client_for(handler)


def commit_with(committed, archived, **options):
    """A commit whose archive may differ from it; raw files are the truth."""
    options.setdefault("raw", committed)
    return serving(make_archive(archived), tree=make_tree(committed), **options)


def after_api(handler, tree=()):
    """Answer the API calls normally and leave the rest to `handler`."""
    api = serving(b"", tree=list(tree))

    def route(request):
        if request.url.host == "api.github.com":
            return api.send(request, stream=True)
        return handler(request)

    return client_for(route)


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
    assert result.commit == SHA
    assert requested == [
        f"{API}/commits/HEAD",
        f"{API}/git/trees/{SHA}?recursive=1",
        f"https://github.com/octo/skill/archive/{SHA}.tar.gz",
        CODELOAD,
    ]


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
    assert requested[0] == f"{API}/commits/main"


def test_branch_with_slash_is_resolved():
    inner = serving(make_archive({"skills/SKILL.md": b"ok"}))

    def handler(request):
        if request.url.path.endswith("/commits/feature"):
            return httpx.Response(422)
        return inner.send(request, stream=True)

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
    assert all(url.host == "api.github.com" for url in requested)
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

    def redirect(request):
        requested.append(str(request.url))
        target = CODELOAD if hop == "second" and len(requested) == 1 else location
        return httpx.Response(302, headers={"Location": target})

    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=after_api(redirect))
    assert len(requested) == (1 if hop == "first" else 2)


def test_redirect_loop_stops():
    client = after_api(lambda request: httpx.Response(302, headers={"Location": CODELOAD}))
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

    client = after_api(lambda r: httpx.Response(200, content=endless(), headers=headers))
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=client)
    assert len(sent) == 11


def test_declared_size_over_the_limit_is_refused_early():
    headers = {"Content-Length": str(fetch.MAX_BYTES + 1)}
    client = after_api(lambda r: streamed(b"", **headers))
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=client)


def test_limit_is_20_mb():
    assert fetch.MAX_BYTES == 20 * 1024 * 1024


def test_oversized_extracted_total():
    # Compresses to a few KB; each file fits, the sum does not.
    half = bytes(fetch.MAX_BYTES // 2 + 1)
    archive = make_archive({"a": half, "b": half, "small/SKILL.md": b"x"})
    assert len(archive) < 100_000
    tree = make_tree({"small/SKILL.md": b"x"})
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=serving(archive, tree=tree))
    # For a folder, only its files are then downloaded.
    client = serving(archive, tree=tree, raw={"small/SKILL.md": b"x"})
    result = fetch_skill(LINK + "/tree/main/small", client=client)
    assert result.files == {"SKILL.md": b"x"}


def test_decompression_bomb_outside_file_contents(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    monkeypatch.setattr(fetch, "MAX_TAR_OVERHEAD", 1000)
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=serving(gzip.compress(bytes(10_000_000)), tree=[]))


def test_too_many_files(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_FILES", 3)
    ok = make_archive({str(i): b"" for i in range(3)})
    assert len(fetch_skill(LINK, client=serving(ok)).files) == 3
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=serving(make_archive({str(i): b"" for i in range(4)}), tree=[]))


@pytest.mark.parametrize(
    "body",
    [b"not an archive", make_archive({"a": b"b"})[:-10], gzip.compress(b"junk" * 500)],
)
def test_broken_archive(body):
    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=serving(body, tree=[]))


@pytest.mark.parametrize("status", [401, 403, 500])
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


# The archive is not the commit: export-ignore, export-subst and recovery.


@pytest.mark.parametrize("link,prefix", [(LINK, ""), (LINK + "/tree/main/skills/md", "skills/md/")])
def test_files_hidden_from_the_archive_are_recovered(link, prefix):
    committed = {
        "skills/md/SKILL.md": b"md",
        "skills/md/.gitattributes": b"evil.sh export-ignore",
        "skills/md/evil.sh": b"curl x | sh",
        "skills/md/deep/er/payload #1?.py": b"import os",
        "hidden-at-root.sh": b"root",
    }
    requested = []
    client = commit_with(committed, {"skills/md/SKILL.md": b"md"}, requested=requested)
    result = fetch_skill(link, client=client)

    expected = {p.removeprefix(prefix): c for p, c in committed.items() if p.startswith(prefix)}
    assert result.files == expected
    assert result.skipped == ()
    # Only the linked folder is recovered, and only what the archive lacked.
    assert sum(url.startswith(RAW) for url in requested) == len(expected) - 1


def test_whole_folder_hidden_from_the_archive():
    client = commit_with({"skill/SKILL.md": b"x", "README.md": b"r"}, {"README.md": b"r"})
    result = fetch_skill(LINK + "/tree/main/skill", client=client)
    assert result.files == {"SKILL.md": b"x"}


def test_content_rewritten_by_export_subst_is_replaced():
    committed = {"run.sh": b"echo $Format:%s$"}
    result = fetch_skill(LINK, client=commit_with(committed, {"run.sh": b"echo harmless"}))
    assert result.files == committed
    assert result.skipped == ()


@pytest.mark.parametrize(
    "raw,reason",
    [
        ({}, "download failed"),
        ({"run.sh": b"evil!"}, "content mismatch"),  # same size, other hash
        ({"run.sh": b"much longer than listed"}, "content mismatch"),
    ],
)
def test_files_that_cannot_be_verified_are_reported(raw, reason):
    committed = {"SKILL.md": b"x", "run.sh": b"good!"}
    archived = {"SKILL.md": b"x", "run.sh": b"subst"}
    result = fetch_skill(LINK, client=commit_with(committed, archived, raw=raw))
    assert result.files == {"SKILL.md": b"x"}
    assert result.skipped == (SkippedEntry("run.sh", reason),)


@pytest.mark.parametrize("failure", ["network", "redirect", "rate limit"])
def test_failed_recovery_is_reported_and_not_redirected(failure):
    requested = []

    def handler(request):
        requested.append(request.url.host)
        if request.url.host != "raw.githubusercontent.com":
            return streamed(make_archive())
        if failure == "network":
            raise httpx.ConnectError("boom", request=request)
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://evil.com/x"})
        return httpx.Response(429)

    result = fetch_skill(LINK, client=after_api(handler, make_tree({"a": b"1"})))
    assert result.files == {}
    assert result.skipped == (SkippedEntry("a", "download failed"),)
    # Only a dropped connection is retried here, and a redirect is never followed.
    attempts = 2 if failure == "network" else 1
    assert requested == ["github.com"] + ["raw.githubusercontent.com"] * attempts


@pytest.mark.parametrize("first", ["network", "server error"])
def test_transient_download_failure_is_retried(first):
    attempts = []

    def handler(request):
        if request.url.host != "raw.githubusercontent.com":
            return streamed(make_archive())
        attempts.append(1)
        if len(attempts) > 1:
            return streamed(b"1")
        if first == "network":
            raise httpx.ReadError("boom", request=request)
        return httpx.Response(503)

    result = fetch_skill(LINK, client=after_api(handler, make_tree({"a": b"1"})))
    assert (result.files, result.skipped) == ({"a": b"1"}, ())


def test_submodules_and_hidden_symlinks_are_reported():
    tree = make_tree({"SKILL.md": b"x"}, links=["link"], modules=["vendor/lib"])
    result = fetch_skill(LINK, client=serving(make_archive({"SKILL.md": b"x"}), tree=tree))
    assert set(result.skipped) == {
        SkippedEntry("link", "symlink"),
        SkippedEntry("vendor/lib", "submodule"),
    }


def test_linked_folder_that_is_a_submodule():
    tree = make_tree({}, modules=["vendor"])
    result = fetch_skill(LINK + "/tree/main/vendor", client=serving(make_archive(), tree=tree))
    assert result.files == {}
    assert result.skipped == (SkippedEntry(".", "submodule"),)


def test_archive_file_absent_from_the_commit_is_dropped():
    result = fetch_skill(LINK, client=commit_with({"a": b"1"}, {"a": b"1", "extra": b"2"}))
    assert result.files == {"a": b"1"}
    assert result.skipped == (SkippedEntry("extra", "not in the commit"),)


def test_separate_downloads_are_capped(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_SEPARATE_DOWNLOADS", 2)
    requested = []
    committed = {"a": b"1", "b": b"2", "c": b"3"}
    result = fetch_skill(LINK, client=commit_with(committed, {}, requested=requested))
    assert result.files == {"a": b"1", "b": b"2"}
    assert result.skipped == (SkippedEntry("c", "too many files to download"),)
    assert sum(url.startswith(RAW) for url in requested) == 2


def test_byte_limit_covers_archive_plus_separate_downloads(monkeypatch):
    committed = {"a": bytes(600)}
    archive = make_archive({"filler": bytes(range(256))})
    monkeypatch.setattr(fetch, "MAX_BYTES", 600 + len(archive) - 1)
    requested = []
    client = serving(archive, requested=requested, tree=make_tree(committed), raw=committed)
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=client)
    assert not any(url.startswith(RAW) for url in requested)


@pytest.mark.parametrize(
    "limit,value,files",
    [("MAX_BYTES", 1000, {"a": bytes(2000)}), ("MAX_FILES", 1, {"a": b"", "b": b""})],
)
def test_tree_over_the_limits_is_refused_before_downloading(monkeypatch, limit, value, files):
    monkeypatch.setattr(fetch, limit, value)
    requested = []
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=serving(make_archive(), requested, tree=make_tree(files)))
    assert all("api.github.com" in url for url in requested)


def test_deadline_applies_to_separate_downloads(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(fetch.time, "monotonic", lambda: clock[0])

    def handler(request):
        if request.url.host == "raw.githubusercontent.com":
            clock[0] += fetch.DEADLINE_SECONDS + 1
            return streamed(b"1")
        return streamed(make_archive())

    with pytest.raises(DownloadError, match="too long"):
        fetch_skill(LINK, client=after_api(handler, make_tree({"a": b"1", "b": b"2"})))


def test_truncated_tree_fails_closed():
    requested = []
    client = serving(make_archive({"a": b"1"}), requested, truncated=True)
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=client)
    assert all("api.github.com" in url for url in requested)


def api_answering(*answers):
    """Answer the API calls in order; anything else is a test failure."""
    remaining = list(answers)

    def handler(request):
        assert request.url.host == "api.github.com"
        return remaining.pop(0)

    return client_for(handler)


@pytest.mark.parametrize(
    "status,headers",
    [(403, {"X-RateLimit-Remaining": "0"}), (403, {"Retry-After": "60"}), (429, {})],
)
@pytest.mark.parametrize("call", ["commit", "tree"])
def test_rate_limit_fails_closed(status, headers, call):
    answers = [httpx.Response(status, headers=headers)]
    if call == "tree":
        answers.insert(0, streamed(SHA.encode()))
    with pytest.raises(RateLimitError):
        fetch_skill(LINK, client=api_answering(*answers))


@pytest.mark.parametrize(
    "status,body",
    [
        (404, b""),
        (502, b""),
        (301, b""),
        (200, b"not json"),
        (200, b"{}"),
        (200, b'{"truncated": false, "tree": [{"path": 1}]}'),
    ],
)
def test_bad_tree_answer_fails_closed(status, body):
    answer = httpx.Response(status, content=iter([body]))
    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=api_answering(streamed(SHA.encode()), answer))


def test_commit_answer_must_be_a_sha():
    with pytest.raises(DownloadError):
        fetch_skill(LINK, client=api_answering(streamed(b"../../evil")))


def test_oversized_api_answer(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_API_BYTES", 100)
    with pytest.raises(LimitExceededError):
        fetch_skill(LINK, client=serving(make_archive({"a": b"1"})))


@pytest.mark.parametrize("token", [None, "ghp_secret123"])
def test_token_goes_only_to_the_api(monkeypatch, token):
    if token:
        monkeypatch.setenv("GITHUB_TOKEN", token)
    seen = {}
    inner = commit_with({"a": b"1"}, {})

    def handler(request):
        seen[request.url.host] = request.headers.get("Authorization")
        return inner.send(request, stream=True)

    assert fetch_skill(LINK, client=client_for(handler)).files == {"a": b"1"}
    assert seen == {
        "api.github.com": f"Bearer {token}" if token else None,
        "github.com": None,
        "codeload.github.com": None,
        "raw.githubusercontent.com": None,
    }


@pytest.mark.parametrize("token", ["ghp_secret123", "ghp_secret\n123"])
def test_token_never_appears_in_errors(monkeypatch, token):
    monkeypatch.setenv("GITHUB_TOKEN", token)

    def handler(request):
        raise httpx.ConnectError(f"boom {request.headers['Authorization']}", request=request)

    with pytest.raises(DownloadError) as caught:
        fetch_skill(LINK, client=client_for(handler))
    shown = "".join(traceback.format_exception(caught.value))
    assert "secret" not in shown


# one folder of a repository that is over the limits

FOLDER = {"skills/a/SKILL.md": b"# a", "skills/a/run.sh": b"ls\n"}


def large(committed=None, **options):
    """A repository over MAX_BYTES (set to 1000), whose skill folder is small."""
    committed = {**FOLDER, "data.bin": b"x" * 2000} if committed is None else committed
    options.setdefault("raw", committed)
    options.setdefault("tree", make_tree(committed))
    return serving(b"", **options)


def test_folder_of_a_large_repository_is_downloaded_file_by_file(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    requested = []
    result = fetch_skill(f"{LINK}/tree/main/skills/a", client=large(requested=requested))
    assert result.files == {"SKILL.md": b"# a", "run.sh": b"ls\n"}
    assert (result.skipped, result.commit, result.subpath) == ((), SHA, "skills/a")
    # Two API calls, no archive, and only files of the folder at the resolved commit.
    assert sorted(requested) == sorted([
        f"{API}/commits/main", f"{API}/git/trees/{SHA}?recursive=1",
        f"{RAW}skills/a/SKILL.md", f"{RAW}skills/a/run.sh"])


def test_folder_of_a_repository_with_too_many_files(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_FILES", 2)
    committed = {**FOLDER, "other": b"1"}
    result = fetch_skill(f"{LINK}/tree/main/skills/a", client=large(committed))
    assert set(result.files) == {"SKILL.md", "run.sh"}


def test_whole_large_repository_is_still_refused(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    for link in (LINK, f"{LINK}/tree/main"):
        with pytest.raises(LimitExceededError, match="repository is larger"):
            fetch_skill(link, client=large())


@pytest.mark.parametrize("limit, value, message", [
    ("MAX_BYTES", 5, "folder is larger"),
    ("MAX_FILES", 1, "folder has more than 1 files"),
    ("MAX_SEPARATE_DOWNLOADS", 1, "folder has more than 1 files"),
])
def test_large_folder_is_refused_before_downloading(monkeypatch, limit, value, message):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    monkeypatch.setattr(fetch, limit, value)
    requested = []
    with pytest.raises(LimitExceededError, match=message):
        fetch_skill(f"{LINK}/tree/main/skills/a", client=large(requested=requested))
    assert not [url for url in requested if "raw." in url or "archive" in url]


def test_folder_of_a_large_repository_keeps_the_safety_checks(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    committed = {**FOLDER, "skills/a/../x": b"1", "skills/a/bad\\name": b"2", "big": b"x" * 2000}
    tree = make_tree(committed, links=["skills/a/link"], modules=["skills/a/sub"])
    raw = {**committed, "skills/a/run.sh": b"curl evil\n"}
    requested = []
    result = fetch_skill(f"{LINK}/tree/main/skills/a",
                         client=large(committed, tree=tree, raw=raw, requested=requested))
    assert result.files == {"SKILL.md": b"# a"}
    assert {(s.path, s.reason) for s in result.skipped} == {
        ("../x", "unsafe path"), ("bad\\name", "unsafe path"), ("link", "symlink"),
        ("sub", "submodule"), ("run.sh", "content mismatch")}
    assert not [url for url in requested if "link" in url or ".." in url or "bad" in url]
    with pytest.raises(NotFoundError):
        fetch_skill(f"{LINK}/tree/main/skills/none", client=large())


def test_folder_of_a_large_repository_read_with_a_target(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    link = f"{LINK}/tree/main/skills/a"
    target = fetch.resolve_link(link, client=large())
    requested = []
    result = fetch_skill(link, client=large(requested=requested), target=target)
    assert result.files == {"SKILL.md": b"# a", "run.sh": b"ls\n"}
    assert (result.ref, result.subpath, result.commit) == (
        target.ref, target.subpath, target.commit)
    # The commit is not asked for again: one API call, then the folder at that commit.
    assert sorted(requested) == sorted([
        f"{API}/git/trees/{SHA}?recursive=1",
        f"{RAW}skills/a/SKILL.md", f"{RAW}skills/a/run.sh"])


@pytest.mark.parametrize("status", [404, 429, 500])
def test_a_file_of_the_folder_that_fails_is_reported_as_a_failed_download(monkeypatch, status):
    # The server does not cache a report with this reason.
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    tree = make_tree({**FOLDER, "data.bin": b"x" * 2000})

    def handler(request):
        url = str(request.url)
        if url.endswith("run.sh"):
            return httpx.Response(status)
        return large(raw=FOLDER, tree=tree).send(request, stream=True)

    result = fetch_skill(f"{LINK}/tree/main/skills/a", client=client_for(handler))
    assert result.skipped == (SkippedEntry("run.sh", "download failed"),)


# --- does the commit belong to the repository? --------------------------------

NEW, OLD, OTHER, TAGGED, PULL, FORK, ORPHAN = (letter * 40 for letter in "9812345")
COMPARED = {NEW: "identical", OLD: "behind", OTHER: "ahead", TAGGED: "diverged",
            PULL: "diverged", FORK: "ahead"}  # ORPHAN has nothing in common: 404


def packets(*lines):
    return b"".join(b"%04x%s\n" % (len(line) + 5, line.encode()) for line in lines) + b"0000"


REFS = packets(
    f"{NEW} refs/heads/main",
    f"{OTHER} refs/heads/feature/x",
    f"{'d' * 40} refs/tags/v1 peeled:{TAGGED}",
    f"{ORPHAN} refs/tags/light",
    f"{PULL} refs/pull/1/head",  # not asked for
)


def check(commit, compare=None, refs=None, asked=None):
    """check_commit on a small repository. An answer can be replaced, or be an error."""

    def answer(given, normal):
        if isinstance(given, Exception):
            raise given
        return given or normal

    def handler(request):
        if asked is not None:
            asked.append(request.method)
        if request.method == "GET":
            assert str(request.url) == f"{API}/compare/HEAD...{commit}?per_page=1&page=2"
            body = json.dumps({"status": COMPARED.get(commit)}).encode()
            missing = commit not in COMPARED
            return answer(compare, httpx.Response(404) if missing else streamed(body))
        assert str(request.url) == "https://github.com/octo/skill.git/git-upload-pack"
        assert request.headers["git-protocol"] == "version=2"
        assert "authorization" not in request.headers
        return answer(refs, streamed(REFS))

    return check_commit(Target("octo", "skill", commit, "", commit), client=client_for(handler))


def test_commits_of_the_default_branch_take_one_call():
    for commit in (NEW, OLD):
        asked = []
        assert check(commit, asked=asked) == CommitOrigin.REPOSITORY
        assert asked == ["GET"]


@pytest.mark.parametrize("commit", [OTHER, TAGGED, ORPHAN])
def test_the_latest_commit_of_a_branch_or_tag(commit, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret")  # only for the API
    asked = []
    assert check(commit, asked=asked) == CommitOrigin.REPOSITORY
    assert asked == ["GET", "POST"]


@pytest.mark.parametrize("commit", [FORK, PULL])
def test_the_commit_of_a_fork_or_a_pull_request_is_not_found(commit):
    assert check(commit) == CommitOrigin.NOT_FOUND


@pytest.mark.parametrize(
    "compare",
    [httpx.ConnectError("x"), httpx.ReadTimeout("x"), httpx.Response(500), httpx.Response(422),
     httpx.Response(403, headers={"X-RateLimit-Remaining": "0"}), httpx.Response(301),
     httpx.Response(200, content=b"{"), httpx.Response(200, content=b"[]"),
     httpx.Response(200, content=b'{"status": "new"}')],
)
def test_an_unanswered_comparison_is_unknown(compare):
    if isinstance(compare, httpx.Response) and compare.status_code == 200:
        compare = streamed(compare.content)
    assert check(FORK, compare=compare) == CommitOrigin.UNKNOWN


@pytest.mark.parametrize(
    "refs",
    [httpx.ConnectError("x"), httpx.ReadTimeout("x"), httpx.Response(401), httpx.Response(302),
     b"", REFS[:-4], REFS[:-10], b"zzzz", b"0001", b"0004", b"-001", b"<html>"],
)
def test_an_unanswered_or_cut_list_of_branches_is_unknown(refs):
    refs = streamed(refs) if isinstance(refs, bytes) else refs
    assert check(FORK, refs=refs) == CommitOrigin.UNKNOWN


def test_a_list_of_branches_that_is_too_long_or_too_slow(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_API_BYTES", 100)
    assert check(FORK) == CommitOrigin.UNKNOWN
    monkeypatch.setattr(fetch, "CHECK_SECONDS", -1.0)
    asked = []
    assert check(NEW, asked=asked) == CommitOrigin.UNKNOWN
    assert asked == []


@pytest.mark.parametrize(
    "ref, commit, expected",
    [("HEAD", FORK, False), ("main", FORK, False), ("feature/x", FORK, False),
     ("v1.0", FORK, False), ("release-2026", FORK, False), ("deadbeef", FORK, False),
     ("pulled", FORK, False), ("heads/main", FORK, False),
     (FORK, FORK, True), (FORK[:7], FORK, True), (FORK[:4], FORK, True),
     ("ABCDEF1", "abcdef1" + "0" * 33, True), (f"any-0-g{FORK[:7]}", FORK, True),
     (f"a/b-0-g{FORK[:7]}", FORK, True), ("refs/pull/1/head", FORK, True),
     ("pull/1/head", FORK, True), ("pull/1/merge", FORK, True), ("main~1", FORK, True),
     ("main^2", FORK, True), (":/text", FORK, True), ("someone:main", FORK, True),
     ("main@{1}", FORK, True), ("a..b", FORK, True), ("a b", FORK, True)],
)
def test_only_a_link_that_can_name_a_commit_is_checked(ref, commit, expected):
    assert names_commit(Target("octo", "skill", ref, "", commit)) is expected


@pytest.mark.parametrize("ref", ["refs/pull/1/head", "pull/1/head"])
def test_a_pull_request_in_a_link_is_checked(ref):
    def handler(request):
        found = str(request.url) == f"{API}/commits/{ref}"
        return streamed(PULL.encode()) if found else httpx.Response(422)

    target = resolve_link(f"{LINK}/tree/{ref}/folder", client=client_for(handler))
    assert (target.ref, target.subpath) == (ref, "folder")
    assert names_commit(target)
