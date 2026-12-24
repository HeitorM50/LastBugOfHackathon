"""The command line: check a skill before installing it.

    skillgap check https://github.com/owner/repo/tree/main/skills/name

The steps and the verdict are the same as on the site. Exit codes, for a CI job:
0 the skill matches its promise, 1 any other verdict, 2 the check did not happen.
"""

import argparse
import json
import os
import sys
from collections.abc import Sequence

from app.ai import SkillFileError
from app.fetch import FetchError, SkillFiles, fetch_skill
from app.pipeline import Analysis, analyze_files
from app.schemas import Source, Verdict

_VERDICTS = {
    Verdict.MATCHES: "Matches: every action found fits what the skill promises.",
    Verdict.UNEXPLAINED: "Unexplained: the promise does not explain some of the actions.",
    Verdict.CONTRADICTS: "Contradicts: it does something that no promise makes acceptable.",
    Verdict.COULD_NOT_VERIFY: "Could not verify: part of the skill could not be checked.",
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="skillgap", description="Compare what an agent skill promises with what it does."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check a skill on GitHub, without running it")
    check.add_argument("link", help="GitHub link of the skill's folder")
    check.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)

    try:
        skill = fetch_skill(args.link)
        result = analyze_files(skill.files, [entry.path for entry in skill.skipped])
    except (FetchError, SkillFileError) as error:
        print(f"skillgap: {_plain(str(error))}", file=sys.stderr)
        return 2
    print(_as_json(skill, result) if args.json else _as_text(skill, result))
    return 0 if result.verdict == Verdict.MATCHES else 1


def _name(skill: SkillFiles) -> str:
    return skill.subpath.rpartition("/")[2] or skill.repo


def _source(skill: SkillFiles) -> Source:
    return Source(
        owner=skill.owner, repo=skill.repo, folder=skill.subpath, commit=skill.commit
    )


def _as_json(skill: SkillFiles, result: Analysis) -> str:
    """The fields of POST /analyze, with the commit and why the AI did not run."""
    data = {
        "skill": _name(skill),
        "promise": result.promise.model_dump(),
        "verdict": result.verdict,
        "actions": [action.model_dump(mode="json") for action in result.actions],
        "unchecked_files": result.unchecked_files,
        "ai_ran": result.ai_ran,
        "source": _source(skill).model_dump(),
        "commit": skill.commit,  # also in "source": older scripts read it here
        "problem": result.problem,
    }
    return json.dumps(data, indent=2)  # ASCII only, so nothing can hide in it


def _as_text(skill: SkillFiles, result: Analysis) -> str:
    lines = [f"{_plain(_name(skill))} at commit {skill.commit[:12]}", ""]
    if result.promise.summary:
        lines += [f"Promise: {_plain(result.promise.summary)}", ""]
    if result.ai_ran or result.verdict != Verdict.COULD_NOT_VERIFY:
        lines.append(_VERDICTS[result.verdict])
    else:
        lines.append("Could not verify: nothing compared the actions with the promise.")
    if not result.ai_ran:
        lines.append(f"Only the rules ran, without the AI. {_plain(result.problem)}")
        if not os.environ.get("GEMINI_API_KEY", "").strip():
            lines.append("Set GEMINI_API_KEY to use the AI.")
    # What does not fit comes first: it is the reason of the verdict.
    for action in sorted(result.actions, key=lambda action: action.fits_promise is True):
        mark = {True: "fits", False: "does not fit", None: "not judged"}[action.fits_promise]
        kind = action.type.value.replace("_", " ")
        lines += ["", f"{_plain(action.file)}:{action.line}  {kind} ({mark})"]
        lines.append(f"    {_plain(action.evidence)}")
        if action.reason:
            lines.append(f"    {_plain(action.reason)}")
    if result.unchecked_files:
        lines += ["", "Not checked:"]
        lines += [f"    {_plain(path)}" for path in result.unchecked_files]
    lines += ["", "This result is only for this commit."]
    return "\n".join(lines)


def _plain(text: str) -> str:
    """Show control and invisible characters, which could rewrite the terminal."""
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode() for char in text
    )


if __name__ == "__main__":
    sys.exit(main())
