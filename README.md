# Quizzy

A small private quiz for friends and family. FastAPI + SQLite + one HTML page, behind a Cloudflare Tunnel.

## Setup

For the homeserver with hourly auto-updates from GitHub, follow [deploy/README.md](deploy/README.md) instead.

1. `docker compose up -d --build` (app listens on port 8080)
2. In your existing Cloudflare tunnel (Zero Trust → Networks → Tunnels → your tunnel → Public hostname), add a hostname
   pointing to the app: `http://localhost:8080` if cloudflared runs directly on the server,
   or `http://<server-LAN-IP>:8080` if cloudflared runs in its own Docker container.
3. Generate questions with your own Claude account. On the server (outside Docker), with the
   [Claude CLI](https://code.claude.com) installed and logged in (`claude`, then `/login`), in this folder:
   `python3 generate.py --per-category 10`
   Edit `quiz_config.md` first (directions + categories). It uses Haiku, needs only Python's standard library,
   and writes to `data/quiz.db`, the same file the container reads. Run it again any time to add more;
   it tells the model which questions already exist.
   Or press "Add 100 new questions" in the app: the server's cron job runs the same thing
   (see [deploy/README.md](deploy/README.md)).

New questions get a difficulty (easy / medium / hard) from Haiku. To rate questions that don't have one yet
(e.g. ones generated before this existed), run `python3 generate.py --rate`.

## Data

Everything is in one SQLite file, `data/quiz.db`: table `questions` (category, question, options, correct index,
explanation, 👍/👎/skip counts) and table `plays` (who answered which question, right/wrong/skip, when).
Back it up by copying the file.

**Keep it private:** the app has no login. Put a Cloudflare Access application (Zero Trust → Access → Applications,
"One-time PIN" with your family's emails) in front of the hostname.

## Playing

- No sign-in: each device gets a random player ID automatically. Questions you've answered or skipped on that device aren't repeated until you've seen them all.
- 👍 / 👎 / Skip are shared votes: liked questions and categories come up more often, disliked/skipped ones less.
- **Share to Claude** opens the iOS share sheet (pick the Claude app); **Open in Claude** opens claude.ai with the prompt prefilled.
  The prompt lives at the top of the script in `app/static/index.html` (rebuild after editing).

## Dev

`pip install -r requirements.txt && python test_app.py` · run locally: `uvicorn app.main:app --reload`
