#!/bin/sh
# Pulls the latest main from GitHub and redeploys the quiz, but only when something changed,
# CI passed for that commit, and the new version actually answers. A version that fails the check
# is rolled back and skipped until a newer commit arrives.
# Run from cron on the server; see deploy/README.md. Same approach as homeserver-dash.
set -eu
cd "$(dirname "$0")/.."

git fetch --quiet origin main
OLD=$(git rev-parse HEAD)
NEW=$(git rev-parse origin/main)
[ "$OLD" = "$NEW" ] && exit 0
# A commit that already failed here is not retried; the next push gets a fresh attempt.
[ "$(cat .deploy-failed 2>/dev/null)" = "$NEW" ] && exit 0

# Wait until GitHub Actions has passed for this exact commit (public repo: no token needed).
REPO=$(git remote get-url origin | sed -E 's#(\.git)?$##; s#.*github\.com[:/]##')
CI=$(curl -fsS "https://api.github.com/repos/$REPO/commits/$NEW/check-runs" | python3 -c '
import json, sys
runs = json.load(sys.stdin)["check_runs"]
if not runs or any(r["status"] != "completed" for r in runs): print("pending")
elif all(r["conclusion"] in ("success", "skipped", "neutral") for r in runs): print("success")
else: print("failure")')
if [ "$CI" != success ]; then
  echo "$(date -Is) $(git rev-parse --short "$NEW"): CI $CI, not deploying yet"
  exit 0
fi

deploy() {  # build and start the checked-out commit, then wait for it to report its own version
  export GIT_SHA
  GIT_SHA=$(git rev-parse --short HEAD)
  docker compose up -d --build --remove-orphans || return 1
  for _ in $(seq 30); do
    # Checked from inside the container, so it works even if the published port is removed.
    if [ "$(docker compose exec -T app python -c 'import json,urllib.request; print(json.load(urllib.request.urlopen("http://localhost:8080/api/health", timeout=3))["version"])' 2>/dev/null)" = "$GIT_SHA" ]; then
      return 0
    fi
    sleep 2
  done
  return 1
}

echo "$(date -Is) updating $(git rev-parse --short "$OLD") -> $(git rev-parse --short "$NEW")"
# --ff-only refuses to touch local edits on the server instead of overwriting them.
git merge --ff-only --quiet "$NEW"
if deploy; then
  rm -f .deploy-failed
  docker image prune -f >/dev/null
  echo "$(date -Is) running $(git rev-parse --short HEAD)"
else
  echo "$(date -Is) $(git rev-parse --short "$NEW") failed to build or start; rolling back"
  echo "$NEW" > .deploy-failed
  git reset --quiet --keep "$OLD"
  deploy || { echo "$(date -Is) ROLLBACK FAILED, check: docker compose ps / logs"; exit 1; }
  echo "$(date -Is) rolled back, running $(git rev-parse --short HEAD)"
  exit 1
fi
