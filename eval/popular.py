"""Runs SkillGap on popular public skills, to see how often it raises an alarm.

These skills have no label: nobody checked by hand that each one is good. They come
from the official repositories of known organizations, so an alarm is probably, but
not surely, a false one. No file of a skill is executed or copied here.

How they were chosen, before any of them was run: from each repository in REPOS, the
PER_REPO skills with the lowest SHA-256 of "repository/folder". This order is random
in practice and anyone can repeat it. Skills in labels.json are left out.

    python eval/popular.py --choose             write popular.json again
    python eval/popular.py --details OUT.json   run the rules on all of them
    python eval/popular.py --ai                 also ask the AI, with saved answers
"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402  also makes the backend importable
from app.extract import extract_actions  # noqa: E402
from app.fetch import FetchError, fetch_skill  # noqa: E402
from app.schemas import Verdict  # noqa: E402
from app.verdict import decide_verdict  # noqa: E402

SKILLS = run.ROOT / "eval" / "popular.json"
PER_REPO = 6
REPOS = (
    "anthropics/skills",
    "cloudflare/skills",
    "getsentry/skills",
    "google-gemini/gemini-skills",
    "huggingface/skills",
    "microsoft/skills",
    "openai/skills",
    "trailofbits/skills",
    "vercel-labs/agent-skills",
)


def choose(client: httpx.Client) -> list[str]:
    """The links, each with its commit."""
    known = {_place(case.source) for case in run.load_cases(run.LABELS)}
    links = []
    for repo in REPOS:
        commit = _get(client, f"/repos/{repo}/commits/HEAD")["sha"]
        tree = _get(client, f"/repos/{repo}/git/trees/{commit}?recursive=1")["tree"]
        folders = [
            entry["path"].rpartition("/")[0]
            for entry in tree
            if entry["type"] == "blob" and entry["path"].rpartition("/")[2] == "SKILL.md"
        ]
        new = [folder for folder in folders if folder and (repo, folder) not in known]
        new.sort(key=lambda folder: hashlib.sha256(f"{repo}/{folder}".encode()).hexdigest())
        links += [
            f"https://github.com/{repo}/tree/{commit}/{quote(folder)}"
            for folder in new[:PER_REPO]
        ]
    return links


def _place(link: str) -> tuple[str, str]:
    """Repository and folder of a link, without the commit."""
    parts = link.removeprefix("https://github.com/").split("/")
    return "/".join(parts[:2]), "/".join(parts[4:])


def _get(client: httpx.Client, path: str) -> dict:
    token = os.environ.get("GITHUB_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    answer = client.get(f"https://api.github.com{path}", headers=headers, timeout=30)
    answer.raise_for_status()
    return answer.json()


def check(link: str, client: httpx.Client, model: run.Model | None) -> dict:
    """What the rules, and the AI if there is a model, say about one skill."""
    result = {"link": link, "rules": None, "ai": None, "error": ""}
    try:
        skill = fetch_skill(link, client=client)
    except FetchError as error:
        return result | {"error": str(error)}
    skipped = [entry.path for entry in skill.skipped]
    found = extract_actions(skill.files)
    unchecked = sorted({*found.unchecked_files, *skipped})
    result |= {
        "rules": decide_verdict(found.actions, unchecked),
        "actions": [action.model_dump(mode="json") for action in found.actions],
        "unchecked": unchecked,
    }
    if model:
        try:
            result["ai"] = model.judge(skill.files, skipped).verdict
        except model.ai.AIError as error:
            result["error"] = str(error)
    return result


def report(results: list[dict], with_ai: bool) -> str:
    """Totals only: a verdict here says more about SkillGap than about an author."""
    lines = []
    for mode in ("rules", "ai") if with_ai else ("rules",):
        counts = Counter(result[mode] for result in results if result[mode])
        total = sum(counts.values())
        lines += [f"## {'Rules only' if mode == 'rules' else 'Rules + AI'}: {total} skills", ""]
        lines += [f"- `{verdict.value}`: {counts[verdict]}/{total}" for verdict in Verdict]
        lines.append("")
    failed = [result for result in results if result["error"]]
    lines.append(f"Not finished: {len(failed)}/{len(results)}")
    lines += [f"- {result['link']}: {run._clean(result['error'])}" for result in failed]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SkillGap on popular public skills.")
    parser.add_argument("--choose", action="store_true", help="write popular.json again")
    parser.add_argument("--ai", action="store_true", help="also ask the AI")
    parser.add_argument("--details", type=Path, metavar="OUT.json", help="save every action")
    args = parser.parse_args()
    with httpx.Client() as client:
        if args.choose:
            links = choose(client)
            SKILLS.write_text(json.dumps(links, indent=2) + "\n", encoding="utf-8")
            print(f"{len(links)} skills chosen.")
            return 0
        links = json.loads(SKILLS.read_text(encoding="utf-8"))
        model = run.Model(run.CACHE) if args.ai else None
        # The free quota of the AI does not allow several questions at once.
        with ThreadPoolExecutor(1 if args.ai else 3) as pool:
            results = list(pool.map(lambda link: check(link, client, model), links))
    print(report(results, args.ai), end="")
    if args.details:
        args.details.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return int(any(result["error"] for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
