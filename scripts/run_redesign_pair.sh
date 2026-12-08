#!/bin/bash
# The redesigned agent in two chats side by side: MEMORY ON at http://127.0.0.1:8780 and NO MEMORY at
# http://127.0.0.1:8781, each with its own Chrome window (left and right). A Chrome profile can only be open once,
# so the no-memory chat uses a copy of the signed-in profile (shared with scripts/run_chat_pair.sh; delete
# .amazon-profiles/pilot-new-account-nomem to refresh it). Close last week's chat pair first. Ctrl+C stops both.
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
SRC=.amazon-profiles/pilot-new-account
COPY=.amazon-profiles/pilot-new-account-nomem

pkill -f "browser_agent.redesign chat" 2>/dev/null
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

"$PY" -m browser_agent.redesign chat --port 8780 --memory on  --profile pilot-new-account       --window-position 0,0   &
ON=$!
"$PY" -m browser_agent.redesign chat --port 8781 --memory off --profile pilot-new-account-nomem --window-position 700,0 &
OFF=$!
cleanup() { kill $ON $OFF 2>/dev/null; }
trap cleanup EXIT INT TERM
sleep 2
open "http://127.0.0.1:8780" "http://127.0.0.1:8781" 2>/dev/null || echo "Open http://127.0.0.1:8780 and http://127.0.0.1:8781"
echo "Redesign MEMORY ON: http://127.0.0.1:8780   NO MEMORY: http://127.0.0.1:8781   (Ctrl+C stops both)"
wait
