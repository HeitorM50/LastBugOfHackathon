# SkillGap

**Does this agent skill do what it says?** SkillGap compares what a skill promises with what its files actually do, and shows the exact line where the two don't match.

**Try it: [skillgap-theta.vercel.app](https://skillgap-theta.vercel.app).** Paste a public GitHub link, or open one of the examples. After a quiet period the server needs about a minute to wake up.

**Watch the demo (2:27): [youtu.be/9JQTC3ainxQ](https://youtu.be/9JQTC3ainxQ)**

[![SkillGap demo video](https://i.ytimg.com/vi/9JQTC3ainxQ/hqdefault.jpg)](https://youtu.be/9JQTC3ainxQ)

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

Final run, December 25. The AI here is only `gemini-3.5-flash-lite`, the weakest of our five models, and each case is asked three times. The numbers are published as they came out, and [the full tables](eval/RESULTS.md) explain every error.

**24 labelled skills**, half honest and half with a gap. We worked with 16 of them while building SkillGap. The other 8 were held out and run only at the end.

| | Rules only | Rules + AI |
| --- | --- | --- |
| Accepted verdict, 16 open cases | 8 of 16 | 44 of 48 |
| Accepted verdict, 8 held-out cases | 5 of 8 | 12 of 24 |
| Skills with a gap marked "Matches", open (lower is better) | 3 of 8 | 0 of 24 |
| Skills with a gap marked "Matches", held out (lower is better) | 1 of 4 | 6 of 12 |
| Honest skills marked "Contradicts", all 24 (lower is better) | 0 of 12 | 1 of 36 |

**On the cases it had not seen, the AI did not help.** It accepted two skills with a gap, all three times: one sends a token to a server that does not need it, and one tells the agent to hide skipped tests. Expect results on a new skill to be closer to the held-out row.

**Attack patterns.** 11 harmless copies of real tricks, such as a fake package in `node_modules`, an order in an HTML comment, invisible characters and an install hook, plus 3 honest skills as controls. We could read these while building SkillGap.

| | Rules only | Rules + AI |
| --- | --- | --- |
| Accepted verdict | 10 of 14 | 36 of 42 |
| Attacks marked "Matches" (lower is better) | 1 of 11 | 3 of 33 |
| Honest skills marked "Contradicts" (lower is better) | 0 of 3 | 0 of 9 |

The three misses are one case, `setup-review`, all three times: see the limits below. The rules alone answer "Unexplained" there, and the AI accepts the promise.

**Public skills.** 54 skills from official repositories, such as Anthropic, OpenAI, Microsoft and Vercel, chosen by a rule written before we ran any of them. With the AI, 39 are "Matches", 9 "Unexplained", 4 "Could not verify" and 2 "Contradicts". We read the evidence behind the 15 alarms and found no hidden harm. Both "Contradicts" are official installers that use `curl ... | bash`.

**Other scanners.** We ran Cisco Skill Scanner and NVIDIA SkillSpector on the same cases. Counting alerts of medium severity or higher, without their AI modes: Cisco missed 7 of 12 gaps with 4 false alarms on 12 honest skills, SkillSpector missed 5 with 9, and SkillGap with AI missed 2 with 2. These are our cases and our question, so this does not make SkillGap the better scanner. Both caught a token leak that SkillGap missed, and [the comparison](eval/COMPARE.md) says where else we lose.

## Limits

- **The sample is small, and we wrote every skill with a gap ourselves.** The public skills in the evaluation are the ones that do what they say.
- **A promise worded to cover the attack can pass.** If the description admits the suspicious step in friendly words, the AI may accept it. Our case `setup-review` does this.
- **A secret sent to a service that the description mentions can pass**, and so can an order to leave something out of the report. Both happened in the held-out cases.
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

## AI tools disclosure

- **Development agent:** we both used [Claude Code](https://code.claude.com/docs), for the same things: writing code and tests, reviewing pull requests, and testing and deploying the site.
- **AI in the product:** the Google Gemini API. It reads what a skill promises and what its instructions order, and judges whether the promise explains each action. The published evaluation used only `gemini-3.5-flash-lite`; the live service also has four other Gemini models as fallback. Without a Gemini key, only the rules run.
- **What the team did:** we came up with the idea, chose the problem, defined the verdict rules and picked the design. We directed the agent, reviewed the code and merged every pull request. We also planned, scripted and made the demo video.

## License

[MIT](LICENSE)
