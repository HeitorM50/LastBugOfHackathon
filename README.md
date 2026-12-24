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

`GET /health` answers when the server is up. Without a key the API still answers, with the rules only and `"ai_ran": false`. Run a single uvicorn worker, because the limits are per process.

No file from an analyzed skill is ever executed.

## Run the site

From `frontend/`, with Node 22.12 or newer and the API running:

```bash
npm ci
npm run dev
```

It uses the API on `http://127.0.0.1:8410`. For another address, copy `.env.example` to `.env.local` and set `VITE_API_URL`. The four made-up examples work without the API.

## Deploy

| Part | Where | Address |
| --- | --- | --- |
| Site | Vercel, project `skillgap` | https://skillgap-theta.vercel.app |
| API | Render, service `skillgap-api` (`render.yaml`) | https://skillgap-api-hqoa.onrender.com |

To deploy from the start, the API goes first, because each part needs the address of the other.

1. **Render, the API.** At [dashboard.render.com](https://dashboard.render.com), click **New > Blueprint** and connect this repository, branch `main`. Render reads `render.yaml` and asks for three values:

   | Variable | Value |
   | --- | --- |
   | `GEMINI_API_KEY` | The Gemini key |
   | `GITHUB_TOKEN` | A fine-grained token with public repositories, read-only, and no other permission |
   | `CORS_ORIGINS` | `http://localhost:5173` for now |

   Click **Deploy Blueprint**, wait for **Live**, and copy the address of `skillgap-api`, like `https://skillgap-api-xxxx.onrender.com`. Open it with `/health` at the end: it must show `{"status":"ok"}`.

2. **Vercel, the site.** Upload it from a computer that is logged in to the Vercel account. The project is not connected to GitHub, so it does not matter who owns the repository or wrote the commits:

   ```bash
   cd frontend
   npx vercel link                             # choose the project skillgap
   npx vercel env add VITE_API_URL production  # only the first time: the Render address
   npx vercel deploy --prod
   ```

   Run it inside `frontend/`: any other folder would be published as it is. The build stops with a message if the variable is missing.

3. **Back to Render.** In `skillgap-api` > **Environment**, change `CORS_ORIGINS` to the address of the site, exactly as in the browser and without a path. Save and deploy.

4. **Check.** Open the site and analyze `https://github.com/anthropics/skills/tree/main/skills/pdf`. If it says "Partial check", the Gemini key is missing or out of quota. If it says that the server did not answer, compare `CORS_ORIGINS` and `VITE_API_URL` with the two addresses.

A merge does not update the site: run `npx vercel deploy --prod` again. A new `VITE_API_URL` also needs it. Preview addresses of Vercel can't call the API, because only the address in `CORS_ORIGINS` can.

The free plan of Render has 512 MB of memory and 0.1 CPU, and sleeps after 15 minutes without requests. The next visitor waits about a minute, and the site says so.
