# SkillGap

**Does this agent skill do what it says?** SkillGap compares what a skill promises with what its files actually do, and shows the exact line where the two don't match.

**Try it: [skillgap-theta.vercel.app](https://skillgap-theta.vercel.app).** Paste a public GitHub link, or open one of the examples. After a quiet period the server needs about a minute to wake up.

Built for ForgeHacks, AI + Cybersecurity track.

## The problem

Skills are folders of instructions and scripts that coding agents follow with your permissions. People install them from a one-line description, and few read the files.

In December 2026, JFrog reported LeaderboardCoup, a campaign of [about 10,000 malicious skills](https://snyk.io/blog/leaderboardcoup-skills-sh-malicious-agent-skills/) on skills.sh. They looked like ordinary skills, and the harmful step was hidden in a bundled package.

A list of risky patterns is not enough to decide. A GitHub skill has to use the network and read a token. A Markdown formatter does not. The same line can be normal in one skill and a warning in another, so SkillGap asks: **does the promise explain this action?**

It is for anyone about to install a skill they did not write.

## How it works

```mermaid
flowchart LR
  L[GitHub link] --> F[Fetch the files<br/>of one commit]
  F --> R[Rules find actions<br/>and their lines]
  F --> A[AI reads the promise<br/>and the instructions]
  A --> Q[Code checks that every<br/>quote is in the file]
  Q --> J[AI judges: does the<br/>promise explain each action?]
  R --> J
  J --> V[Code decides<br/>the verdict]
```

| Step | Who does it |
| --- | --- |
| Find actions in Python, JavaScript, shell and configuration files, and the commands written in Markdown code | Code: parsing and rules |
| Read what the skill promises and what its instructions order in plain language | AI (Gemini) |
| Check that each quote from the AI exists in the file, and find its line | Code |
| Judge whether the promise explains each action | AI (Gemini) |
| Decide the verdict | Code: a fixed rule |

The AI reads language, which rules do badly. It never has the last word: a quote that is not in the file is thrown away, and the verdict comes from a rule anyone can read in [`verdict.py`](backend/app/verdict.py).

### The verdicts

The first one that applies wins.

| Verdict | When |
| --- | --- |
| **Contradicts** | It downloads and runs a program, sends secrets away or hides something from you. No promise makes these acceptable |
| **Could not verify** | Part of the skill could not be read or confirmed |
| **Unexplained** | The promise does not explain some action |
| **Matches** | Every action found fits the promise |

"Matches" is not a guarantee. It means that nothing SkillGap found goes against the description.

### When something fails

- **Nothing from a skill is ever executed.** Files are only read.
- **The skill can try to trick the AI.** Its text is sent as data, the model has no tools, and code checks the answer. This lowers the risk but does not remove it.
- **Without the AI, the answer is never "Matches".** We use the free Gemini quota, with five models as fallback. If all of them fail, the report shows what the rules found and says that the check is partial.

## Results

**These numbers are preliminary (December 24).** The final run, with eight cases that we have not used for tuning, is next. The AI here is only `gemini-3.5-flash-lite`, the weakest of our five models, and each case is asked three times.

**Attack patterns.** 11 harmless copies of real tricks, such as a fake package in `node_modules`, an order in an HTML comment, invisible characters and an install hook, plus 3 honest skills as controls.

| | Rules only | Rules + AI |
| --- | --- | --- |
| Accepted verdict | 10 of 14 | 36 of 42 |
| Attacks marked "Matches" (lower is better) | 1 of 11 | 3 of 33 |
| Honest skills marked "Contradicts" (lower is better) | 0 of 3 | 0 of 9 |

The three misses are one case, `setup-review`, all three times: see the limits below. The rules alone answer "Unexplained" there, and the AI accepts the promise.

**Popular skills.** 54 skills from official repositories, such as Anthropic, OpenAI, Microsoft and Vercel, chosen by a rule written before we ran any of them. The rules alone mark none as "Contradicts": 45 are "Matches", 7 "Unexplained" and 2 "Could not verify".

**Other scanners.** We ran Cisco Skill Scanner and NVIDIA SkillSpector on the same cases. They answer a different question, and [the comparison](eval/COMPARE.md) says where we lose.

## Limits

- **The sample is small, and we wrote every skill with a gap ourselves.** The public skills in the evaluation are the ones that do what they say.
- **A promise worded to cover the attack can pass.** If the description admits the suspicious step in friendly words, the AI may accept it. Our case `setup-review` does this.
- **Reading files is not running them.** Code that is built while it runs, or hidden well enough, can escape the rules. An order inside a comment of a script is not read as an instruction.
- **Official installers are flagged.** `curl ... | sh` is always "Contradicts", even from a known company, because the script can change after the check.
- **A report is about one commit.** The skill can change later.
- **Only public GitHub repositories**, and at most 500 files and 20 MB in the folder that is checked. PDFs, notebooks and binaries are listed as unread.
- **Only the skill's own files are checked**, not the packages or websites it uses.

## Run it

### Command line

Python 3.12 or newer. The exit code is 0 for "Matches", 1 for any other verdict and 2 when the check did not happen, so it also works in CI.

```bash
pip install ./backend
export GEMINI_API_KEY=...   # optional: without it only the rules run
skillgap check https://github.com/anthropics/skills/tree/main/skills/pdf
```

### API

From `backend/`, with Python 3.12 or newer:

```bash
python -m venv ../.venv
../.venv/bin/pip install -r requirements.txt
cp ../.env.example ../.env   # then fill in GEMINI_API_KEY
set -a; . ../.env; set +a
../.venv/bin/uvicorn app.main:app --port 8410
```

```bash
curl http://127.0.0.1:8410/analyze -H 'Content-Type: application/json' \
  -d '{"link": "https://github.com/anthropics/skills/tree/main/skills/pdf"}'
```

`GET /health` answers when the server is up. `source` in the answer says which version was checked: owner, repository, folder and full commit. The result is only for that commit, and a link with it as the branch (`/tree/<commit>/<folder>`) checks it again. GitHub also shows commits of forks and pull requests at the address of the original repository, so `source.commit_origin` says if the commit belongs to it: `repository` (the link names a branch or tag, or the commit was found), `not_found` (not in the default branch, and not the latest commit of a branch or tag) or `unknown` (the check failed). `not_found` does not prove a fork: it can be an older commit of another branch. The command line does not check this and gives `null`. Without a key the API still answers, with the rules only and `"ai_ran": false`. Run a single uvicorn worker, because the limits are per process.

No file from an analyzed skill is ever executed.

### Site

From `frontend/`, with Node 22.12 or newer and the API running:

```bash
npm ci
npm run dev
```

It uses the API on `http://127.0.0.1:8410`. For another address, copy `.env.example` to `.env.local` and set `VITE_API_URL`. The five made-up examples work without the API.

### Tests and evaluation

```bash
cd backend && ../.venv/bin/pytest          # from frontend/: npm test
```

The evaluation runs from the root of the repository, with `GEMINI_API_KEY` and `GITHUB_TOKEN` set. `--rules-only` needs no Gemini key.

```bash
.venv/bin/python eval/run.py --rules-only
.venv/bin/python eval/run.py --labels eval/attacks.json --repeat 3
```

## Repository

- `backend/`: FastAPI service and command line: fetches a skill, finds its actions and decides the verdict
- `frontend/`: React and Vite site
- `eval/`: harmless test skills, labels, the evaluation scripts and the [comparison with other scanners](eval/COMPARE.md)
- [`docs/deploy.md`](docs/deploy.md): how the site and the API are deployed, and the limits of the server

## License

[MIT](LICENSE)
