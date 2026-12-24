"""Load check: 20 analyses in a row on a server as small as Render's free plan.

Not collected by pytest. GitHub and Gemini are faked, so nothing leaves the machine
and no quota is spent. From `backend/`, on Linux with systemd:

    python tests/load_20.py prepare <folder with skills> <work folder>
    systemd-run --user --scope -p CPUQuota=10% -p MemoryMax=512M -p MemorySwapMax=0 \\
        python tests/load_20.py serve <work folder>
    python tests/load_20.py run <work folder>        # in another terminal

The folder with skills is, for example, `skills/` of a clone of anthropics/skills.
FAKE_GEMINI_SECONDS sets how long the fake model takes to answer (5).
"""

import hashlib
import io
import json
import os
import pickle
import sys
import tarfile
import threading
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

PORT = 8433
BASE = f"http://127.0.0.1:{PORT}"
MODE = "100644"
GITHUB_SECONDS = 0.2


def prepare(skills: Path, work: Path) -> None:
    tree, buffer = [], io.BytesIO()
    folders = set()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path in sorted(p for p in skills.rglob("*") if p.is_file()):
            name = f"skills/{path.relative_to(skills).as_posix()}"
            data = path.read_bytes()
            sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            tree.append(
                {"path": name, "mode": MODE, "type": "blob", "sha": sha, "size": len(data)}
            )
            parts = name.split("/")[:-1]
            folders.update("/".join(parts[: i + 1]) for i in range(len(parts)))
            info = tarfile.TarInfo(f"repo/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    tree += [
        {"path": name, "mode": "040000", "type": "tree", "sha": "0" * 40}
        for name in sorted(folders)
    ]
    work.mkdir(parents=True, exist_ok=True)
    listing = json.dumps({"truncated": False, "tree": tree}).encode()
    (work / "repo.pickle").write_bytes(pickle.dumps((listing, buffer.getvalue())))
    names = sorted(p.name for p in skills.iterdir() if (p / "SKILL.md").is_file())
    (work / "skills.json").write_text(json.dumps(names))


def install() -> None:
    """Answer every request that would leave the machine, in this process."""
    if getattr(httpx.HTTPTransport, "_faked", False):
        return
    listing, archive = pickle.loads((Path(os.environ["FAKE_DIR"]) / "repo.pickle").read_bytes())
    model_seconds = float(os.environ.get("FAKE_GEMINI_SECONDS") or 5)

    def answer(data: bytes, status: int = 200) -> httpx.Response:
        return httpx.Response(status, stream=httpx.ByteStream(data))

    def handle(transport, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host == "api.github.com":
            time.sleep(GITHUB_SECONDS)
            if "/commits/" in path:
                ref = path.rpartition("/")[2]
                return answer(hashlib.sha1(ref.encode()).hexdigest().encode())
            return answer(listing)
        if host == "github.com":
            time.sleep(GITHUB_SECONDS)
            return answer(archive)
        if host == "generativelanguage.googleapis.com":
            time.sleep(model_seconds)
            return answer(_gemini(json.loads(request.read())))
        return answer(b"", 404)

    httpx.HTTPTransport.handle_request = handle
    httpx.HTTPTransport._faked = True


def _gemini(body: dict) -> bytes:
    schema = body["generationConfig"]["responseSchema"]
    if "summary" in schema["properties"]:
        reply = {"summary": "Does its task.", "quote": "", "instructions": []}
    else:
        text = body["contents"][0]["parts"][0]["text"]
        data = json.loads(text[text.index("\n") + 1 : text.rindex("\n")])
        reply = {
            "actions": [
                {"id": a["id"], "reason": "Needed.", "fits_promise": True, "protects_secret": False}
                for a in data["actions"]
            ]
        }
    part = {"text": json.dumps(reply)}
    return json.dumps(
        {"candidates": [{"finishReason": "STOP", "content": {"parts": [part]}}]}
    ).encode()


def job(link: str, **options):
    """The real job, with the fakes of the process that runs it."""
    from app.worker import analyze_link

    install()
    return analyze_link(link, **options)


def serve(work: Path) -> None:
    os.environ.update(
        FAKE_DIR=str(work),
        GEMINI_API_KEY="fake-key",
        GEMINI_MODELS="fake-model",
        GITHUB_TOKEN="",
        RENDER="true",  # visitors are told apart by the header of Render's proxy
    )
    install()
    import uvicorn

    import load_20  # by name, so that the worker process can import the job
    from app import main

    main.JOB = load_20.job
    uvicorn.run(main.app, host="127.0.0.1", port=PORT, proxy_headers=False)


# --- the client --------------------------------------------------------------


def link(skill: str, ref: str) -> str:
    return f"https://github.com/octo/skills/tree/{ref}/skills/{skill}"


def post(client: httpx.Client, address: str, ref: str, skill: str):
    started = time.monotonic()
    response = client.post(
        f"{BASE}/analyze",
        json={"link": link(skill, ref)},
        headers={"CF-Connecting-IP": address},
    )
    return response, time.monotonic() - started


def run(work: Path) -> None:
    skills = json.loads((work / "skills.json").read_text())
    with httpx.Client(timeout=400, trust_env=False) as client:
        began = time.monotonic()
        while True:
            try:
                client.get(f"{BASE}/health").raise_for_status()
                break
            except httpx.HTTPError:
                time.sleep(0.5)
        print(f"health after {time.monotonic() - began:.1f}s of waiting")

        failed = 0
        print("20 analyses in a row, one visitor:")
        for number in range(20):
            skill = skills[number % len(skills)]
            response, took = post(client, "203.0.113.1", f"r{number}", skill)
            ok = response.status_code == 200 and response.json()["ai_ran"]
            failed += not ok
            health = client.get(f"{BASE}/health").status_code
            print(f"  {number + 1:2} {skill:22} {response.status_code} {took:6.1f}s health {health}")

        response, took = post(client, "203.0.113.1", "r0", skills[0])
        print(f"same skill and commit again: {response.status_code} {took:.1f}s")
        response, took = post(client, "203.0.113.1", "fresh", skills[0])
        print(
            f"a 21st new one from the same visitor: {response.status_code} "
            f"Retry-After {response.headers.get('retry-after')}"
        )

        print("8 at once, from 8 visitors, 4 of them for the same skill:")
        results = [None] * 8

        def one(number: int) -> None:
            ref = "same" if number < 4 else f"burst{number}"
            response, took = post(client, f"198.51.100.{number}", ref, skills[1])
            results[number] = f"  {ref:8} {response.status_code} {took:6.1f}s"

        threads = [threading.Thread(target=one, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        print("\n".join(results))
        print(f"health {client.get(f'{BASE}/health').status_code}")
        print(f"failed in the 20 in a row: {failed}")


if __name__ == "__main__":
    command, *paths = sys.argv[1:]
    {"prepare": prepare, "serve": serve, "run": run}[command](*map(Path, paths))
