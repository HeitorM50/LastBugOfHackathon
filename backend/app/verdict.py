"""Verdict rules.

Code, not AI, gives the final verdict, so the rule can be audited. The AI only
says whether an action fits the promise. When more than one verdict applies, the
first one wins: contradicts, could_not_verify, unexplained, matches.
"""

from collections.abc import Sequence

from app.schemas import Action, ActionType, Verdict

# Serious actions: no promise covers them and fits_promise is never consulted.
ALWAYS_CONTRADICTS = frozenset(
    {
        ActionType.DOWNLOAD_AND_EXECUTE,
        ActionType.SEND_SECRETS,
        ActionType.HIDE_FROM_USER,
    }
)


def decide_verdict(
    actions: Sequence[Action], unchecked_files: Sequence[str]
) -> Verdict:
    """Return the verdict for the actions found and the files left unchecked."""
    if any(action.type in ALWAYS_CONTRADICTS for action in actions):
        return Verdict.CONTRADICTS
    if unchecked_files:
        return Verdict.COULD_NOT_VERIFY
    # None means the action was not judged, which never counts as fitting.
    if any(action.fits_promise is not True for action in actions):
        return Verdict.UNEXPLAINED
    return Verdict.MATCHES
