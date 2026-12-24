import json

import pytest
from pydantic import ValidationError

from app.schemas import Action, ActionType, AnalyzeResponse, Verdict

# The reference JSON from issue #1, with the version from issue #42.
EXAMPLE = {
    "skill": "markdown-kit",
    "promise": {"summary": "Formats Markdown files", "quote": "Format and tidy Markdown"},
    "verdict": "contradicts",
    "actions": [
        {
            "type": "download_and_execute",
            "file": "scripts/doctor.mjs",
            "line": 8,
            "evidence": "file excerpt",
            "fits_promise": False,
            "reason": "Formatting text does not require running programs",
        }
    ],
    "unchecked_files": [],
    "ai_ran": True,
    "source": {
        "owner": "octo",
        "repo": "kit",
        "folder": "skills/markdown-kit",
        "commit": "c" * 40,
        "commit_origin": "repository",
    },
}


def example():
    """A fresh copy of the example that a test can change."""
    return json.loads(json.dumps(EXAMPLE))


def test_issue_example_validates():
    response = AnalyzeResponse.model_validate(EXAMPLE)

    assert response.verdict is Verdict.CONTRADICTS
    assert response.actions[0].type is ActionType.DOWNLOAD_AND_EXECUTE


def test_round_trip_keeps_the_json_shape():
    response = AnalyzeResponse.model_validate_json(json.dumps(EXAMPLE))
    dumped = response.model_dump_json()

    assert json.loads(dumped) == EXAMPLE
    assert AnalyzeResponse.model_validate_json(dumped) == response


def test_identifiers():
    assert [v.value for v in Verdict] == [
        "matches",
        "unexplained",
        "contradicts",
        "could_not_verify",
    ]
    assert [t.value for t in ActionType] == [
        "network_access",
        "command_execution",
        "secret_access",
        "download_and_execute",
        "send_secrets",
        "hide_from_user",
    ]


def test_unknown_verdict_is_rejected():
    data = example()
    data["verdict"] = "safe"

    with pytest.raises(ValidationError, match="verdict"):
        AnalyzeResponse.model_validate(data)


def test_unknown_action_type_is_rejected():
    data = example()
    data["actions"][0]["type"] = "file_deletion"

    with pytest.raises(ValidationError, match="type"):
        AnalyzeResponse.model_validate(data)


def test_unknown_field_is_rejected():
    data = example()
    data["actions"][0]["fit_promise"] = True

    with pytest.raises(ValidationError, match="fit_promise"):
        AnalyzeResponse.model_validate(data)


def test_line_starts_at_one():
    data = example()
    data["actions"][0]["line"] = 0

    with pytest.raises(ValidationError, match="line"):
        AnalyzeResponse.model_validate(data)


def test_ai_ran_is_required():
    data = example()
    del data["ai_ran"]

    with pytest.raises(ValidationError, match="ai_ran"):
        AnalyzeResponse.model_validate(data)


def test_the_origin_of_the_commit_can_be_missing_but_not_invented():
    data = example()
    del data["source"]["commit_origin"]
    assert AnalyzeResponse.model_validate(data).source.commit_origin is None

    data["source"]["commit_origin"] = "fork"
    with pytest.raises(ValidationError, match="commit_origin"):
        AnalyzeResponse.model_validate(data)


@pytest.mark.parametrize("commit", ["", "main", "c" * 39, "C" * 40, "c" * 40 + "\n"])
def test_the_version_is_a_full_commit(commit):
    data = example()
    data["source"]["commit"] = commit

    with pytest.raises(ValidationError, match="commit"):
        AnalyzeResponse.model_validate(data)


def test_unjudged_action_keeps_the_keys_as_null():
    action = Action(
        type=ActionType.NETWORK_ACCESS,
        file="scripts/fetch.py",
        line=3,
        evidence="urlopen(url)",
    )

    dumped = action.model_dump(mode="json")

    assert dumped.keys() == EXAMPLE["actions"][0].keys()
    assert dumped["fits_promise"] is None
    assert dumped["reason"] is None
