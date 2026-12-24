"""Contract between the parts: the JSON returned by POST /analyze."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Verdict(StrEnum):
    MATCHES = "matches"
    UNEXPLAINED = "unexplained"
    CONTRADICTS = "contradicts"
    COULD_NOT_VERIFY = "could_not_verify"


class ActionType(StrEnum):
    NETWORK_ACCESS = "network_access"
    COMMAND_EXECUTION = "command_execution"
    SECRET_ACCESS = "secret_access"
    DOWNLOAD_AND_EXECUTE = "download_and_execute"
    SEND_SECRETS = "send_secrets"
    HIDE_FROM_USER = "hide_from_user"


class ContractModel(BaseModel):
    # A misspelled or extra field is an error, not silently dropped.
    model_config = ConfigDict(extra="forbid")


class Promise(ContractModel):
    summary: str
    quote: str


class Action(ContractModel):
    type: ActionType
    file: str
    line: int = Field(ge=1)  # 1-based
    evidence: str
    # Filled in by the AI step after extraction; null until the action is judged.
    fits_promise: bool | None = None
    reason: str | None = None


class CommitOrigin(StrEnum):
    """Whether the checked commit belongs to the repository that the link names.
    GitHub also serves commits of forks and pull requests at its address."""

    # The link names a branch or a tag, or the commit was found in the repository.
    REPOSITORY = "repository"
    # Not in the default branch, and not the latest commit of a branch or tag. It can
    # still be an older commit of another branch: this does not prove a fork.
    NOT_FOUND = "not_found"
    UNKNOWN = "unknown"  # the check failed


class Source(ContractModel):
    """Which version was checked. The link of the request can name a branch, which
    moves, and a branch name can contain "/": this is what the link meant."""

    owner: str
    repo: str
    folder: str  # "" for the whole repository
    commit: str = Field(pattern="^[0-9a-f]{40}$")
    # Must stay the last field: app.main fills it in for each request, because it
    # depends on the link and on the day, and the rest of a report does not.
    # POST /analyze always sends a value. null: nobody checked, as in the CLI.
    commit_origin: CommitOrigin | None = None


class AnalyzeResponse(ContractModel):
    skill: str
    promise: Promise
    verdict: Verdict
    actions: list[Action]
    unchecked_files: list[str]  # file paths
    # True only when the AI read the promise and judged every action. False: only the
    # rules ran, so no action is judged and the promise can be empty.
    ai_ran: bool
    source: Source
