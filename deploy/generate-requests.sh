#!/bin/sh
# Run by cron every minute (under flock): when the app asked for more questions (data/generate-request),
# runs generate.py here on the host, where the Claude CLI is logged in. The app shows "adding" while
# data/generate.running exists.
cd "$(dirname "$0")/.." || exit 1
rm -f data/generate.running  # we hold the lock, so a leftover one is from a run that died (e.g. a reboot)
[ -f data/generate-request ] || exit 0
mv data/generate-request data/generate.running
echo "$(date -Iseconds) adding 100 questions"
PATH="$HOME/.local/bin:$PATH" python3 generate.py --total 100
rm -f data/generate.running
