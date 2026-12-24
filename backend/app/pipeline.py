"""The steps of one analysis, from the files of a skill to the verdict.

The free Gemini quota can run out, so the AI step may fail. The result then has
only what the rules found, `ai_ran` is False and the verdict is never "matches":
nobody compared the actions with the promise.
"""

import textwrap
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from app import timing
from app.ai import (
    NO_PROMISE,
    AIError,
    Judgement,
    Reading,
    SkillFileError,
    judge_actions,
    read_skill,
)
from app.extract import extract_actions, is_data
from app.extract_docs import document_actions
from app.schemas import Action, Promise, Verdict
from app.verdict import decide_verdict
from app.verify import check_quotes, find_quote

MAX_QUOTES = 300  # what is over it counts as unchecked


@dataclass(frozen=True)
class Analysis:
    promise: Promise  # empty texts when the AI did not read it
    verdict: Verdict
    actions: list[Action]  # sorted by file, line and type
    unchecked_files: list[str]
    ai_ran: bool  # False: only the rules, with no action judged
    problem: str = ""  # why the AI did not run, safe to show to the user
    models: tuple[str, ...] = ()  # the ones that answered
    quotes: int = 0  # quotes the AI gave
    discarded: int = 0  # how many of them are not in the files


def analyze_files(
    files: Mapping[str, bytes],
    skipped: Iterable[str] = (),
    *,
    read: Callable[[dict[str, bytes]], Reading] | None = None,
    judge: Callable[[Promise, list[Action], dict[str, bytes]], Judgement] | None = None,
) -> Analysis:
    """Analyze one skill. `skipped` has the paths that could not be downloaded.

    `read` and `judge` replace the calls to the AI, for example with saved answers.
    Raises SkillFileError when the files are not one skill.
    """
    read, judge = read or read_skill, judge or judge_actions
    files = dict(files)
    with timing.step("rules"):
        extraction = extract_actions(files)
        # Commands written in the text. The AI lists them differently each time, so
        # the plain ones are found here too and always judged.
        actions = _merge(extraction.actions, document_actions(files))
    unchecked = {*extraction.unchecked_files, *skipped}
    promise = Promise(summary="", quote="")
    models: list[str] = []
    quotes = discarded = 0
    try:
        reading = read(files)
        models.append(reading.model)
        unchecked.update(reading.unread)
        promise = reading.promise
        ordered, lost = _confirm(reading, files)
        quotes, discarded = len(reading.instructions), len(lost)
        # The AI saw something there that nobody could confirm.
        unchecked.update(lost)
        quotes += bool(promise.quote)
        stated = promise.quote
        described = _description(files[reading.main])
        if find_quote(files, reading.main, stated) is None:
            discarded += bool(stated)
            stated = described
            if find_quote(files, reading.main, stated) is None:
                stated = ""
                unchecked.add(reading.main)  # there is no promise to compare with
        promise = promise.model_copy(update={"quote": stated})
        # The AI sometimes finds no purpose in a SKILL.md that states one in its header.
        if promise.summary == NO_PROMISE and described:
            shown = textwrap.shorten(described, 300, placeholder=" ...")
            promise = promise.model_copy(update={"summary": shown})
        actions = _merge(actions, ordered)
        # Only words that are in SKILL.md count. The AI wrote the summary after reading
        # every file, so another file may have told it what to write.
        judgement = judge(Promise(summary=described, quote=stated), actions, files)
        actions = judgement.actions
        models.append(judgement.model)
    except SkillFileError:
        raise
    except AIError as error:
        return Analysis(
            promise,
            _without_ai(actions, sorted(unchecked)),
            actions,
            sorted(unchecked),
            False,
            str(error),
        )
    return Analysis(
        promise,
        decide_verdict(actions, sorted(unchecked)),
        actions,
        sorted(unchecked),
        True,
        models=tuple(dict.fromkeys(model for model in models if model)),
        quotes=quotes,
        discarded=discarded,
    )


def _confirm(reading: Reading, files: dict[str, bytes]) -> tuple[list[Action], list[str]]:
    """The actions of the real quotes, and the file of each quote that is nowhere."""
    actions, lost = [], []
    sources = {}
    sent = [path for path in sorted(files) if is_data(path, files[path])]
    sent = [path for path in sent if path not in reading.unread]
    items = list(dict.fromkeys(reading.instructions))
    for item in items[:MAX_QUOTES]:
        found = check_quotes([item], files, sources).actions
        if not found:
            # A real order with the wrong file number is still a real order.
            elsewhere = [(item.type, path, item.quote) for path in sent]
            found = check_quotes(elsewhere, files, sources).actions
        actions += found
        if not found:
            lost.append(item.file)
    lost += [item.file for item in items[MAX_QUOTES:]]
    return actions, lost


def _description(skill: bytes) -> str:
    """The description in the header of SKILL.md, or "" if there is none."""
    lines = skill.decode("utf-8", "replace").removeprefix("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    found: list[str] | None = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if found is not None:
            if line.strip() and not line[0].isspace():
                break
            found.append(line.strip())
        elif line.startswith("description:"):
            value = line.removeprefix("description:").strip()
            # ">" and "|", with their options, only say that the text is below.
            found = [] if value[:1] in (">", "|") else [value]
    text = " ".join(part for part in found or [] if part)
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    return text


def _merge(found: list[Action], others: list[Action]) -> list[Action]:
    """Both lists, one action per file, line and type. `found` wins over `others`."""
    merged = {(a.file, a.line, a.type.value): a for a in [*others, *found]}
    return [merged[key] for key in sorted(merged)]


def _without_ai(actions: list[Action], unchecked: list[str]) -> Verdict:
    """Serious actions need no AI. Anything else could not be verified without it."""
    if decide_verdict(actions, unchecked) == Verdict.CONTRADICTS:
        return Verdict.CONTRADICTS
    return Verdict.COULD_NOT_VERIFY
