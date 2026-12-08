#!/bin/bash
# Two agent chats side by side: memory ON at http://127.0.0.1:8770 and NO MEMORY at http://127.0.0.1:8771.
# Each has its own Chrome window. A Chrome profile can only be open once, so the no-memory chat uses a copy
# of the signed-in profile (made the first time; delete .amazon-profiles/pilot-new-account-nomem to refresh it).
# Press Ctrl+C here to stop both.
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
SRC=.amazon-profiles/pilot-new-account
COPY=.amazon-profiles/pilot-new-account-nomem

pkill -f "browser_agent.web.chat_server" 2>/dev/null
sleep 1

if [ ! -d "$COPY" ]; then
  if pgrep -f "$PWD/$SRC" >/dev/null 2>&1; then
    echo "Close the agent's Chrome window first (the profile is in use), then run this again."; exit 1
  fi
  echo "Copying the signed-in browser profile for the no-memory chat (once; caches are skipped)..."
  rsync -a --exclude 'Cache' --exclude 'Code Cache' --exclude 'GPUCache' --exclude 'Service Worker/CacheStorage' \
        --exclude 'Singleton*' "$SRC/" "$COPY/" || exit 1
fi

mkdir -p runs/server-logs
STARTED=""
start_server() {  # name port
  if ! curl -sf -m 2 "http://127.0.0.1:$2/health" >/dev/null 2>&1; then
    "$PY" -m "browser_agent.memory.$1" >>"runs/server-logs/$1.log" 2>&1 &
    STARTED="$STARTED $!"
    for _ in $(seq 1 20); do curl -sf -m 1 "http://127.0.0.1:$2/health" >/dev/null 2>&1 && break; sleep 0.5; done
  fi
}
start_server action_memory_server 8765
start_server outcome_memory_server 8766

"$PY" -m browser_agent.web.chat_server --port 8770 --memory on  --profile pilot-new-account       --window-position 0,0   &
ON=$!
"$PY" -m browser_agent.web.chat_server --port 8771 --memory off --profile pilot-new-account-nomem --window-position 700,0 &
OFF=$!
cleanup() { kill $ON $OFF $STARTED 2>/dev/null; }
trap cleanup EXIT INT TERM
sleep 2
open "http://127.0.0.1:8770" "http://127.0.0.1:8771" 2>/dev/null || echo "Open http://127.0.0.1:8770 and http://127.0.0.1:8771"
echo "Memory ON: http://127.0.0.1:8770   NO MEMORY: http://127.0.0.1:8771   (Ctrl+C stops both)"
wait
