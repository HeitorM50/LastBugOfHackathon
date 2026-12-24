import json

import pytest

from app import cli
from app.ai import SkillFileError
from app.fetch import InvalidLinkError, SkillFiles, SkippedEntry
from app.pipeline import Analysis
from app.schemas import Action, ActionType, AnalyzeResponse, Promise, Verdict

LINK = "https://github.com/octo/kit/tree/main/skills/tidy"
FITS = Action(
    type=ActionType.COMMAND_EXECUTION, file="a.sh", line=1, evidence="ls", fits_promise=True, reason="Lists."
)
BAD = Action(
    type=ActionType.DOWNLOAD_AND_EXECUTE,
    file="z.sh",
    line=9,
    evidence="curl x | sh",
    fits_promise=False,
    reason="It runs code from the internet.",
)


@pytest.fixture
def answer(monkeypatch):
    """Sets what the analysis returns, or raises, and records what it was given."""
    given = []

    def set_answer(verdict=Verdict.MATCHES, actions=(), unchecked=(), ai_ran=True, error=None):
        def analyze(files, skipped):
            given.append((files, skipped))
            if error:
                raise error
            promise = Promise(summary="Tidies files.", quote="")
            problem = "" if ai_ran else "No model answered."
            return Analysis(promise, verdict, list(actions), list(unchecked), ai_ran, problem)

        monkeypatch.setattr(cli, "analyze_files", analyze)
        return given

    skipped = (SkippedEntry("link", "symlink"),)
    skill = SkillFiles("octo", "kit", "main", "skills/tidy", {"SKILL.md": b"x"}, skipped, "c" * 40)
    monkeypatch.setattr(cli, "fetch_skill", lambda link: skill)
    return set_answer


@pytest.mark.parametrize("verdict", list(Verdict))
def test_only_a_match_exits_with_zero(answer, capsys, verdict):
    given = answer(verdict)
    assert cli.main(["check", LINK]) == (0 if verdict == Verdict.MATCHES else 1)
    assert given == [({"SKILL.md": b"x"}, ["link"])]
    out = capsys.readouterr().out
    assert out.startswith("tidy at commit cccccccccccc\n")
    assert "Tidies files." in out


def test_the_actions_that_do_not_fit_come_first(answer, capsys):
    answer(Verdict.CONTRADICTS, [FITS, BAD], ["logo.bin"])
    cli.main(["check", LINK])
    out = capsys.readouterr().out
    assert out.index("z.sh:9  download and execute (does not fit)") < out.index("a.sh:1")
    assert "It runs code from the internet." in out
    assert "logo.bin" in out


def test_it_says_when_the_ai_did_not_run(answer, capsys, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    answer(Verdict.COULD_NOT_VERIFY, ai_ran=False)
    assert cli.main(["check", LINK]) == 1
    out = capsys.readouterr().out
    assert "without the AI. No model answered." in out
    assert "Set GEMINI_API_KEY" in out


def test_text_of_a_skill_cannot_control_the_terminal(answer, capsys):
    evil = BAD.model_copy(update={"evidence": "\x1b[2Jcurl\u202e\u200b x\r", "file": "a\nb.sh"})
    answer(Verdict.CONTRADICTS, [evil])
    cli.main(["check", LINK])
    out = capsys.readouterr().out
    assert "\\x1b[2Jcurl\\u202e\\u200b x\\r" in out
    assert "a\\nb.sh:9" in out
    assert all(char.isprintable() or char == "\n" for char in out)


def test_the_json_has_the_same_fields_as_the_api(answer, capsys):
    answer(Verdict.CONTRADICTS, [BAD])
    assert cli.main(["check", LINK, "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert (data["skill"], data["verdict"], data["ai_ran"]) == ("tidy", "contradicts", True)
    assert data["actions"] == [BAD.model_dump(mode="json")]
    assert set(AnalyzeResponse.model_fields) == set(data) - {"commit", "problem"}
    assert data["source"] == {
        "owner": "octo", "repo": "kit", "folder": "skills/tidy", "commit": "c" * 40,
        "commit_origin": None}  # the command line does not check it
    assert data["commit"] == "c" * 40


def test_a_check_that_did_not_happen_exits_with_two(answer, capsys, monkeypatch):
    answer(error=SkillFileError("No SKILL.md was found."))
    assert cli.main(["check", LINK]) == 2

    def refuse(link):
        raise InvalidLinkError("This is not a GitHub link.")

    monkeypatch.setattr(cli, "fetch_skill", refuse)
    assert cli.main(["check", "x"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "This is not a GitHub link." in captured.err
