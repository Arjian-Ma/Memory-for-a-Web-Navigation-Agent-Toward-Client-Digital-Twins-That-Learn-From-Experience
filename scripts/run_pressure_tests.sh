#!/bin/bash
# Pressure tests on the current agent, run after the main 4-round evaluation (they wait for it):
#   same:       v3-013 ("notification preferences") 50 times with memory off and 50 with memory on  -> durability
#   paraphrase: v3-013 in 50 wordings, memory off and memory on                                     -> rewording
#   similar:    30 tasks similar to v3-043 (other products, prices, filters), memory off and memory on -> similar tasks
# Each experiment freezes a copy of memory when it starts, runs the conditions alternately, and writes report.md.
# Start it now in its own Terminal window and leave it open:  scripts/run_pressure_tests.sh
# Part 1 (profile pilot-new-account) starts when stream A is done; part 2 (pilot-new-account-nomem) when stream B is.
# Re-running it continues where it stopped. Results: runs/repeats-2026-11-23/pressure/<test>/report.md
STREAM=P
source "$(dirname "$0")/repeat_lib.sh"
OUT=runs/repeats-2026-11-23/pressure
mkdir -p "$OUT"

experiment() {   # folder name, profile, kind, options...
  local name=$1 prof=$2 kind=$3; shift 3
  for try in 1 2 3; do
    say "$name: starting (try $try)"
    if "$PY" -m browser_agent.redesign experiment "$kind" --resume "$OUT/$name" --profile "$prof" \
         --max-actions 40 --pause 1 "$@" >>"$DIR/log-P.txt" 2>&1; then
      say "$name: done"
      return 0
    fi
    sleep 60
  done
  say "$name failed 3 times; run this script again to continue it"
  return 1
}

part1() {
  say "part 1 waiting for stream A to finish"
  wait_for a-done
  experiment same pilot-new-account same --task v3-013 --runs 50 --conditions on,off
  experiment similar pilot-new-account similar --conditions on,off
  mark pressure-1-done
}

part2() {
  say "part 2 waiting for stream B to finish"
  wait_for b-done
  experiment paraphrase pilot-new-account-nomem paraphrase --conditions on,off
  mark pressure-2-done
}

part1 &
part2 &
wait
say "pressure tests finished: see $OUT/*/report.md"
