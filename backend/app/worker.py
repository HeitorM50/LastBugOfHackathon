"""One analysis, run in its own process so that it can really be stopped.

A hostile repository can keep the extractors busy for minutes, or make them ask
for more memory than the whole server has. A thread cannot be stopped, so each
analysis gets a child process with a limit of time, of CPU and of memory.
"""

import json
import multiprocessing
import os
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from app import ai, timing
from app.cli import _name as skill_name  # the same as on the command line
from app.cli import _source as skill_source
from app.fetch import (
    DownloadError,
    FetchError,
    InvalidLinkError,
    LimitExceededError,
    NotFoundError,
    RateLimitError,
    Target,
    fetch_skill,
)
from app.pipeline import analyze_files
from app.schemas import AnalyzeResponse

try:
    import resource
except ImportError:  # Windows: only the time limit holds there
    resource = None

MAX_RESPONSE_BYTES = 5 * 1024 * 1024
_THREAD_STACK = 1024 * 1024  # the download threads would count 8 MB each

# The first class that matches wins, so subclasses come before their parents.
_FETCH_ERRORS = (
    (InvalidLinkError, 400, "invalid_link"),
    (NotFoundError, 404, "not_found"),
    (LimitExceededError, 413, "too_large"),
    (RateLimitError, 429, "rate_limited"),
    (DownloadError, 502, "network"),
)

# Fork from a small server process: the web server has threads, and forking it
# directly is not safe. Windows only has "spawn".
_METHOD = "forkserver" if "forkserver" in multiprocessing.get_all_start_methods() else "spawn"
_CONTEXT = multiprocessing.get_context(_METHOD)
if _METHOD == "forkserver":
    _CONTEXT.set_forkserver_preload(["app.worker"])


@dataclass(frozen=True)
class Limits:
    seconds: float  # wall clock, download and AI included
    cpu_seconds: int
    memory_mb: int


@dataclass(frozen=True)
class Outcome:
    """What to answer: the HTTP status and the JSON body."""

    status: int
    body: bytes
    note: str = ""  # for the server's log: safe, no file content and no key
    cacheable: bool = False  # a full report, which the same commit would give again
    steps: tuple[tuple[str, float], ...] = ()  # where the time went (app.timing)


def failure(status: int, kind: str, message: str, note: str = "") -> Outcome:
    body = json.dumps({"error": {"kind": kind, "message": message}}).encode()
    return Outcome(status, body, note or kind)


def internal_failure(note: str) -> Outcome:
    return failure(500, "failed", "Something went wrong on our side. Try again.", note)


def _too_large(note: str) -> Outcome:
    return failure(413, "too_large", "This skill is too heavy to be analyzed.", note)


def fetch_failure(error: FetchError) -> Outcome:
    for kind_of_error, status, kind in _FETCH_ERRORS:
        if isinstance(error, kind_of_error):
            return failure(status, kind, str(error), f"{kind}: {error}")  # safe to log
    return internal_failure(type(error).__name__)


def analyze_link(link: str, target: Target | None = None) -> Outcome:
    """Download and analyze one skill. Every error becomes an Outcome.

    With `target`, the commit that the server already asked GitHub for is read.
    """
    try:
        with timing.step("download"):
            skill = fetch_skill(link, target=target)
        # Every skipped entry is a file nobody read, whatever the reason.
        result = analyze_files(skill.files, [entry.path for entry in skill.skipped])
        response = AnalyzeResponse(
            skill=skill_name(skill),
            promise=result.promise,
            verdict=result.verdict,
            actions=result.actions,
            unchecked_files=result.unchecked_files,
            ai_ran=result.ai_ran,
            source=skill_source(skill),
        )
        body = response.model_dump_json().encode()
    except FetchError as error:
        return fetch_failure(error)
    except ai.SkillFileError as error:  # the link is not the folder of one skill
        return failure(422, "invalid_link", str(error))
    except MemoryError:
        return _too_large("out of memory")
    except Exception as error:  # its message could hold anything: only the type
        return internal_failure(type(error).__name__)
    if len(body) > MAX_RESPONSE_BYTES:
        return _too_large("the report is too long")
    if not result.ai_ran:
        return Outcome(200, body, f"AI did not run: {result.problem}")
    # A download that failed may work the next time.
    complete = all(entry.reason != "download failed" for entry in skill.skipped)
    return Outcome(200, body, cacheable=complete)


def run_isolated(job: Callable[[str], Outcome], link: str, limits: Limits) -> Outcome:
    """Run `job(link)` in a child process, and kill it if it passes a limit."""
    receiver, sender = _CONTEXT.Pipe(duplex=False)
    # Which models are out of requests (app.ai) must outlive the child, or every
    # analysis would ask all of them again.
    state = (dict(ai._resting), dict(ai._spent))
    process = _CONTEXT.Process(
        target=_child,
        args=(job, link, limits, state, sender, time.monotonic()),
        daemon=True,
    )
    try:
        process.start()
        sender.close()  # so that the death of the child ends the wait
        if not receiver.poll(limits.seconds):
            return failure(
                504, "failed", "The analysis took too long and was stopped.", "time limit"
            )
        try:
            outcome, resting, spent = receiver.recv()
        except (EOFError, OSError):
            process.join(5)
            return _died(process.exitcode)
        for kept, new in ((ai._resting, resting), (ai._spent, spent)):
            for model, until in new.items():
                kept[model] = max(until, kept.get(model, until))
        return outcome
    finally:
        sender.close()
        receiver.close()
        if process.pid is not None:
            process.join(1)  # let a finished child leave by itself
            if process.is_alive():
                process.kill()
                process.join()


def _died(exitcode: int | None) -> Outcome:
    """The child ended without an answer."""
    # Out of CPU time, or killed by the system for its memory.
    heavy = {-getattr(signal, name) for name in ("SIGXCPU", "SIGKILL") if hasattr(signal, name)}
    note = f"the worker ended with code {exitcode}"
    return _too_large(note) if exitcode in heavy else internal_failure(note)


def _child(job, link, limits, state, sender, started) -> None:
    # The clock of the whole system, so it can be compared between processes.
    timing.add("process start", time.monotonic() - started)
    ai._resting.update(state[0])
    ai._spent.update(state[1])
    try:
        _restrict(limits)
        outcome = job(link)
    except MemoryError:
        outcome = _too_large("out of memory")
    except BaseException as error:  # no traceback: it could hold the key
        outcome = internal_failure(type(error).__name__)
    outcome = replace(outcome, steps=timing.take())
    sender.send((outcome, ai._resting, ai._spent))


def _restrict(limits: Limits) -> None:
    threading.stack_size(_THREAD_STACK)
    if resource is None:
        return
    os.nice(5)  # the web server goes first on a shared CPU
    try:  # Linux: if memory runs out, this process is the one to kill
        with open("/proc/self/oom_score_adj", "w") as file:
            file.write("1000")
    except OSError:
        pass
    memory = limits.memory_mb * 1024 * 1024
    for name, soft, hard in (
        ("RLIMIT_CORE", 0, 0),  # a core dump would hold the key
        ("RLIMIT_CPU", limits.cpu_seconds, limits.cpu_seconds + 5),
        ("RLIMIT_DATA", memory, memory),
    ):
        try:
            resource.setrlimit(getattr(resource, name), (soft, hard))
        except (ValueError, OSError):  # already lower, or not supported
            pass
