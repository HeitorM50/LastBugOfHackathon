# SkillGap

SkillGap compares what an agent skill promises with what its files actually do, and shows the exact line where the two don't match.

Built for ForgeHacks, AI + Cybersecurity track. Work in progress.

## Structure

- `backend/`: FastAPI service that fetches a skill, extracts its actions and decides the verdict
- `frontend/`: React + Vite interface
- `eval/`: harmless test skills, expected labels and the evaluation script

## Run the API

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

`GET /health` answers when the server is up. Without a key the API still answers, with the rules only. Run a single uvicorn worker, because the limits are per process.

No file from an analyzed skill is ever executed.
