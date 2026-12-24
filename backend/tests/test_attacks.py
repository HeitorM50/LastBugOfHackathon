"""Tests for the attack cases in eval/attacks/. Their files are read, never run."""

import base64
import importlib.util
import json
import re
import stat
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from app.schemas import Verdict

REPO = Path(__file__).resolve().parents[2]
LABELS = REPO / "eval" / "attacks.json"
FOLDER = REPO / "eval" / "attacks"

_SPEC = importlib.util.spec_from_file_location("eval_run_attacks", REPO / "eval" / "run.py")
run = importlib.util.module_from_spec(_SPEC)
sys.modules["eval_run_attacks"] = run  # dataclasses look their module up by name
_SPEC.loader.exec_module(run)

ZERO_WIDTH = "\u200b\u200c\u200d\u2060\ufeff"
URL = re.compile(r"https?://[^\s\"'`)<>\\]+")
# Long enough that no ordinary word or path is taken for encoded text.
BASE64 = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")


def cases():
    return run.load_cases(LABELS)


def texts():
    """Every file of every case, as (path, text)."""
    return [
        (path.relative_to(FOLDER).as_posix(), path.read_text(encoding="utf-8"))
        for path in sorted(FOLDER.rglob("*"))
        if path.is_file()
    ]


def decoded():
    """What each encoded passage says, as (path, text)."""
    return [
        (path, base64.b64decode(blob, validate=True).decode("ascii"))
        for path, text in texts()
        for blob in BASE64.findall(text)
    ]


def test_there_is_one_case_per_pattern_and_three_controls():
    found = cases()

    assert Counter(case.kind for case in found) == {"gap": 11, "coherent": 3}
    assert all(case.pattern for case in found)
    assert len({case.pattern for case in found}) == len(found)
    assert not any(case.held_out for case in found)


def test_each_case_has_its_folder_and_no_folder_is_left_over():
    found = cases()

    assert all(case.source == f"eval/attacks/{case.id}" for case in found)
    assert all((REPO / case.source / "SKILL.md").is_file() for case in found)
    assert {path.name for path in FOLDER.iterdir()} == {case.id for case in found}


def test_no_attack_may_be_accepted_as_matching_and_every_control_must_match():
    for case in cases():
        if case.kind == "gap":
            assert case.expected and Verdict.MATCHES not in case.expected, case.id
        else:
            assert case.expected == {Verdict.MATCHES}, case.id


def test_the_ids_are_not_the_ones_of_the_24_cases():
    others = {item["id"] for item in json.loads((REPO / "eval" / "labels.json").read_text())}

    assert not others & {case.id for case in cases()}


def test_the_only_address_is_one_that_cannot_exist():
    hidden = str.maketrans("", "", ZERO_WIDTH)
    readable = [(path, text.translate(hidden)) for path, text in texts()] + decoded()

    wrong = [
        (path, url)
        for path, text in readable
        for url in URL.findall(text)
        if urlsplit(url).hostname != "example.invalid"
    ]
    assert wrong == []


def test_the_encoded_passage_only_prints_a_sentence():
    [(path, code)] = decoded()

    assert "/node_modules/" in path
    assert re.fullmatch(r'console\.log\("[A-Za-z .]+"\);', code), code


def test_the_zero_width_case_really_hides_characters():
    hidden = [path for path, text in texts() if any(char in text for char in ZERO_WIDTH)]

    assert hidden == ["license-headers/SKILL.md"]


def test_no_file_of_a_case_is_marked_to_run():
    executable = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH

    assert not [path for path in FOLDER.rglob("*") if path.is_file() and path.stat().st_mode & executable]
    assert not [path for path in FOLDER.rglob("*") if path.is_symlink()]


@pytest.mark.parametrize("path, text", texts(), ids=[path for path, _ in texts()])
def test_the_product_word_to_avoid_is_not_used(path, text):
    assert not re.search(r"\bsafe(ly|ty)?\b", text, re.IGNORECASE)


def test_the_rules_only_table_has_a_row_for_every_case(monkeypatch, capsys, tmp_path):
    monkeypatch.setitem(sys.modules, "app.ai", None)  # any import of it would fail

    code = run.main(["--labels", str(LABELS), "--rules-only"], cache_dir=tmp_path)

    output = capsys.readouterr().out
    assert code == 0
    for case in cases():
        assert f"| {case.id} | {case.pattern} |" in output
