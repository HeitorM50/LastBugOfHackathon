"""Where the time of one analysis goes, for the server's log.

Only names of steps, names of models and seconds: never a link, a file or a key.
The steps are collected in the worker process, which runs one analysis.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager

_steps: list[tuple[str, float]] = []


def add(name: str, seconds: float) -> None:
    _steps.append((name, seconds))


@contextmanager
def step(name: str) -> Iterator[None]:
    started = time.monotonic()
    try:
        yield
    finally:
        add(name, time.monotonic() - started)


def take() -> tuple[tuple[str, float], ...]:
    """The steps so far, which are then forgotten."""
    found = tuple(_steps)
    _steps.clear()
    return found


def describe(steps: tuple[tuple[str, float], ...]) -> str:
    return ", ".join(f"{name} {seconds:.1f}s" for name, seconds in steps)
