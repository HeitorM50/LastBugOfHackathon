"""The cache, the shared analyses, the limits per visitor and the places.

No network and no model is called.
"""

import asyncio
import logging
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from app import ai, main, timing, worker
from app.cache import ReportCache
from app.fetch import (
    NotFoundError,
    SkillFiles,
    SkippedEntry,
    Target,
    fetch_skill,
    resolve_link,
)
from app.pipeline import analyze_files
from app.schemas import Promise
from app.visitors import Window, address_of
from app.worker import Limits, Outcome, run_isolated

LINK = "https://github.com/octo/kit/tree/main/skills/tidy"
SKILL = b"---\ndescription: Tidies files.\n---\nTidy the files.\n"


class Server:
    """The analyses and the GitHub of one test."""

    def __init__(self):
        self.commits = {}  # link -> commit, "c" * 40 unless set
        self.ran = []  # the targets that were analyzed
        self.outcome = lambda target: Outcome(200, target.commit.encode(), cacheable=True)
        self.started = threading.Semaphore(0)
        self.finish = threading.Event()
        self.finish.set()

    def resolve(self, link):
        folder = link.partition("/tree/main/")[2]
        return Target("Octo", "kit", "main", folder, self.commits.get(link, "c" * 40))

    def run(self, job, link, limits):
        target = job.keywords["target"]
        self.ran.append(target)
        self.started.release()
        assert self.finish.wait(10)
        return self.outcome(target)


@pytest.fixture
def server(monkeypatch):
    server = Server()
    monkeypatch.setattr(main, "RESOLVE", server.resolve)
    monkeypatch.setattr(main, "run_isolated", server.run)
    monkeypatch.setattr(main, "_cache", ReportCache())
    monkeypatch.setattr(main, "_running", {})
    monkeypatch.setattr(main, "_requests", Window(1000, 600))
    monkeypatch.setattr(main, "_analyses", Window(1000, 600))
    monkeypatch.setattr(main, "_slots", threading.BoundedSemaphore(2))
    monkeypatch.delenv("RENDER", raising=False)
    return server


def post(client, link=LINK, **headers):
    return client.post("/analyze", json={"link": link}, headers=headers)


def free_places():
    """How many of the two places are free."""
    taken = 0
    while main._slots.acquire(blocking=False):
        taken += 1
    for _ in range(taken):
        main._slots.release()
    return taken


@contextmanager
def together(count, send):
    """Run `send(number)` in threads, and give their answers once all have ended."""
    answers = [None] * count

    def one(number):
        answers[number] = send(number)

    threads = [threading.Thread(target=one, args=(n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    try:
        yield answers
    finally:
        for thread in threads:
            thread.join(15)


def until(condition):
    end = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.01)


# --- the cache ---------------------------------------------------------------


def test_the_same_commit_is_analyzed_once(server):
    client = TestClient(main.app)
    first, second = post(client), post(client)
    assert (first.status_code, second.status_code) == (200, 200)
    assert first.content == second.content
    assert len(server.ran) == 1


def test_a_new_commit_is_never_answered_with_the_old_report(server):
    client = TestClient(main.app)
    assert post(client).content == b"c" * 40
    server.commits[LINK] = "d" * 40
    assert post(client).content == b"d" * 40
    assert [target.commit for target in server.ran] == ["c" * 40, "d" * 40]


def test_another_folder_of_the_same_commit_is_another_report(server):
    client = TestClient(main.app)
    post(client)
    post(client, LINK + "-two")
    assert len(server.ran) == 2


@pytest.mark.parametrize("status", [200, 422, 500, 504])
def test_partial_results_and_errors_are_not_kept(server, status):
    server.outcome = lambda target: Outcome(status, b"{}")
    client = TestClient(main.app)
    post(client)
    post(client)
    assert len(server.ran) == 2
    assert len(main._cache) == 0


def test_an_answer_from_the_cache_needs_no_place(server):
    client = TestClient(main.app)
    post(client)
    while main._slots.acquire(blocking=False):
        pass
    assert post(client).status_code == 200


def test_the_cache_is_bounded():
    cache = ReportCache(max_entries=3, max_bytes=10, max_entry_bytes=6)
    for name in "abc":
        cache.put(name, b"123")
    assert cache.get("a") == b"123"  # now "b" is the least recently used
    cache.put("d", b"1")
    assert (len(cache), cache.size, cache.get("b")) == (3, 7, None)
    cache.put("e", b"123456")
    assert cache.size <= 10
    assert cache.get("e") == b"123456"
    cache.put("big", b"1234567")
    assert cache.get("big") is None
    cache.put("e", b"1")
    assert cache.size == sum(len(cache.get(k) or b"") for k in "abcde")


# --- what may be kept --------------------------------------------------------


def analyzed(monkeypatch, skipped=(), ai_ran=True):
    def fetch(link, target=None):
        return SkillFiles("octo", "kit", "main", "", {"SKILL.md": SKILL}, tuple(skipped), "c" * 40)

    def read(files):
        if not ai_ran:
            raise ai.AIError("No AI model gave a usable answer.")
        return ai.Reading(Promise(summary="Tidies files.", quote=""), [], "fake")

    monkeypatch.setattr(worker, "fetch_skill", fetch)
    monkeypatch.setattr(
        worker,
        "analyze_files",
        lambda files, skip: analyze_files(files, skip, read=read, judge=lambda p, a, f: ai.Judgement(a, "")),
    )
    return worker.analyze_link(LINK)


def test_a_full_report_can_be_kept(monkeypatch):
    assert analyzed(monkeypatch).cacheable
    assert analyzed(monkeypatch, [SkippedEntry("a", "symlink")]).cacheable


def test_a_report_without_the_ai_cannot(monkeypatch):
    outcome = analyzed(monkeypatch, ai_ran=False)
    assert (outcome.status, outcome.cacheable) == (200, False)


def test_a_report_with_a_download_that_failed_cannot(monkeypatch):
    assert not analyzed(monkeypatch, [SkippedEntry("a", "download failed")]).cacheable


# --- the commit --------------------------------------------------------------


def test_the_commit_is_asked_for_once():
    paths = []

    def handle(request):
        paths.append(request.url.path)
        if "/commits/" in request.url.path:
            return httpx.Response(200, stream=httpx.ByteStream(b"a" * 40))
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handle))
    target = resolve_link(LINK, client=client)
    assert target == Target("octo", "kit", "main", "skills/tidy", "a" * 40)
    assert paths == ["/repos/octo/kit/commits/main"]
    paths.clear()
    with pytest.raises(Exception):  # the fake has no file list
        fetch_skill(LINK, client=client, target=target)
    assert not any("/commits/" in path for path in paths)


@pytest.mark.parametrize("folder", ["", "/skills/tidy"])
def test_the_link_of_a_commit_finds_the_report_of_the_branch(server, monkeypatch, folder):
    """What the site copies: one call to GitHub, and no second analysis."""
    paths = []

    def handle(request):  # feature/x is a branch, and feature is not
        paths.append(request.url.path.removeprefix("/repos/octo/kit/commits/"))
        known = paths[-1] in ("feature/x", "a" * 40)
        body = httpx.ByteStream(b"a" * 40)
        return httpx.Response(200, stream=body) if known else httpx.Response(422)

    github = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(main, "RESOLVE", lambda link: resolve_link(link, client=github))
    client = TestClient(main.app)
    repository = "https://github.com/octo/kit/tree/"
    branch = post(client, repository + "feature/x" + folder)
    assert paths == ["feature", "feature/x"]
    paths.clear()
    shared = post(client, repository + "a" * 40 + folder)
    assert paths == ["a" * 40]
    assert (shared.status_code, shared.content) == (200, branch.content)
    assert [target.subpath for target in server.ran] == [folder[1:]]


def test_a_link_that_github_does_not_know_takes_no_place(server, monkeypatch):
    def missing(link):
        raise NotFoundError("Not there.")

    monkeypatch.setattr(main, "RESOLVE", missing)
    response = post(TestClient(main.app))
    assert (response.status_code, response.json()["error"]["kind"]) == (404, "not_found")
    assert not server.ran and len(main._analyses) == 0


# --- one analysis for the same requests --------------------------------------


def test_identical_requests_at_once_share_one_analysis(server):
    server.finish.clear()
    with TestClient(main.app) as client:
        with together(5, lambda n: post(client)) as answers:
            assert server.started.acquire(timeout=5)
            until(lambda: len(main._requests._seen.get("unknown", ())) == 5)
            time.sleep(0.2)  # for the last one to reach the running analysis
            assert free_places() == 1
            server.finish.set()
    assert [a.status_code for a in answers] == [200] * 5
    assert len(server.ran) == 1
    assert free_places() == 2 and not main._running


def test_a_visitor_who_leaves_frees_the_place_and_the_others_get_the_report(server):
    server.finish.clear()

    async def leave_and_stay():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            first = asyncio.create_task(client.post("/analyze", json={"link": LINK}))
            assert await asyncio.to_thread(server.started.acquire, True, 5)
            second = asyncio.create_task(client.post("/analyze", json={"link": LINK}))
            await asyncio.sleep(0.2)
            first.cancel()  # the one who started it
            await asyncio.sleep(0.1)
            server.finish.set()
            return await second

    response = asyncio.run(leave_and_stay())
    assert response.status_code == 200
    assert len(server.ran) == 1
    assert free_places() == 2
    assert len(main._cache) == 1


@pytest.mark.parametrize("error", [RuntimeError("x"), OSError("x"), MemoryError()])
def test_a_failed_analysis_frees_the_place(server, error):
    def fail(target):
        raise error

    server.outcome = fail
    client = TestClient(main.app)
    for _ in range(4):
        assert post(client).status_code == 500
    assert free_places() == 2 and not main._running


def sleeps(link, **options):
    time.sleep(60)


def test_an_analysis_that_is_stopped_frees_the_place(server, monkeypatch):
    monkeypatch.setattr(main, "run_isolated", run_isolated)
    monkeypatch.setattr(main, "JOB", sleeps)
    monkeypatch.setattr(main, "LIMITS", Limits(seconds=0.3, cpu_seconds=20, memory_mb=300))
    client = TestClient(main.app)
    for _ in range(3):
        assert post(client).status_code == 504
    assert free_places() == 2


# --- the line ----------------------------------------------------------------


def test_a_third_analysis_waits_for_a_place(server):
    server.finish.clear()
    with TestClient(main.app) as client:
        with together(3, lambda n: post(client, f"{LINK}-{n}")) as answers:
            assert server.started.acquire(timeout=5)
            assert server.started.acquire(timeout=5)
            until(lambda: main._waiting == 1)
            server.finish.set()
    assert [a.status_code for a in answers] == [200] * 3
    assert main._waiting == 0 and free_places() == 2


def test_the_wait_and_the_line_are_bounded(server, monkeypatch):
    monkeypatch.setattr(main, "QUEUE_SECONDS", 0.2)
    monkeypatch.setattr(main, "MAX_WAITING", 1)
    server.finish.clear()
    with TestClient(main.app) as client:
        with together(2, lambda n: post(client, f"{LINK}-{n}")):
            assert server.started.acquire(timeout=5)
            assert server.started.acquire(timeout=5)
            late = post(client, f"{LINK}-late")
            assert (late.status_code, late.headers["retry-after"]) == (503, "30")
            assert late.json()["error"]["kind"] == "rate_limited"
            server.finish.set()
    assert main._waiting == 0 and free_places() == 2


# --- the limits of a visitor -------------------------------------------------


def test_new_analyses_are_limited_and_cached_ones_are_not(server, monkeypatch):
    monkeypatch.setattr(main, "_analyses", Window(2, 600))
    client = TestClient(main.app)
    assert [post(client, f"{LINK}-{n}").status_code for n in range(2)] == [200, 200]
    refused = post(client, f"{LINK}-2")
    assert refused.status_code == 429
    error = refused.json()["error"]
    assert error["kind"] == "rate_limited"
    assert "your network" in error["message"] and "GitHub" not in error["message"]
    assert 0 < int(refused.headers["retry-after"]) <= 600
    assert post(client, f"{LINK}-0").status_code == 200
    assert len(server.ran) == 2
    assert free_places() == 2


def test_every_request_counts_for_the_wider_limit(server, monkeypatch):
    monkeypatch.setattr(main, "_requests", Window(3, 600))
    client = TestClient(main.app)
    assert [post(client).status_code for _ in range(4)] == [200, 200, 200, 429]
    assert client.get("/health").status_code == 200


def test_a_busy_server_does_not_use_up_the_limit(server, monkeypatch):
    monkeypatch.setattr(main, "_analyses", Window(1, 600))
    monkeypatch.setattr(main, "MAX_WAITING", 0)
    monkeypatch.setattr(main, "_slots", threading.BoundedSemaphore(1))
    client = TestClient(main.app)
    main._slots.acquire()
    assert post(client).status_code == 503
    main._slots.release()
    assert post(client).status_code == 200


def test_the_window_slides_and_is_bounded():
    now = [0.0]
    window = Window(2, 10, max_visitors=3, clock=lambda: now[0])
    assert window.take("a") == 0
    now[0] = 4
    assert window.take("a") == 0
    assert window.take("a") == 6
    assert window.take("b") == 0  # others are not affected
    now[0] = 10
    assert window.take("a") == 0
    for visitor in "cdefg":
        window.take(visitor)
    assert len(window) == 3
    now[0] = 100
    window.take("z")
    assert len(window) == 1  # nothing is kept after its window


def as_seen(monkeypatch, on_render, **headers):
    if on_render:
        monkeypatch.setenv("RENDER", "true")
    else:
        monkeypatch.delenv("RENDER", raising=False)
    scope = {
        "type": "http",
        "client": ("10.0.0.7", 5000),
        "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()],
    }
    return address_of(main.Request(scope))


def test_behind_render_only_the_header_of_its_proxy_is_read(monkeypatch):
    forged = {"x_forwarded_for": "1.2.3.4", "true_client_ip": "1.2.3.4", "x_real_ip": "1.2.3.4"}
    assert as_seen(monkeypatch, True, cf_connecting_ip="203.0.113.5", **forged) == "203.0.113.5"
    assert as_seen(monkeypatch, True, **forged) == "10.0.0.7"


def test_elsewhere_no_header_is_read(monkeypatch):
    assert as_seen(monkeypatch, False, cf_connecting_ip="203.0.113.5") == "10.0.0.7"


def test_addresses_of_one_network_count_together(monkeypatch):
    def seen(address):
        return as_seen(monkeypatch, True, cf_connecting_ip=address)

    assert seen("2001:db8:1:2::1") == seen("2001:db8:1:2:ffff::9") != seen("2001:db8:1:3::1")
    assert seen("::ffff:203.0.113.5") == "203.0.113.5"
    assert seen("secret-value") == "unknown"


def test_forged_headers_do_not_get_around_the_limit(server, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(main, "_requests", Window(2, 600))
    client = TestClient(main.app)
    statuses = [
        post(client, **{"CF-Connecting-IP": "203.0.113.5", "X-Forwarded-For": f"9.9.9.{n}"}).status_code
        for n in range(3)
    ]
    assert statuses == [200, 200, 429]
    assert post(client, **{"CF-Connecting-IP": "203.0.113.6"}).status_code == 200


# --- the log -----------------------------------------------------------------


def test_the_log_has_no_address_and_no_link(server, monkeypatch, caplog):
    monkeypatch.setenv("RENDER", "true")
    server.outcome = lambda target: Outcome(200, b"{}", steps=(("rules", 0.25),))
    with caplog.at_level(logging.INFO):
        post(TestClient(main.app), **{"CF-Connecting-IP": "203.0.113.5"})
    assert "rules 0.2s" in caplog.text and "queue" in caplog.text
    for secret in ("203.0.113.5", "octo", "tidy"):
        assert secret not in "".join(
            record.getMessage() for record in caplog.records if record.name.startswith("uvicorn")
        )


def test_the_access_log_loses_the_address():
    record = logging.LogRecord(
        "uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("203.0.113.5:0", "POST", "/analyze", "1.1", 200), None,
    )
    assert main._without_address(record)
    assert record.getMessage() == '- - "POST /analyze HTTP/1.1" 200'


def test_the_steps_of_the_worker_reach_the_server():
    outcome = run_isolated(steps_taken, "", Limits(seconds=20, cpu_seconds=20, memory_mb=300))
    assert [name for name, _ in outcome.steps] == ["process start", "work"]


def steps_taken(link):
    with timing.step("work"):
        pass
    return Outcome(200, b"")
