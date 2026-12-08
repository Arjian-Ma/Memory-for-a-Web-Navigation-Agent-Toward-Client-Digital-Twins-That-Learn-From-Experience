#!/bin/bash
# Build the Amazon site map: harvest recorded runs, explore Amazon in Chrome, then summarise every visited page.
# Usage: scripts/build_site_map.sh [--fair] [--max-pages N] [--max-depth N] [--skip-explore]
#   --fair   a separate map (site_map/site_map_fair.sqlite3) that leaves out runs of the benchmark tasks, for
#            experiments; use it by setting SITE_MAP_DB=site_map/site_map_fair.sqlite3 when running them.
# Exploration opens the agent's Chrome profile (close the agent's Chrome window and the chats first). It only
# follows safe links and menus, pauses between pages, and stops if Amazon asks you to sign in.
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
DB=site_map/site_map.sqlite3; HARVEST=""; EXPLORE="--max-pages 200 --max-depth 3"; SKIP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --fair) DB=site_map/site_map_fair.sqlite3; HARVEST="--skip-task-runs" ;;
    --max-pages) EXPLORE="$EXPLORE --max-pages $2"; shift ;;
    --max-depth) EXPLORE="$EXPLORE --max-depth $2"; shift ;;
    --skip-explore) SKIP=1 ;;
    *) echo "Unknown option $1"; exit 1 ;;
  esac; shift
done
echo "Site map: $DB"
echo "Step 1/3: harvesting pages and clicks from recorded runs..."
"$PY" -m browser_agent.sitemap --db "$DB" harvest $HARVEST || exit 1
if [ -z "$SKIP" ]; then
  echo "Step 2/3: exploring Amazon (Ctrl+C stops; run again to continue where it left off)..."
  "$PY" -m browser_agent.sitemap --db "$DB" explore $EXPLORE
else
  echo "Step 2/3: exploration skipped."
fi
echo "Step 3/3: summarising visited pages..."
"$PY" -m browser_agent.sitemap --db "$DB" summarize
"$PY" -m browser_agent.sitemap --db "$DB" stats
