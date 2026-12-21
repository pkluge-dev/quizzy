# Quizzy

A small private quiz for friends and family. FastAPI + SQLite + one HTML page, behind a Cloudflare Tunnel.

## Setup

1. `cp .env.example .env` and fill in:
   - `ANTHROPIC_API_KEY`: from console.anthropic.com (used only for generating questions).
   - `TUNNEL_TOKEN`: Cloudflare Zero Trust → Networks → Tunnels → Create tunnel (cloudflared) → copy the token.
     In the tunnel's *Public hostname*, point your hostname to `http://app:8000`.
2. `docker compose up -d --build`
3. Generate questions (edit `quiz_config.md` first: directions + categories):
   `docker compose exec app python generate.py --per-category 10`
   Run it again any time to add more; it tells the model which questions already exist.

**Keep it private:** the app has no login. Put a Cloudflare Access application (Zero Trust → Access → Applications,
"One-time PIN" with your family's emails) in front of the hostname.

## Playing

- Each player enters a name (stored on the device). Questions you've answered or skipped aren't repeated until you've seen them all.
- 👍 / 👎 / Skip are shared votes: liked questions and categories come up more often, disliked/skipped ones less.
- **Share to Claude** opens the iOS share sheet (pick the Claude app); **Open in Claude** opens claude.ai with the prompt prefilled.
  The prompt lives at the top of the script in `app/static/index.html` (rebuild after editing).

## Dev

`pip install -r requirements.txt && python test_app.py` · run locally: `uvicorn app.main:app --reload`
