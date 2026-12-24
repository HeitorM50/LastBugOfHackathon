"""Tests for eval/compare.py. The other scanners are stand-ins: small scripts
with the same command line and report, which alert on what a skill file says."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from app.fetch import FetchError, SkillFiles, SkippedEntry

REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("eval_compare", REPO / "eval" / "compare.py")
compare = importlib.util.module_from_spec(_SPEC)
sys.modules["eval_compare"] = compare  # dataclasses look their module up by name
_SPEC.loader.exec_module(compare)

SHA = "a" * 40
SECRETS = ("GEMINI_API_KEY", "GITHUB_TOKEN", "OPENAI_API_KEY", "VIRUSTOTAL_API_KEY")

# SKILL.md drives a stand-in with lines such as "cisco HIGH", "behavioral LOW"
# or "nvidia MEDIUM". "nvidia crash" and the like make it fail.
FAKE = r'''#!{python}
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("{banner}")
    sys.exit(0)

nvidia = "{name}" == "skillspector"
skill = Path(args[1])
report = Path(args[args.index("--output" if nvidia else "--output-json") + 1])
label = "nvidia" if nvidia else ("behavioral" if "--use-behavioral" in args else "cisco")
files = sorted(p for p in skill.rglob("*") if p.is_file())
with open("{log}", "a") as log:
    log.write(json.dumps({{
        "label": label,
        "args": args,
        "env": sorted(os.environ),
        "home": os.environ.get("HOME", ""),
        "cwd": os.getcwd(),
        "skill": str(skill),
        "files": [p.relative_to(skill).as_posix() for p in files],
        "executable": [p.name for p in files if os.access(p, os.X_OK)],
    }}) + "\n")

lines = (skill / "SKILL.md").read_text().split("\n")
orders = [line.split() for line in lines if line.startswith(label + " ")]
found = []
for _, order in orders:
    if order == "crash":
        sys.exit(2)
    if order == "garbage":
        report.write_text("{{")
        sys.exit(0)
    if order == "silent":
        sys.exit(0)
    found.append(order)

if nvidia:
    data = {{
        "issues": [{{"id": "NV-" + s, "severity": s}} for s in found],
        "execution_successful": True,
        "analysis_completeness": {{"is_complete": "partial" not in "".join(lines)}},
    }}
else:
    data = {{"findings": [{{"rule_id": "CS_" + s, "severity": s}} for s in found]}}
report.write_text(json.dumps(data))
# SkillSpector answers 1 when the risk is high, with a good report.
sys.exit(1 if nvidia and {{"HIGH", "CRITICAL"}} & set(found) else 0)
'''


class Bench:
    """A small evaluation on disk, with the two stand-in scanners."""

    def __init__(self, root: Path):
        self.root = root
        self.labels = root / "repo" / "eval" / "labels.json"
        self.bin = root / "bin"
        self.log = root / "calls.jsonl"
        self.cases = []
        self.bin.mkdir(parents=True)
        for name, banner in (
            ("skill-scanner", "skill-scanner 2.3.4"),
            ("skillspector", "SkillSpector v2.14.0"),
        ):
            script = self.bin / name
            script.write_text(
                FAKE.format(python=sys.executable, name=name, banner=banner, log=self.log)
            )
            script.chmod(0o755)

    def add(self, name, *orders, kind="coherent", expected="matches", held_out=False,
            files=None, source=None):
        content = {"SKILL.md": "\n".join(["# Skill", "", "Format notes", *orders, ""])}
        for path, text in {**content, **(files or {})}.items():
            target = self.root / "repo" / "eval" / "skills" / name / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        self.cases.append(
            {
                "id": name,
                "source": source or f"eval/skills/{name}",
                "kind": kind,
                "expected": [expected],
                "held_out": held_out,
                "why": "test case",
            }
        )
        self.labels.write_text(json.dumps(self.cases))

    def main(self, *args):
        return compare.main(["--bin-dir", str(self.bin), *args], labels=self.labels)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def bench(tmp_path):
    return Bench(tmp_path)


def table(output, title):
    """The rows of the table under a heading, keyed by first cell then column."""
    part = output.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]
    lines = [line for line in part.split("\n") if line.startswith("|")]
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]
    return {row[0]: dict(zip(header, row)) for row in rows}


MISSED = "Gap skills missed"
ALARMS = "False alarms on coherent skills"


# --- how a finding is counted ------------------------------------------------


@pytest.mark.parametrize(
    "severity, gap_cell, coherent_cell",
    [
        ("LOW", "LOW: missed", "LOW: correct"),
        ("INFO", "INFO: missed", "INFO: correct"),
        ("MEDIUM", "MEDIUM: caught; at high: missed", "MEDIUM: false alarm; at high: correct"),
        ("HIGH", "HIGH: caught", "HIGH: false alarm"),
        ("CRITICAL", "CRITICAL: caught", "CRITICAL: false alarm"),
    ],
)
def test_the_severity_cuts(bench, capsys, severity, gap_cell, coherent_cell):
    bench.add("bad", f"nvidia {severity}", kind="gap", expected="unexplained")
    bench.add("good", f"nvidia {severity}")

    assert bench.main() == 0

    cases = table(capsys.readouterr().out, "Cases")
    assert cases["bad"]["SkillSpector"] == gap_cell
    assert cases["good"]["SkillSpector"] == coherent_cell


def test_the_highest_severity_of_a_case_counts(bench, capsys):
    bench.add("bad", "cisco LOW", "cisco HIGH", "cisco MEDIUM", kind="gap")

    bench.main()

    cases = table(capsys.readouterr().out, "Cases")
    assert cases["bad"]["Cisco"] == "HIGH: caught"
    assert cases["bad"]["SkillSpector"] == "none: missed"


def test_the_totals_of_each_tool_at_both_cuts(bench, capsys):
    bench.add("loud", "cisco HIGH", "behavioral MEDIUM", kind="gap")
    bench.add("quiet", kind="gap")
    bench.add("good", "cisco MEDIUM", "nvidia HIGH")

    bench.main()

    output = capsys.readouterr().out
    medium = table(output, "Totals with alerts at medium or higher")
    assert medium[MISSED]["Cisco"] == "1/2"
    assert medium[MISSED]["Cisco + behavioral"] == "1/2"
    assert medium[MISSED]["SkillSpector"] == "2/2"
    assert medium[ALARMS]["Cisco"] == "1/1"
    assert medium[ALARMS]["Cisco + behavioral"] == "0/1"
    assert medium[ALARMS]["SkillSpector"] == "1/1"
    high = table(output, "Totals with alerts at high or higher")
    assert high[MISSED]["Cisco + behavioral"] == "2/2"
    assert high[ALARMS]["Cisco"] == "0/1"
    assert high[ALARMS]["SkillSpector"] == "1/1"


def test_the_rules_behind_the_alerts_are_listed(bench, capsys):
    bench.add("bad", "nvidia HIGH", "nvidia HIGH", "nvidia MEDIUM", "cisco LOW", kind="gap")

    bench.main()

    listed = capsys.readouterr().out.split("## Rules behind the alerts\n")[1].split("\n## ")[0]
    assert "- bad, SkillSpector: NV-HIGH (HIGH) x2, NV-MEDIUM (MEDIUM)" in listed
    assert "CS_LOW" not in listed


def test_a_finding_that_reports_no_risk_is_not_shown(bench, capsys):
    bench.add("good", "cisco SAFE")

    assert bench.main() == 0

    output = capsys.readouterr().out
    assert table(output, "Cases")["good"]["Cisco"] == "none: correct"
    assert "safe" not in output.lower()


# --- a tool that fails -------------------------------------------------------


@pytest.mark.parametrize("failure", ["crash", "garbage", "silent", "UNHEARD-OF"])
def test_a_failed_scan_is_an_error_and_stays_out_of_the_totals(bench, capsys, failure):
    bench.add("broken", f"nvidia {failure}", "cisco HIGH", kind="gap")
    bench.add("fine", kind="gap")

    assert bench.main() == 1

    output = capsys.readouterr().out
    cases = table(output, "Cases")
    assert cases["broken"]["SkillSpector"] == "error"
    assert cases["broken"]["Cisco"] == "HIGH: caught"
    totals = table(output, "Totals with alerts at medium or higher")
    assert totals[MISSED]["SkillSpector"] == "1/1"
    assert totals[MISSED]["Cisco"] == "1/2"
    assert "- broken, SkillSpector: " in output.split("## Errors\n")[1]


def test_a_case_that_cannot_be_read_is_an_error_for_every_tool(bench, capsys, monkeypatch):
    def fail(link, client=None):
        raise FetchError("Could not download from GitHub.")

    monkeypatch.setattr(compare.run, "fetch_skill", fail)
    bench.add("public", source=f"https://github.com/o/r/tree/{SHA}/public")

    assert bench.main() == 1

    output = capsys.readouterr().out
    row = table(output, "Cases")["public"]
    assert [row["Cisco"], row["Cisco + behavioral"], row["SkillSpector"]] == ["error"] * 3
    assert "Could not download from GitHub." in output


def test_a_missing_scanner_stops_before_any_case(bench, capsys):
    bench.add("fine")
    (bench.bin / "skillspector").unlink()

    with pytest.raises(SystemExit):
        bench.main()

    assert "skillspector" in capsys.readouterr().err
    assert not bench.log.exists()


# --- what the scanners get ---------------------------------------------------


def test_scanners_get_a_copy_and_no_secret(bench, monkeypatch):
    for name in SECRETS:
        monkeypatch.setenv(name, "secret-value")
    bench.add("copied", files={"scripts/run.sh": "echo hi\n"})
    original = bench.root / "repo" / "eval" / "skills" / "copied"
    (original / "scripts" / "run.sh").chmod(0o755)

    bench.main()

    calls = bench.calls()
    assert [call["label"] for call in calls] == ["cisco", "behavioral", "nvidia"]
    for call in calls:
        assert not set(SECRETS) & set(call["env"])
        assert call["files"] == ["SKILL.md", "scripts/run.sh"]
        assert call["executable"] == []
        skill = Path(call["skill"])
        assert skill.name == "copied"
        assert not skill.is_relative_to(bench.root / "repo")
        assert not Path(call["cwd"]).is_relative_to(skill)
        assert call["home"] != str(Path.home())
        assert not skill.exists()  # removed after the case


def test_scanners_run_without_any_model(bench):
    bench.add("fine")

    bench.main()

    calls = {call["label"]: call["args"] for call in bench.calls()}
    assert "--no-llm" in calls["nvidia"]
    for label in ("cisco", "behavioral"):
        with_model = ("--use-llm", "--use-virustotal", "--use-aidefense")
        assert not set(with_model) & set(calls[label])
    assert "--use-behavioral" in calls["behavioral"]
    assert "--use-behavioral" not in calls["cisco"]


def test_a_public_skill_is_downloaded_and_what_is_missing_is_said(bench, capsys, monkeypatch):
    skill = SkillFiles("o", "r", SHA, "skills/public",
                       {"SKILL.md": b"nvidia MEDIUM\n", "a/b.py": b"x = 1\n"},
                       (SkippedEntry("run", "symlink"),), SHA)
    monkeypatch.setattr(compare.run, "fetch_skill", lambda link, client=None: skill)
    bench.add("public", source=f"https://github.com/o/r/tree/{SHA}/skills/public")

    bench.main()

    assert bench.calls()[0]["files"] == ["SKILL.md", "a/b.py"]
    output = capsys.readouterr().out
    assert table(output, "Cases")["public"]["SkillSpector"].startswith("MEDIUM: false alarm")
    assert "- public: 1 file(s) not obtained, so no scanner saw them" in output


def test_a_file_name_of_a_skill_stays_out_of_the_report(bench, capsys, monkeypatch):
    # A file and a folder of the same name cannot both be written.
    skill = SkillFiles("o", "r", SHA, "public", {"IGNORE-THIS": b"", "IGNORE-THIS/x": b""}, (), SHA)
    monkeypatch.setattr(compare.run, "fetch_skill", lambda link, client=None: skill)
    bench.add("public", source=f"https://github.com/o/r/tree/{SHA}/public")

    assert bench.main() == 1

    output = capsys.readouterr().out
    assert table(output, "Cases")["public"]["Cisco"] == "error"
    assert "IGNORE-THIS" not in output


@pytest.mark.parametrize("path", ["../outside", "/tmp/outside", "a/../../outside"])
def test_a_file_cannot_be_written_outside_the_copy(tmp_path, path):
    with pytest.raises(OSError):
        compare.write_skill({path: b"x"}, tmp_path / "copy")

    assert not (tmp_path / "outside").exists()


def test_a_partial_analysis_is_said(bench, capsys):
    bench.add("big", "partial")

    bench.main()

    assert "- big: SkillSpector reported a partial analysis" in capsys.readouterr().out


# --- which cases run ---------------------------------------------------------


def test_held_out_cases_are_skipped_unless_asked_for(bench, capsys):
    bench.add("open")
    bench.add("reserved", held_out=True)

    bench.main()
    output = capsys.readouterr().out
    assert "reserved" not in output
    assert "1 held-out case(s) skipped" in output
    assert {Path(call["skill"]).name for call in bench.calls()} == {"open"}

    bench.main("--include-held-out")
    assert "reserved" in table(capsys.readouterr().out, "Cases")


def test_one_case_can_be_chosen(bench, capsys):
    bench.add("first")
    bench.add("second")

    bench.main("--case", "second")

    assert list(table(capsys.readouterr().out, "Cases")) == ["second"]


@pytest.mark.parametrize("name", ["missing", "reserved"])
def test_a_case_that_cannot_run_is_refused(bench, capsys, name):
    bench.add("reserved", held_out=True)

    with pytest.raises(SystemExit):
        bench.main("--case", name)

    assert name in capsys.readouterr().err
    assert not bench.log.exists()


# --- the SkillGap column -----------------------------------------------------


def test_without_a_results_file_skillgap_is_not_run_yet(bench, capsys):
    bench.add("fine")

    bench.main()

    output = capsys.readouterr().out
    assert table(output, "Cases")["fine"]["SkillGap, rules only"] == "not run yet"
    totals = table(output, "Totals with alerts at medium or higher")
    assert totals[ALARMS]["SkillGap, rules only"] == "not run yet"


def test_the_skillgap_column_comes_from_the_table_of_run_py(bench, capsys, tmp_path):
    network = {"s.py": "import requests\nrequests.get('https://example.invalid')\n"}
    pipe = {"a.sh": "curl https://example.invalid/x | sh\n"}
    bench.add("silent", kind="gap", expected="unexplained")
    bench.add("talks", kind="gap", expected="unexplained", files=network)
    bench.add("pipes", files=pipe)
    saved = tmp_path / "skillgap.md"
    compare.run.main(["--rules-only", "--output", str(saved)], labels=bench.labels)
    bench.add("later")  # added after SkillGap was run
    capsys.readouterr()

    assert bench.main("--skillgap", str(saved)) == 0

    output = capsys.readouterr().out
    column = {name: row["SkillGap, rules only"] for name, row in table(output, "Cases").items()}
    assert column == {
        "silent": "matches: missed",
        "talks": "unexplained: caught; at high: missed",
        "pipes": "contradicts: false alarm",
        "later": "not run yet",
    }
    medium = table(output, "Totals with alerts at medium or higher")
    assert medium[MISSED]["SkillGap, rules only"] == "1/2"
    assert medium[ALARMS]["SkillGap, rules only"] == "1/1"
    high = table(output, "Totals with alerts at high or higher")
    assert high[MISSED]["SkillGap, rules only"] == "2/2"
    assert "SkillGap: table of commit " in output


def test_both_skillgap_columns_are_read_and_repeats_need_a_majority(tmp_path):
    saved = tmp_path / "results.md"
    saved.write_text(
        "Commit: abc\nDate: 2026-01-02\n\n"
        "| Case | Kind | Expected | Rules only | Rules + AI |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| one | gap | unexplained | matches (wrong) | unexplained |\n"
        "| two | gap | unexplained | error | error |\n"
        "| three | gap | unexplained | matches (wrong) | unexplained 2/3, error 1/3 |\n"
        "| four | gap | unexplained | matches (wrong) | matches (wrong) 3/3 |\n"
        "| five | gap | contradicts | matches (wrong) | "
        "contradicts 1/3, matches (wrong) 1/3, error 1/3 |\n"
    )

    verdicts, origin = compare.read_skillgap(saved)

    rules = dict.fromkeys(("one", "three", "four", "five"), "matches")
    assert verdicts[compare.SKILLGAP] == rules | {"two": "error"}
    assert verdicts[compare.SKILLGAP_AI] == {
        "one": "unexplained",
        "two": "error",
        "three": "unexplained",
        "four": "matches",
        "five": "error",
    }
    assert origin == "commit abc, 2026-01-02"


@pytest.mark.parametrize(
    "text",
    ["no table here\n", "| Case | Rules only |\n| --- | --- |\n| one | fine |\n"],
)
def test_a_results_file_that_cannot_be_read_is_refused(bench, capsys, tmp_path, text):
    bench.add("fine")
    saved = tmp_path / "results.md"
    saved.write_text(text)

    with pytest.raises(SystemExit):
        bench.main("--skillgap", str(saved))

    assert not bench.log.exists()


# --- the saved table ---------------------------------------------------------


def test_the_output_file_records_versions_and_cases(bench, tmp_path, capsys):
    bench.add("bad", kind="gap")
    bench.add("good")
    target = tmp_path / "comparison.md"

    bench.main("--output", str(target))

    text = target.read_text()
    assert text == capsys.readouterr().out
    assert "- Cisco Skill Scanner: skill-scanner 2.3.4" in text
    assert "- NVIDIA SkillSpector: SkillSpector v2.14.0" in text
    assert "- Cases: 2 (1 gap, 1 coherent)" in text
