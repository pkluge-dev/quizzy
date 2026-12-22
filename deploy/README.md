# Deploying to the homeserver

Same setup as homeserver-dash: `update.sh` checks GitHub for new commits on `main`. When there are any and
[CI](../.github/workflows/ci.yml) has passed for them, it pulls them, rebuilds the container and checks that the
new version answers `/api/health`. If it doesn't, it rolls back to the previous commit and skips the bad one
until a newer commit arrives. A cron job runs it every hour, so everything pushed to `main` goes live within the hour.

## One-time setup (on the server)

1. **Clone and start it.** Create `data/` yourself first so it belongs to your user, not root; otherwise
   `generate.py` on the host can't write to the database.
   ```sh
   git clone https://github.com/pkluge-dev/quizzy.git ~/quizzy
   cd ~/quizzy && mkdir -p data
   docker compose up -d --build
   ```
2. **Join the tunnel network** so the shared `cloudflared` container can reach the app as `quizzy`.
   Create `~/quizzy/docker-compose.override.yml` (git-ignored, server only), then `docker compose up -d`:
   ```yaml
   services:
     app:
       networks:
         default:
         tunnel:
           aliases: [quizzy]

   networks:
     tunnel:
       external: true
   ```
3. **Schedule the update check** (`crontab -e`):
   ```
   30 * * * * flock -n /tmp/quizzy-update.lock $HOME/quizzy/deploy/update.sh >> $HOME/quizzy-update.log 2>&1
   ```
   To check what happened, run `tail ~/quizzy-update.log`.
   For the app's "Add 100 new questions" button, also add (it runs `generate.py` on the host, since the
   `claude` CLI and its login live there, not in the container):
   ```
   * * * * * flock -n /tmp/quizzy-generate.lock $HOME/quizzy/deploy/generate-requests.sh >> $HOME/quizzy-generate.log 2>&1
   ```
4. **Cloudflare:** in the tunnel's *Public hostname*, point your hostname at `HTTP` → `quizzy:8080`.
   Add a Cloudflare Access application for that hostname (allowed: your friends' and family's emails), since the
   app has no login of its own.

## Questions

The database is `~/quizzy/data/quiz.db`; it's never touched by updates. To add questions, run
`python3 generate.py` in `~/quizzy` (needs the `claude` CLI installed and logged in on the server), or generate
them elsewhere and copy `quiz.db` over. Back it up by copying the file.
