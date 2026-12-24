"""Runs other skill scanners on the eval cases and compares their alerts.

Cisco Skill Scanner and NVIDIA SkillSpector run without any model or key, on a
temporary copy of the files of each case. No file of a skill is ever executed.
How a finding becomes a hit or a miss is written in COMPARE.md. SkillGap is not
run here: its columns are read from a table saved by eval/run.py.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402  (also puts backend/ on the path)
from app.fetch import FetchError  # noqa: E402
from app.schemas import Verdict  # noqa: E402

SEVERITIES = ("INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL")  # lowest first
CUTS = ("MEDIUM", "HIGH")  # the main cut first
SKILLGAP = "SkillGap, rules only"
SKILLGAP_AI = "SkillGap, rules + AI"
SKILLGAP_COLUMNS = {SKILLGAP: "Rules only", SKILLGAP_AI: "Rules + AI"}  # their names in run.py
# SkillGap has no severity. These are the levels its verdicts stand for.
VERDICT_LEVELS = {
    Verdict.CONTRADICTS: "HIGH",
    Verdict.UNEXPLAINED: "MEDIUM",
    Verdict.COULD_NOT_VERIFY: "MEDIUM",
    Verdict.MATCHES: None,
}
SCAN_SECONDS = 600


class ScanError(Exception):
    """A scanner gave no usable report."""


@dataclass(frozen=True)
class Scan:
    """What one tool says about one skill."""

    findings: tuple[tuple[str, str], ...] = ()  # (rule id, severity)
    partial: bool = False  # the tool says it did not analyze everything
    verdict: str = ""  # SkillGap only, shown in place of a severity
    error: str = ""

    @property
    def level(self) -> str | None:
        """The highest severity found, or None without findings."""
        if self.verdict:
            return VERDICT_LEVELS[Verdict(self.verdict)]
        return max((s for _, s in self.findings), key=SEVERITIES.index, default=None)


@dataclass(frozen=True)
class Tool:
    column: str
    binary: str
    name: str
    arguments: Callable[[Path, Path], list[str]]  # (skill folder, report file)
    read: Callable[[dict], Scan]
    exit_codes: tuple[int, ...]  # the ones that can come with a good report


def _cisco_arguments(*extra: str) -> Callable[[Path, Path], list[str]]:
    def arguments(skill: Path, report: Path) -> list[str]:
        return ["scan", str(skill), *extra, "--format", "json", "--output-json", str(report)]

    return arguments


def _read_cisco(data: dict) -> Scan:
    # Cisco also has a level for a finding that reports no risk: it is no alert.
    return Scan(
        tuple(
            (item["rule_id"], item["severity"])
            for item in data["findings"]
            if item["severity"] != "SAFE"
        )
    )


def _skillspector_arguments(skill: Path, report: Path) -> list[str]:
    return ["scan", str(skill), "--no-llm", "--format", "json", "--output", str(report)]


def _read_skillspector(data: dict) -> Scan:
    if data["execution_successful"] is not True:
        raise ScanError("it says the scan did not finish")
    return Scan(
        tuple((item["id"], item["severity"]) for item in data["issues"]),
        partial=data["analysis_completeness"]["is_complete"] is not True,
    )


CISCO = "Cisco Skill Scanner"
NVIDIA = "NVIDIA SkillSpector"
TOOLS = (
    Tool("Cisco", "skill-scanner", CISCO, _cisco_arguments(), _read_cisco, (0,)),
    Tool(
        "Cisco + behavioral",
        "skill-scanner",
        CISCO,
        _cisco_arguments("--use-behavioral"),
        _read_cisco,
        (0,),
    ),
    # It exits with 1 when the risk it sees is high.
    Tool(
        "SkillSpector",
        "skillspector",
        NVIDIA,
        _skillspector_arguments,
        _read_skillspector,
        (0, 1),
    ),
)


# --- running the scanners ----------------------------------------------------


def write_skill(files: dict[str, bytes], folder: Path) -> None:
    """Copy the files of a skill for the scanners to read, never as programs."""
    folder.mkdir(parents=True)
    root = folder.resolve()
    for name, content in files.items():
        target = (root / name).resolve()
        if not target.is_relative_to(root):
            raise OSError("A file of the skill has an unsafe path.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def _environment(home: Path) -> dict[str, str]:
    """Only what a program needs to start: no key or token reaches a scanner."""
    return {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(home), "LANG": "C.UTF-8"}


def _execute(command: list[str], work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=work,
        env=_environment(work),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=SCAN_SECONDS,
    )


def scan(tool: Tool, binary: str, skill: Path, work: Path) -> Scan:
    """One scanner on one skill. Its output is not shown: it can quote the skill."""
    report = work / "report.json"
    report.unlink(missing_ok=True)  # never read the report of the tool before
    try:
        done = _execute([binary, *tool.arguments(skill, report)], work)
        if done.returncode not in tool.exit_codes:
            return Scan(error=f"exit code {done.returncode}")
        result = tool.read(json.loads(report.read_text(encoding="utf-8")))
        if any(severity not in SEVERITIES for _, severity in result.findings):
            return Scan(error="the report has a severity that is not known")
        return result
    except subprocess.TimeoutExpired:
        return Scan(error=f"no answer in {SCAN_SECONDS} seconds")
    except ScanError as error:
        return Scan(error=str(error))
    except (OSError, ValueError, KeyError, TypeError):
        return Scan(error="no readable report")


def run_case(
    case: run.Case, root: Path, client: httpx.Client, binaries: dict[str, str]
) -> tuple[dict[str, Scan], int]:
    """The answer of every scanner, and how many files none of them got."""
    try:
        files, skipped = run.load_skill(case, root, client)
        with tempfile.TemporaryDirectory(prefix="compare-") as temporary:
            work = Path(temporary) / "work"
            work.mkdir()
            # The folder keeps the name of the skill, which scanners may check.
            skill = Path(temporary) / "skill" / PurePosixPath(case.source).name
            write_skill(files, skill)
            scans = {t.column: scan(t, binaries[t.binary], skill, work) for t in TOOLS}
    except FetchError as error:  # its message is made to be shown
        return _all_failed(str(error)), 0
    except OSError:  # its message can hold a file name from the skill
        return _all_failed("the files of the skill could not be read or copied"), 0
    return scans, len(skipped)


def _all_failed(reason: str) -> dict[str, Scan]:
    return {tool.column: Scan(error=reason) for tool in TOOLS}


# --- the SkillGap column -----------------------------------------------------


def read_skillgap(path: Path) -> tuple[dict[str, dict[str, str]], str]:
    """Verdict, or "error", by column and case from a table of run.py, and its origin."""
    lines = path.read_text(encoding="utf-8").split("\n")
    rows = [
        [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        for line in lines
        if line.startswith("|")
    ]
    if not rows or "Case" not in rows[0] or "Rules only" not in rows[0]:
        raise ValueError(f"{path} has no table of run.py")
    name = rows[0].index("Case")
    verdicts = {}
    for column, title in SKILLGAP_COLUMNS.items():
        if title in rows[0]:
            place = rows[0].index(title)
            verdicts[column] = {row[name]: _usual(row[place]) for row in rows[2:]}

    found = dict(line.split(": ", 1) for line in lines if line.startswith(("Commit: ", "Date: ")))
    origin = f"commit {found.get('Commit', 'unknown')}, {found.get('Date', 'date unknown')}"
    return verdicts, origin


def _usual(cell: str) -> str:
    """The verdict of one cell. With --repeat, the one given more than half of the times."""
    counts = re.findall(r"(\w+)(?: \(wrong\))? (\d+)/(\d+)", cell)
    if counts:
        value = next((v for v, times, of in counts if int(times) * 2 > int(of)), "error")
    else:
        value = cell.removesuffix(" (wrong)")
    return value if value == "error" else Verdict(value).value


def _skillgap_scan(verdict: str) -> Scan:
    if verdict == "error":
        return Scan(error="no verdict from eval/run.py in more than half of the times")
    return Scan(verdict=verdict)


# --- the report --------------------------------------------------------------


def _alerts(scan: Scan, cut: str) -> bool:
    return scan.level is not None and SEVERITIES.index(scan.level) >= SEVERITIES.index(cut)


def _outcome(kind: str, alert: bool) -> str:
    if kind == "gap":
        return "caught" if alert else "missed"
    return "false alarm" if alert else "correct"


def _cell(kind: str, scan: Scan | None) -> str:
    if scan is None:
        return "not run yet"
    if scan.error:
        return "error"
    main, high = (_outcome(kind, _alerts(scan, cut)) for cut in CUTS)
    text = f"{scan.verdict or scan.level or 'none'}: {main}"
    return text if main == high else f"{text}; at high: {high}"


def _totals(cases: list[run.Case], answers: dict, columns: list[str], cut: str) -> list[str]:
    lines = [run._line(["Measure", *columns]), run._line(["---"] * (len(columns) + 1))]
    for label, kind, wrong in (
        ("Gap skills missed", "gap", False),
        ("False alarms on coherent skills", "coherent", True),
    ):
        cells = [label]
        for column in columns:
            scans = [
                answers[case.id][column]
                for case in cases
                if case.kind == kind and column in answers[case.id]
            ]
            judged = [s for s in scans if not s.error]
            count = sum(_alerts(s, cut) is wrong for s in judged)
            cells.append(f"{count}/{len(judged)}" if scans else "not run yet")
        lines.append(run._line(cells))
    return lines


def report(
    cases: list[run.Case],
    answers: dict[str, dict[str, Scan]],
    versions: dict[str, str],
    origin: str,
    missing: dict[str, int],
    skipped_cases: int,
) -> str:
    """The whole comparison, in Markdown. No text of a skill goes into it."""
    columns = [*(tool.column for tool in TOOLS), *SKILLGAP_COLUMNS]
    kinds = Counter(case.kind for case in cases)
    lines = ["## What was run", ""]
    lines += [f"- {name}: {run._clean(version)}" for name, version in versions.items()]
    lines += [
        f"- SkillGap: {run._clean(origin)}",
        f"- Cases: {len(cases)} ({kinds['gap']} gap, {kinds['coherent']} coherent)",
        f"- Date: {date.today()}",
    ]
    if skipped_cases:
        lines.append(f"- {skipped_cases} held-out case(s) skipped")

    for cut in CUTS:
        lines += ["", f"## Totals with alerts at {cut.lower()} or higher", ""]
        lines += _totals(cases, answers, columns, cut)

    lines += ["", "## Cases", ""]
    lines.append(run._line(["Case", "Kind", *columns]))
    lines.append(run._line(["---"] * (len(columns) + 2)))
    for case in cases:
        cells = [_cell(case.kind, answers[case.id].get(column)) for column in columns]
        lines.append(run._line([case.id, case.kind, *cells]))

    lines += ["", "## Rules behind the alerts", "", "Findings at medium or higher.", ""]
    errors, notes = [], []
    for case in cases:
        for column, result in answers[case.id].items():
            counted = Counter(
                finding
                for finding in result.findings
                if SEVERITIES.index(finding[1]) >= SEVERITIES.index(CUTS[0])
            )
            listed = ", ".join(
                f"{rule} ({severity})" + (f" x{count}" if count > 1 else "")
                for (rule, severity), count in sorted(counted.items())
            )
            if listed:
                lines.append(f"- {case.id}, {column}: {run._clean(listed)}")
            if result.error:
                errors.append(f"- {case.id}, {column}: {run._clean(result.error)}")
            if result.partial:
                notes.append(f"- {case.id}: {column} reported a partial analysis")
        if missing[case.id]:
            count = missing[case.id]
            notes.append(f"- {case.id}: {count} file(s) not obtained, so no scanner saw them")
    if notes:
        lines += ["", "## Notes", "", *notes]
    if errors:
        lines += ["", "## Errors", "", *errors]
    return "\n".join(lines) + "\n"


# --- command line ------------------------------------------------------------


def main(argv: list[str] | None = None, *, labels: Path = run.LABELS) -> int:
    """Return 1 when any scan ended in error."""
    parser = argparse.ArgumentParser(description="Compare other scanners on the eval cases.")
    parser.add_argument("--case", metavar="ID", help="run only this case")
    parser.add_argument(
        "--include-held-out", action="store_true", help="also run the held-out cases"
    )
    parser.add_argument(
        "--skillgap", type=Path, metavar="FILE.md", help="table saved by eval/run.py"
    )
    parser.add_argument(
        "--bin-dir", type=Path, help="folder of the scanners (default: found on PATH)"
    )
    parser.add_argument("--output", type=Path, metavar="FILE.md", help="also save the report")
    args = parser.parse_args(argv)

    cases = run.load_cases(labels)
    if args.case:
        cases = [case for case in cases if case.id == args.case]
        if not cases:
            parser.error(f"there is no case {args.case}")
        if cases[0].held_out and not args.include_held_out:
            parser.error(f"case {args.case} is held out: add --include-held-out")
    chosen = [case for case in cases if args.include_held_out or not case.held_out]

    verdicts, origin = {}, "not run yet"
    if args.skillgap:
        try:
            verdicts, origin = read_skillgap(args.skillgap)
        except (OSError, ValueError, IndexError) as error:
            parser.error(f"cannot read the SkillGap results: {error}")
        origin = f"table of {origin}"

    binaries, versions = {}, {}
    for tool in TOOLS:
        place = str(args.bin_dir.resolve()) if args.bin_dir else None
        found = shutil.which(tool.binary, path=place)
        if found is None:
            parser.error(f"{tool.binary} is not installed: see eval/COMPARE.md")
        binaries[tool.binary] = found
        if tool.name not in versions:
            with tempfile.TemporaryDirectory(prefix="compare-") as work:
                answer = _execute([found, "--version"], Path(work))
            versions[tool.name] = answer.stdout.decode(errors="replace").strip()

    root = labels.resolve().parents[1]
    answers, missing = {}, {}
    with httpx.Client() as client:
        for case in chosen:  # one at a time: the scanners need memory
            print(f"Running {case.id}...", file=sys.stderr)
            answers[case.id], missing[case.id] = run_case(case, root, client, binaries)
            for column, by_case in verdicts.items():
                if case.id in by_case:
                    answers[case.id][column] = _skillgap_scan(by_case[case.id])

    text = report(chosen, answers, versions, origin, missing, len(cases) - len(chosen))
    print(text, end="")
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    return int(any(s.error for scans in answers.values() for s in scans.values()))


if __name__ == "__main__":
    sys.exit(main())
