"""FastAPI entry point: POST /analyze and GET /health.

    uvicorn app.main:app

A success is the AnalyzeResponse of schemas.py. Every error has one shape:
{"error": {"kind": "...", "message": "..."}}.

The limits are per process, so run a single uvicorn worker.
"""

import logging
import os
import threading

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app.worker import Limits, Outcome, analyze_link, failure, internal_failure, run_isolated

# Room for the download (60 s) and the two AI steps (90 s each) of one analysis,
# with 30 s left for the rules.
LIMITS = Limits(
    seconds=float(os.environ.get("ANALYSIS_SECONDS") or 270),
    cpu_seconds=int(os.environ.get("ANALYSIS_CPU_SECONDS") or 60),
    memory_mb=int(os.environ.get("ANALYSIS_MEMORY_MB") or 200),
)
MAX_ANALYSES = int(os.environ.get("MAX_ANALYSES") or 2)  # at the same time
MAX_BODY_BYTES = 8 * 1024  # a link is at most 2000 characters
BUSY_RETRY_SECONDS = 30
LOCAL_ORIGINS = (  # the Vite servers of the frontend
    "http://localhost:5173",
    "http://localhost:4401",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:4401",
)
JOB = analyze_link

_slots = threading.BoundedSemaphore(MAX_ANALYSES)
_log = logging.getLogger("uvicorn.error")


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    link: str


def _response(outcome: Outcome, headers: dict[str, str] | None = None) -> Response:
    return Response(outcome.body, outcome.status, headers, media_type="application/json")


def _bad_request(status: int, message: str) -> Response:
    return _response(failure(status, "invalid_link", message))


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


def _analyze(link: str) -> Response:
    if not _slots.acquire(blocking=False):
        outcome = failure(
            503, "rate_limited", "Too many skills are being analyzed. Try again in a moment."
        )
        return _response(outcome, {"Retry-After": str(BUSY_RETRY_SECONDS)})
    try:
        outcome = run_isolated(JOB, link, LIMITS)
    except Exception as error:  # no process could be started, for example
        outcome = internal_failure(type(error).__name__)
    finally:
        _slots.release()
    if outcome.note:
        _log.warning("analyze %s: %s", outcome.status, outcome.note)
    return _response(outcome)


async def analyze(request: Request) -> Response:
    link = await _read_link(request)
    if isinstance(link, Response):
        return link
    return await run_in_threadpool(_analyze, link)  # other requests go on


async def health() -> dict[str, str]:
    return {"status": "ok"}


async def _http_error(request: Request, error: HTTPException) -> Response:
    kind = "not_found" if error.status_code == 404 else "failed"
    return _response(failure(error.status_code, kind, str(error.detail)), error.headers)


def create_app() -> FastAPI:
    app = FastAPI(title="SkillGap")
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
