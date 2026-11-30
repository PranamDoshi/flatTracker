#!/usr/bin/env bash
# Start the flat tracker and open it in Firefox once the server answers.
# Needs uv (https://docs.astral.sh/uv/); it installs FastAPI on first run.
set -euo pipefail
cd "$(dirname "$0")"
URL=http://127.0.0.1:8765

# Poll in the background so the browser opens after the server is up; give up after ~15 s.
(for _ in $(seq 50); do
  if curl -s -o /dev/null "$URL"; then open -a Firefox "$URL" || open "$URL"; exit; fi
  sleep 0.3
done) &

exec uv run app.py
