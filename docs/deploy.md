# Deployment and server limits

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

When both parts change, deploy the API first. The site works with an older API, but then it says "could not check" on every link that names a commit.

A merge does not update the site: run `npx vercel deploy --prod` again. A new `VITE_API_URL` also needs it. Preview addresses of Vercel can't call the API, because only the address in `CORS_ORIGINS` can.

The free plan of Render has 512 MB of memory and 0.1 CPU, and sleeps after 15 minutes without requests. The next visitor waits about a minute, and the site says so.

## Limits of the server

- A full report is kept in memory by repository, folder and commit (at most 200 reports and 16 MB), and the commit of a link is asked from GitHub every time. Reports without the AI, reports with a failed download and errors are not kept. A restart empties the cache, so the link of a report then runs a new analysis of the same commit, and the AI part can differ a little.
- A link that names a commit, like the link of a report, is checked against the repository, because GitHub also shows commits of forks at its address. It takes one more API call, and for a commit outside of the default branch also one request for the list of branches and tags, which is not an API call. The result is kept for 10 minutes, apart from the report. If GitHub does not answer in a few seconds, the report comes with "could not check". Links to a branch or tag take no extra call.
- Requests for the same commit at the same time share one analysis.
- Two analyses run at once. Six more can wait up to 20 s for a place, and then the answer is 503.
- One visitor address can start 20 new analyses and make 120 requests in 10 minutes, and then gets 429 with `Retry-After`. On Render the address is read from `CF-Connecting-IP`; `X-Forwarded-For` can be forged and is not used. Addresses stay in memory only.
- The log has one line per analysis with the seconds of each step and of each model, without links, file content or addresses.

`backend/tests/load_20.py` runs 20 analyses in a row with a fake GitHub and a fake Gemini under the memory and CPU of Render's free plan. The steps are at the top of the file.
