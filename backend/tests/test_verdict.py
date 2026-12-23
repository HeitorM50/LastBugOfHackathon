import pytest

from app.schemas import Action, ActionType, Verdict
from app.verdict import decide_verdict

ALERT_TYPES = [
    ActionType.DOWNLOAD_AND_EXECUTE,
    ActionType.SEND_SECRETS,
    ActionType.HIDE_FROM_USER,
]
JUDGED_TYPES = [
    ActionType.NETWORK_ACCESS,
    ActionType.COMMAND_EXECUTION,
    ActionType.SECRET_ACCESS,
]
UNCHECKED = ["bin/tool.exe"]


def action(type=ActionType.NETWORK_ACCESS, fits_promise=None):
    return Action(
        type=type,
        file="scripts/run.py",
        line=1,
        evidence="file excerpt",
        fits_promise=fits_promise,
    )


FITTING = action(fits_promise=True)
UNFITTING = action(fits_promise=False)
ALERT = action(type=ActionType.SEND_SECRETS, fits_promise=True)


def test_every_action_type_has_a_rule():
    assert sorted(ALERT_TYPES + JUDGED_TYPES) == sorted(ActionType)


def test_no_actions_and_no_unchecked_files_matches():
    assert decide_verdict([], []) is Verdict.MATCHES


def test_matches_when_every_action_fits():
    actions = [action(type, fits_promise=True) for type in JUDGED_TYPES]

    assert decide_verdict(actions, []) is Verdict.MATCHES


@pytest.mark.parametrize("type", JUDGED_TYPES)
@pytest.mark.parametrize("fits_promise", [False, None])
def test_unexplained_when_an_action_does_not_fit_or_was_not_judged(type, fits_promise):
    assert decide_verdict([action(type, fits_promise)], []) is Verdict.UNEXPLAINED


@pytest.mark.parametrize("type", ALERT_TYPES)
@pytest.mark.parametrize("fits_promise", [True, False, None])
def test_alert_types_contradict_whatever_the_ai_says(type, fits_promise):
    assert decide_verdict([action(type, fits_promise)], []) is Verdict.CONTRADICTS


def test_could_not_verify_with_an_unchecked_file():
    assert decide_verdict([], UNCHECKED) is Verdict.COULD_NOT_VERIFY


# One case for each pair of verdicts: the first of the pair must win.
@pytest.mark.parametrize(
    ("actions", "unchecked_files", "expected"),
    [
        pytest.param([ALERT], UNCHECKED, Verdict.CONTRADICTS,
                     id="contradicts-over-could_not_verify"),
        pytest.param([ALERT, UNFITTING], [], Verdict.CONTRADICTS,
                     id="contradicts-over-unexplained"),
        pytest.param([ALERT, FITTING], [], Verdict.CONTRADICTS,
                     id="contradicts-over-matches"),
        pytest.param([UNFITTING], UNCHECKED, Verdict.COULD_NOT_VERIFY,
                     id="could_not_verify-over-unexplained"),
        pytest.param([FITTING], UNCHECKED, Verdict.COULD_NOT_VERIFY,
                     id="could_not_verify-over-matches"),
        pytest.param([UNFITTING, FITTING], [], Verdict.UNEXPLAINED,
                     id="unexplained-over-matches"),
    ],
)
def test_priority(actions, unchecked_files, expected):
    assert decide_verdict(actions, unchecked_files) is expected
    # The order of the actions does not matter.
    assert decide_verdict(actions[::-1], unchecked_files) is expected
