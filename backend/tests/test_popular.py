"""Tests for eval/popular.py. Nothing is downloaded."""

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import httpx
import pytest

EVAL = Path(__file__).resolve().parents[2] / "eval"


@pytest.fixture(scope="module")
def popular():
    spec = importlib.util.spec_from_file_location("eval_popular", EVAL / "popular.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_choice_follows_the_written_rule(popular, monkeypatch):
    commit = "a" * 40
    folders = [f"skills/s{n}" for n in range(10)]
    known = f"https://github.com/o/r/tree/{'b' * 40}/skills/s3"
    case = popular.run.Case("x", known, "coherent", frozenset(), False, "")
    monkeypatch.setattr(popular, "REPOS", ("o/r",))
    monkeypatch.setattr(popular.run, "load_cases", lambda path: [case])

    def github(request):
        if request.url.path.endswith("/commits/HEAD"):
            return httpx.Response(200, json={"sha": commit})
        paths = [f"{folder}/SKILL.md" for folder in folders] + ["SKILL.md", "README.md"]
        return httpx.Response(200, json={"tree": [{"path": p, "type": "blob"} for p in paths]})

    links = popular.choose(httpx.Client(transport=httpx.MockTransport(github)))
    order = sorted(folders, key=lambda f: hashlib.sha256(f"o/r/{f}".encode()).hexdigest())
    order.remove("skills/s3")
    assert links == [f"https://github.com/o/r/tree/{commit}/{f}" for f in order[:6]]


def test_a_skill_that_could_not_run_is_not_counted_as_a_verdict(popular):
    results = [
        {"link": "a", "rules": "matches", "ai": None, "error": ""},
        {"link": "b", "rules": None, "ai": None, "error": "Too large."},
    ]
    text = popular.report(results, with_ai=False)
    assert "`matches`: 1/1" in text
    assert "Not finished: 1/2" in text


def test_every_chosen_skill_has_its_commit_and_is_not_in_the_evaluation(popular):
    links = json.loads((EVAL / "popular.json").read_text())
    known = {popular._place(case.source) for case in popular.run.load_cases(popular.run.LABELS)}
    assert len(links) == len(set(links)) >= 50
    for link in links:
        assert re.fullmatch(r"https://github\.com/[\w-]+/[\w-]+/tree/[0-9a-f]{40}/\S+", link)
        assert popular._place(link) not in known
