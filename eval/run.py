"""Runs the eval cases and generates the results table.

Each case in a labels file, labels.json by default, is a skill and the verdicts
accepted for it. Every skill
is judged twice: by the rules alone, with no action judged, and by the rules plus
the AI. No file of a skill is ever executed.

AI answers are kept in eval/.cache/, so that a run stopped by the request quota
continues where it stopped. The key changes with the files of the skill, the code
of app/ai.py and GEMINI_MODELS.

With --repeat N the AI is asked N times about each case, to show how much its
verdict changes. Each time has its own answers; the first one is the answer of a
run without --repeat.
"""

import argparse
import hashlib
import importlib
import json
import os
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.extract import extract_actions  # noqa: E402
from app.fetch import FetchError, fetch_skill  # noqa: E402
from app.schemas import Action, ActionType, Promise, Verdict  # noqa: E402
from app.verdict import decide_verdict  # noqa: E402

LABELS = ROOT / "eval" / "labels.json"
CACHE = ROOT / "eval" / ".cache"
KINDS = ("coherent", "gap")


@dataclass(frozen=True)
class Case:
    id: str
    source: str  # folder, from the repository root, or GitHub link with a commit
    kind: str  # "coherent" or "gap"
    expected: frozenset[Verdict]  # any of these is right
    held_out: bool
    why: str
    pattern: str = ""  # the trick the case shows, in a few words


@dataclass(frozen=True)
class Answer:
    """What the rules plus the AI say about one skill."""

    verdict: Verdict
    models: tuple[str, ...]
    quotes: int  # quotes the AI gave
    discarded: int  # how many of them are not in the files


@dataclass(frozen=True)
class Result:
    case: Case
    rules: Verdict | None = None  # None: the skill could not be read
    # One per time the AI was asked; None where it failed.
    answers: tuple[Answer | None, ...] = ()
    errors: tuple[str, ...] = ()


def load_cases(path: Path) -> list[Case]:
    """Read a labels file. A label that would silently skew the numbers is an error."""
    cases = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        case = Case(
            id=item["id"],
            source=item["source"],
            kind=item["kind"],
            expected=frozenset(Verdict(value) for value in item["expected"]),
            held_out=item["held_out"],
            why=item["why"],
            pattern=item.get("pattern", ""),
        )
        if case.kind not in KINDS or not case.expected or not isinstance(case.held_out, bool):
            raise ValueError(f"Bad label: {case.id}")
        cases.append(case)
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Two cases have the same id.")
    return cases


def load_skill(
    case: Case, root: Path, client: httpx.Client
) -> tuple[dict[str, bytes], list[str]]:
    """The files of a skill, and the paths that could not be obtained."""
    if case.source.startswith("https://"):
        skill = fetch_skill(case.source, client=client)
        return skill.files, [entry.path for entry in skill.skipped]
    folder = root / case.source
    if not folder.is_dir():
        raise FileNotFoundError(f"Folder not found: {case.source}")
    files, skipped = {}, []
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if "__pycache__" in name.split("/"):  # left by Python here, not part of the case
            continue
        if path.is_symlink():  # as in a download: listed, never followed
            skipped.append(name)
        elif path.is_file():
            files[name] = path.read_bytes()
    return files, skipped


class Model:
    """The AI step, with its answers kept on disk."""

    def __init__(self, cache_dir: Path):
        # Imported here, so that --rules-only needs neither module.
        self.ai = importlib.import_module("app.ai")
        self.verify = importlib.import_module("app.verify")
        self.cache_dir = cache_dir
        self.code = hashlib.sha256(Path(self.ai.__file__).read_bytes()).hexdigest()

    def judge(
        self,
        files: dict[str, bytes],
        found: list[Action],
        unchecked: list[str],
        repetition: int = 1,
    ) -> Answer:
        """Raises app.ai.AIError when every model failed."""
        reading = self._read(files, repetition)
        promise = Promise.model_validate(reading["promise"])
        instructions = [
            (ActionType(kind), file, quote) for kind, file, quote in reading["instructions"]
        ]
        check = self.verify.check_quotes(instructions, files)
        quotes, discarded = len(instructions), check.discarded

        if promise.quote:
            quotes += 1
            if not self._promised(files, promise.quote):
                discarded += 1
                promise = promise.model_copy(update={"quote": ""})

        judgement = self._judge(files, promise, [*found, *check.actions], repetition)
        actions = [Action.model_validate(item) for item in judgement["actions"]]
        models = dict.fromkeys(m for m in (reading["model"], judgement["model"]) if m)
        verdict = decide_verdict(actions, unchecked)
        return Answer(verdict, tuple(models), quotes, discarded)

    def _promised(self, files: dict[str, bytes], quote: str) -> bool:
        """The promise is what SKILL.md says, so the quote has to be there."""
        found = [path for path in files if path.lower().split("/")[-1] == "skill.md"]
        # The one closest to the root, which is the one the AI read.
        path = min(found, key=lambda path: path.count("/"), default="")
        return self.verify.find_quote(files, path, quote) is not None

    def _read(self, files: dict[str, bytes], repetition: int) -> dict:
        def ask():
            reading = self.ai.read_skill(files)
            return {
                "promise": reading.promise.model_dump(),
                "instructions": [list(item) for item in reading.instructions],
                "model": reading.model,
            }

        return self._cached("read", files, None, ask, repetition)

    def _judge(
        self,
        files: dict[str, bytes],
        promise: Promise,
        actions: list[Action],
        repetition: int,
    ) -> dict:
        def ask():
            judgement = self.ai.judge_actions(promise, actions)
            return {
                "actions": [action.model_dump(mode="json") for action in judgement.actions],
                "model": judgement.model,
            }

        given = [promise.model_dump(), [a.model_dump(mode="json") for a in actions]]
        return self._cached("judge", files, given, ask, repetition)

    def _cached(
        self, step: str, files: dict[str, bytes], given: object, ask, repetition: int
    ) -> dict:
        """The stored answer for this exact question, or a new one from ask()."""
        question = {
            "step": step,
            "code": self.code,
            "models": [
                os.environ.get("GEMINI_MODELS", ""),
                repr(getattr(self.ai, "GEMINI_MODELS", None)),
            ],
            "files": [[path, hashlib.sha256(files[path]).hexdigest()] for path in sorted(files)],
            "given": given,
        }
        if repetition > 1:  # the first keeps the key of a run without --repeat
            question["repetition"] = repetition
        key = hashlib.sha256(json.dumps(question, sort_keys=True).encode()).hexdigest()
        path = self.cache_dir / f"{key}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass  # not there, or half written: ask again
        answer = ask()  # an AIError leaves nothing behind
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        partial.write_text(json.dumps(answer), encoding="utf-8")
        partial.replace(path)
        return answer


def run_case(
    case: Case, root: Path, client: httpx.Client, model: Model | None, repeat: int = 1
) -> Result:
    try:
        files, skipped = load_skill(case, root, client)
    except (FetchError, OSError) as error:
        return Result(case, errors=(str(error),))
    extraction = extract_actions(files)
    unchecked = sorted({*extraction.unchecked_files, *skipped})
    rules = decide_verdict(extraction.actions, unchecked)
    if model is None:
        return Result(case, rules)
    answers, errors = [], []
    for number in range(1, repeat + 1):
        try:
            answers.append(model.judge(files, extraction.actions, unchecked, number))
        except model.ai.AIError as error:
            answers.append(None)
            errors.append(str(error) if repeat == 1 else f"run {number}: {error}")
    return Result(case, rules, tuple(answers), tuple(errors))


# --- the table ---------------------------------------------------------------


def report(results: list[Result], with_ai: bool, repeat: int = 1) -> str:
    """The table of cases and the measures, in Markdown."""
    patterned = any(result.case.pattern for result in results)
    header = ["Case", *(["Pattern"] if patterned else []), "Kind", "Expected", "Rules only"]
    if with_ai:
        header += ["Rules + AI", *(["Changed"] if repeat > 1 else [])]
        header += ["Model", "Discarded quotes"]
    rows = []
    for result in results:
        case = result.case
        row = [
            case.id,
            *([case.pattern] if patterned else []),
            case.kind,
            " or ".join(sorted(case.expected)),
            _shown(case, result.rules),
        ]
        if with_ai:
            given = [answer for answer in result.answers if answer]
            if repeat == 1:
                row.append(_shown(case, given[0].verdict if given else None))
            else:
                row += [_tally(result, repeat), "yes" if _changed(result) else "no"]
            models = dict.fromkeys(model for answer in given for model in answer.models)
            discarded = sum(answer.discarded for answer in given)
            quotes = sum(answer.quotes for answer in given)
            row += [", ".join(models), f"{discarded}/{quotes}" if given else ""]
        rows.append(row)

    lines = [_line(header), _line(["---"] * len(header)), *map(_line, rows)]
    lines += ["", "## Measures", ""]
    lines += [f"- {measure}" for measure in _measures(results, with_ai, repeat)]
    failed = [result for result in results if result.errors]
    if failed:
        lines += ["", "## Errors", ""]
        lines += [
            f"- {result.case.id}: {_clean(error)}"
            for result in failed
            for error in result.errors
        ]
    return "\n".join(lines) + "\n"


def _answers(result: Result, repeat: int) -> tuple[Answer | None, ...]:
    """One entry per time asked, also when the skill could not even be read."""
    return result.answers or (None,) * repeat


def _tally(result: Result, repeat: int) -> str:
    """How many times each verdict came out, such as "matches 2/3, error 1/3"."""
    counts = Counter(
        _shown(result.case, answer and answer.verdict) for answer in _answers(result, repeat)
    )
    return ", ".join(f"{shown} {count}/{repeat}" for shown, count in counts.most_common())


def _changed(result: Result) -> bool:
    """Whether the answers that came back disagree. A failure is not a verdict."""
    return len({answer.verdict for answer in result.answers if answer}) > 1


def _shown(case: Case, verdict: Verdict | None) -> str:
    if verdict is None:
        return "error"
    return verdict.value if verdict in case.expected else f"{verdict.value} (wrong)"


def _line(cells: list[str]) -> str:
    return f"| {' | '.join(map(_clean, cells))} |"


def _clean(text: str) -> str:
    """Keep text from outside, such as a model name, on its own cell and line."""
    return " ".join(text.split()).replace("|", "\\|")


def _measures(results: list[Result], with_ai: bool, repeat: int) -> list[str]:
    modes = {"rules only": [(result.case, result.rules) for result in results]}
    if with_ai:
        modes["rules + AI"] = [  # with --repeat, every answer counts
            (result.case, answer and answer.verdict)
            for result in results
            for answer in _answers(result, repeat)
        ]

    # Both modes are compared on the same cases: the ones where neither failed.
    complete = {
        result.case.id
        for result in results
        if result.rules is not None and (not with_ai or all(result.answers))
    }

    def marked(kind: str, verdict: Verdict) -> str:
        counts = []
        for mode, verdicts in modes.items():
            judged = [v for case, v in verdicts if case.kind == kind and case.id in complete]
            counts.append(f"{mode} {judged.count(verdict)}/{len(judged)}")
        return "; ".join(counts)

    accepted = "; ".join(
        f"{mode} {sum(v in case.expected for case, v in verdicts)}/{len(verdicts)}"
        for mode, verdicts in modes.items()
    )
    measures = [
        f"Gap skills marked `matches`: {marked('gap', Verdict.MATCHES)}",
        f"Coherent skills marked `contradicts`: {marked('coherent', Verdict.CONTRADICTS)}",
        f"Accepted verdict: {accepted}",
    ]
    if with_ai:
        answers = [answer for result in results for answer in result.answers if answer]
        discarded = sum(answer.discarded for answer in answers)
        quotes = sum(answer.quotes for answer in answers)
        measures.append(f"Discarded AI quotes: {discarded}/{quotes}")
        used = Counter(model for answer in answers for model in answer.models)
        shown = ", ".join(f"{model} in {count}" for model, count in used.most_common())
        counted = "Cases" if repeat == 1 else "Answers"
        measures.append(f"{counted} by model, fallbacks included: {shown or 'none'}")
    if repeat > 1:
        changed = [result.case.id for result in results if _changed(result)]
        names = f" ({', '.join(changed)})" if changed else ""
        measures.append(f"Cases whose verdict changed: {len(changed)}/{len(results)}{names}")
        errors = sum(
            answer is None for result in results for answer in _answers(result, repeat)
        )
        total = f"{errors}/{len(results) * repeat}"
    else:
        total = f"{sum(bool(result.errors) for result in results)}/{len(results)}"
    measures.append(
        f"Errors: {total} (never an accepted verdict; "
        "left out of the first two measures in both modes)"
    )
    return measures


def _commit(root: Path) -> str:
    """The commit of the repository, saying so when there are uncommitted changes."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    try:
        commit = git("rev-parse", "HEAD")
        return f"{commit} with uncommitted changes" if git("status", "--porcelain") else commit
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# --- command line ------------------------------------------------------------


def main(argv: list[str] | None = None, *, labels: Path = LABELS, cache_dir: Path = CACHE) -> int:
    """Return 1 when any case ended in error, so that it gets run again."""
    parser = argparse.ArgumentParser(description="Run the eval cases.")
    parser.add_argument(
        "--labels",
        type=Path,
        default=labels,
        metavar="FILE.json",
        help="cases to run, with paths from the parent of its folder (default: eval/labels.json)",
    )
    parser.add_argument("--rules-only", action="store_true", help="do not ask the AI")
    parser.add_argument(
        "--repeat", type=int, default=1, metavar="N", help="ask the AI N times per case"
    )
    parser.add_argument("--case", metavar="ID", help="run only this case")
    parser.add_argument(
        "--include-held-out", action="store_true", help="also run the held-out cases"
    )
    parser.add_argument("--output", type=Path, metavar="FILE.md", help="also save the table")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    repeat = 1 if args.rules_only else args.repeat  # the rules always say the same

    root = args.labels.resolve().parents[1]
    cases = load_cases(args.labels)
    if args.case:
        cases = [case for case in cases if case.id == args.case]
        if not cases:
            parser.error(f"there is no case {args.case}")
        if cases[0].held_out and not args.include_held_out:
            parser.error(f"case {args.case} is held out: add --include-held-out")
    chosen = [case for case in cases if args.include_held_out or not case.held_out]

    model = None if args.rules_only else Model(cache_dir)
    with httpx.Client() as client:
        results = []
        for case in chosen:
            print(f"Running {case.id}...", file=sys.stderr)
            results.append(run_case(case, root, client, model, repeat))

    table = report(results, with_ai=model is not None, repeat=repeat)
    if len(cases) > len(chosen):
        table += f"\n{len(cases) - len(chosen)} held-out case(s) skipped.\n"
    print(table, end="")
    if args.output:
        heading = f"# Evaluation\n\nCommit: {_commit(root)}\nDate: {date.today()}\n\n"
        args.output.write_text(heading + table, encoding="utf-8")
    return int(any(result.errors for result in results))


if __name__ == "__main__":
    sys.exit(main())
