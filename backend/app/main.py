"""FastAPI entry point: POST /analyze and GET /health.

    uvicorn app.main:app

A success is the AnalyzeResponse of schemas.py. Every error has one shape:
{"error": {"kind": "...", "message": "..."}}.

A request asks GitHub for the commit of its link. The report of that commit may
be in the cache, or being written for someone else. Only otherwise does it take
one of the places for an analysis.

Whether that commit belongs to the repository is not in the cached report: a link
to a branch and a link to a commit share it. It is added to each answer.

The limits and the cache are per process, so run a single uvicorn worker.
"""

import asyncio
import logging
import math
import os
import threading
import time
from functools import partial

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app import timing
from app.cache import ReportCache
from app.fetch import FetchError, Target, check_commit, names_commit, resolve_link
from app.schemas import CommitOrigin
from app.visitors import Window, address_of
from app.worker import (
    Limits,
    Outcome,
    analyze_link,
    failure,
    fetch_failure,
    internal_failure,
    run_isolated,
)

# Room for the download (60 s) and the two AI steps (90 s each) of one analysis,
# with 30 s left for the rules.
LIMITS = Limits(
    seconds=float(os.environ.get("ANALYSIS_SECONDS") or 270),
    cpu_seconds=int(os.environ.get("ANALYSIS_CPU_SECONDS") or 60),
    memory_mb=int(os.environ.get("ANALYSIS_MEMORY_MB") or 200),
)
MAX_ANALYSES = int(os.environ.get("MAX_ANALYSES") or 2)  # at the same time
MAX_WAITING = 6  # analyses that may wait for a place
QUEUE_SECONDS = 20.0  # the longest wait for one
MAX_BODY_BYTES = 8 * 1024  # a link is at most 2000 characters
BUSY_RETRY_SECONDS = 30
# Per visitor, which can be a whole office or school behind one address.
WINDOW_SECONDS = 600
VISITOR_REQUESTS = int(os.environ.get("VISITOR_REQUESTS") or 120)  # any answer
VISITOR_ANALYSES = int(os.environ.get("VISITOR_ANALYSES") or 20)  # new reports
# A commit can be merged later, so what was found is asked again after a while.
ORIGIN_SECONDS = 600
MAX_ORIGINS = 1000
LOCAL_ORIGINS = (  # the Vite servers of the frontend
    "http://localhost:5173",
    "http://localhost:4401",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:4401",
)
JOB = analyze_link

_slots = threading.BoundedSemaphore(MAX_ANALYSES)
_waiting = 0
_waiting_lock = threading.Lock()
# Only the event loop touches these, so they need no lock.
_cache = ReportCache()
_running: dict[tuple[str, ...], asyncio.Task[Outcome]] = {}
_origins: dict[tuple[str, ...], tuple[CommitOrigin, float]] = {}  # and until when
_requests = Window(VISITOR_REQUESTS, WINDOW_SECONDS)
_analyses = Window(VISITOR_ANALYSES, WINDOW_SECONDS)
_github: httpx.Client | None = None
_log = logging.getLogger("uvicorn.error")


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    link: str


def _response(outcome: Outcome, headers: dict[str, str] | None = None) -> Response:
    return Response(outcome.body, outcome.status, headers, media_type="application/json")


def _bad_request(status: int, message: str) -> Response:
    return _response(failure(status, "invalid_link", message))


def _too_many(seconds: int) -> Response:
    minutes = math.ceil(seconds / 60)
    wait = "a minute" if minutes == 1 else f"{minutes} minutes"
    message = f"Many skills were checked from your network. Try again in about {wait}."
    return _response(failure(429, "rate_limited", message), {"Retry-After": str(seconds)})


async def _read_link(request: Request) -> str | Response:
    """The link of the body, or the error to answer."""
    # Only JSON: a browser sends it to another site only after CORS allows it.
    media_type = request.headers.get("content-type", "").partition(";")[0]
    if media_type.strip().lower() != "application/json":
        return _bad_request(415, "Send the link as JSON.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return _bad_request(413, "The request is too long.")
    try:
        return _Request.model_validate_json(bytes(body)).link
    except ValidationError:  # its message repeats what was sent
        return _bad_request(400, 'Send the link as {"link": "https://github.com/..."}.')


def _client() -> httpx.Client:
    """One connection to GitHub serves every request."""
    global _github
    if _github is None:
        _github = httpx.Client()
    return _github


def RESOLVE(link: str) -> Target:
    """The commit of a link."""
    return resolve_link(link, client=_client())


def CHECK(target: Target) -> CommitOrigin:
    """Whether that commit is one of the repository."""
    return check_commit(target, client=_client())


def _find(link: str) -> Target | Outcome:
    try:
        return RESOLVE(link)
    except FetchError as error:
        return fetch_failure(error)
    except Exception as error:  # its message could hold anything: only the type
        return internal_failure(type(error).__name__)


async def _origin_of(target: Target) -> CommitOrigin:
    """Never an error: a check that fails must not cost anyone the report."""
    if not names_commit(target):
        return CommitOrigin.REPOSITORY
    key = (target.owner.lower(), target.repo, target.commit)
    known = _origins.get(key)
    if known and time.monotonic() < known[1]:
        return known[0]
    try:
        origin = await run_in_threadpool(CHECK, target)
    except Exception as error:  # its message could hold anything: only the type
        _log.warning("commit check: %s", type(error).__name__)
        return CommitOrigin.UNKNOWN
    if origin == CommitOrigin.UNKNOWN:
        _log.warning("commit check: GitHub did not give a usable answer")
        return origin
    _origins.pop(key, None)
    _origins[key] = (origin, time.monotonic() + ORIGIN_SECONDS)
    if len(_origins) > MAX_ORIGINS:
        del _origins[next(iter(_origins))]
    return origin


_NO_ORIGIN = b'"commit_origin":null}}'  # how every report ends (app.schemas.Source)


async def _report(body: bytes, target: Target) -> Response:
    """The report, for the link of this request."""
    if body.endswith(_NO_ORIGIN):
        origin = await _origin_of(target)
        body = body.removesuffix(_NO_ORIGIN) + b'"commit_origin":"%s"}}' % origin.encode()
    return _response(Outcome(200, body))


def _wait_for_slot() -> bool:
    """Take a place, waiting a little if there are not too many in line."""
    global _waiting
    if _slots.acquire(blocking=False):
        return True
    with _waiting_lock:
        if _waiting >= MAX_WAITING:
            return False
        _waiting += 1
    try:
        return _slots.acquire(timeout=QUEUE_SECONDS)
    finally:
        with _waiting_lock:
            _waiting -= 1


def _analyze(link: str, target: Target) -> Outcome:
    """One analysis. The place is taken and freed in this thread, whatever happens."""
    started = time.monotonic()
    if not _wait_for_slot():
        return failure(
            503, "rate_limited", "Too many skills are being analyzed. Try again in a moment."
        )
    queued = ("queue", time.monotonic() - started)
    try:
        outcome = run_isolated(partial(JOB, target=target), link, LIMITS)
    except Exception as error:  # no process could be started, for example
        outcome = internal_failure(type(error).__name__)
    finally:
        _slots.release()
    total = ("total", time.monotonic() - started)
    _log.info(
        "analyze %s: %s", outcome.status, timing.describe((queued, *outcome.steps, total))
    )
    if outcome.note:
        _log.warning("analyze %s: %s", outcome.status, outcome.note)
    return outcome


def _finished(key: tuple[str, ...], task: asyncio.Task[Outcome]) -> None:
    del _running[key]
    if not task.cancelled() and task.exception() is None and task.result().cacheable:
        _cache.put(key, task.result().body)


async def analyze(request: Request) -> Response:
    link = await _read_link(request)
    if isinstance(link, Response):
        return link
    visitor = address_of(request)
    if seconds := _requests.take(visitor):
        return _too_many(seconds)
    started = time.monotonic()
    target = await run_in_threadpool(_find, link)  # other requests go on
    if isinstance(target, Outcome):
        _log.warning("analyze %s: %s", target.status, target.note)
        return _response(target)
    github = time.monotonic() - started
    # GitHub does not tell owners apart by case. The folder, it does.
    key = (target.owner.lower(), target.repo, target.subpath, target.commit)
    report = _cache.get(key)
    if report is not None:
        _log.info("analyze 200: from the cache, commit %.1fs", github)
        return await _report(report, target)
    task = _running.get(key)
    mine = task is None
    if mine:
        if seconds := _analyses.take(visitor):
            return _too_many(seconds)
        task = asyncio.create_task(run_in_threadpool(_analyze, link, target))
        _running[key] = task
        task.add_done_callback(partial(_finished, key))
    # Shielded: if this visitor leaves, the others still get the report.
    outcome = await asyncio.shield(task)
    _log.info(
        "analyze %s: %s, commit %.1fs", outcome.status, "new" if mine else "shared", github
    )
    if outcome.status == 200:
        return await _report(outcome.body, target)
    if outcome.status != 503:
        return _response(outcome)
    if mine:
        _analyses.give_back(visitor)  # it did not run
    return _response(outcome, {"Retry-After": str(BUSY_RETRY_SECONDS)})


async def health() -> dict[str, str]:
    return {"status": "ok"}


async def _http_error(request: Request, error: HTTPException) -> Response:
    kind = "not_found" if error.status_code == 404 else "failed"
    return _response(failure(error.status_code, kind, str(error.detail)), error.headers)


def _without_address(record: logging.LogRecord) -> bool:
    """Take the address of the caller out of a line of uvicorn's access log."""
    if isinstance(record.args, tuple) and len(record.args) == 5:
        record.args = ("-", *record.args[1:])
    return True


def create_app() -> FastAPI:
    app = FastAPI(title="SkillGap")
    # Render makes uvicorn believe X-Forwarded-For, which would put visitors in the log.
    logging.getLogger("uvicorn.access").addFilter(_without_address)
    origins = os.environ.get("CORS_ORIGINS", "").split(",")
    origins = [origin.strip().rstrip("/") for origin in origins if origin.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or list(LOCAL_ORIGINS),
        allow_credentials=False,  # there are no cookies, and "*" must never have them
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        expose_headers=["Retry-After"],
    )
    app.add_exception_handler(HTTPException, _http_error)
    app.add_api_route("/analyze", analyze, methods=["POST"])
    app.add_api_route("/health", health, methods=["GET"])
    return app


app = create_app()
