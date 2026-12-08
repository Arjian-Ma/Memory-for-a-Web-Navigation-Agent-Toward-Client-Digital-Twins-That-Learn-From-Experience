# Redesigned memory architecture

This package implements the "Amazon Agent Memory Redesign" doc, with the prompts from the "Amazon Agent Prompts" doc.
The current agent (`browser_agent/agents/amazon_agent.py`) is unchanged, so the two can be compared.

```
task ─► task filter agent ─► one of four planners ─► plan ─► decision agent ─► judge ─► learn
        (goal split, RAG,     same / explore /                (replay or decide        (code writes memory;
         LLM judge)           failure / similar                with the plan)           failures get a reflection)
```

| File | What it does | Model calls |
| --- | --- | --- |
| `filter_agent.py` | Splits the goal into ordered subgoals (patterns first), retrieves the top 5 earlier tasks (BM25), labels them same / similar / unrelated, picks the scenario | judge: 1; goal split: only when no pattern fits |
| `planners.py` | Same-task (copy the shortest stored route), exploration (site-map pick + shortest route), failure (new target, pages to avoid), similar-task (follow / adapt / explore per step); product searches start with the search box | 0 (same) or 1 |
| `tracker.py` | Matches the plan's next step to the current page, replays it when allowed, notices leaving the route, re-plans by graph search | 0 |
| `agent.py` | The decision loop: the current browser layer, safety checks and in-run guards; the plan is one `plan` field; every action names its control's label | 1 per non-replayed step |
| `reflect.py` | After a failure: failing step, cause and a 3-sentence reflection from the recorded execution results | 1 per failure |
| `learn.py` | After the judge: pass → Successful Task DB, failure → Failed Task DB, replay counts, new clicks into the site map | — |
| `stores.py` | `redesign_memory/tasks.sqlite3`: tables `successes` and `failures` (the Website DB is `site_map/site_map.sqlite3`) | — |
| `build.py` | Fills the task DBs from the runs already recorded in `action_memory/` | 0, or 1 per failure with `--reflect` |
| `aliases.json` | Addresses that show the same page; add a group only after checking it in a browser | — |

Memory off uses the same decision loop with `prompts.DECISION_BASE` only: no plan, no knowledge of Amazon beyond
the price-slider rule, and the `OPENAI_API_KEY_NO_MEMORY` key when it is set.

## Commands

```bash
# 1. Build the task DBs from recorded runs (seconds; no model). Add --reflect to rewrite failure reflections.
.venv/bin/python -m browser_agent.redesign build
.venv/bin/python -m browser_agent.redesign stats

# 2. Offline check, no browser: scenario and plan per task, and whether fixed targets are right.
.venv/bin/python -m browser_agent.redesign plan                 # with each task's own records (scenario 1 mostly)
.venv/bin/python -m browser_agent.redesign plan --hold-out      # as if every task were new (planners 2-4)

# 3. Run tasks in the browser, judge them, learn (memory on) or not (memory off).
.venv/bin/python -m browser_agent.redesign run --memory on  --ids v3-013,v3-043,v3-046
.venv/bin/python -m browser_agent.redesign run --memory off --start 1 --end 50

# 4. Chat UI with the redesigned agent (the current one stays on port 8770).
.venv/bin/python -m browser_agent.redesign chat --memory on --port 8771 --open

# 5. Memory on and memory off side by side, two chats and two Chrome windows (ports 8780 and 8781).
scripts/run_redesign_pair.sh          # or double-click scripts/Redesign chat pair.command
```

`run` writes `runs/redesign-batch-*/summary.json` with, per attempt: verdict, scenario, plan mode, decisions,
decision and planning model calls, tokens, replayed steps, re-plans, where the agent left the plan, and where a
replayed route broke. Each run's `trace.json` also holds the filter result and the plan.

## Choices made in the code

- **Replay check:** in replay mode, code takes a step only when its page and control are on screen; when they are
  not, the model decides with the plan (it can adapt, or ask for `plan_status: "replan"`).
- **Scenario order:** a same-task pass gives 1; otherwise a same task that only failed gives 3; otherwise similar
  passes give 4; otherwise 2.
- **Cart and product-choice tasks** are never "same", even if the judge says so.
- **Retiring a route:** after 3 broken replays at the same step.
- **Chat runs** are not judged, so they are not learned.

## Experiments

```bash
# 1. Same task, repeated: v3-013 50 times with memory on and 50 times without (runs alternate on/off).
.venv/bin/python -m browser_agent.redesign experiment same --task v3-013 --runs 50

# 2. The same task in 50 wordings (tasks/redesign_experiments/paraphrases_v3-013.json), memory on and off.
.venv/bin/python -m browser_agent.redesign experiment paraphrase

# 3. 30 tasks similar to v3-043 (tasks/redesign_experiments/similar_v3-043.json), memory on and off.
.venv/bin/python -m browser_agent.redesign experiment similar

# Before a long run: which scenario each task would get, without a browser (model calls only).
.venv/bin/python -m browser_agent.redesign experiment paraphrase --plan-only

# Continue an interrupted experiment.
.venv/bin/python -m browser_agent.redesign experiment same --resume runs/redesign-exp-same-<time>
```

Each experiment copies the task memory into its folder (`memory.sqlite3`) and leaves the main memory unchanged; every
run sees the same memory unless `--learn` is given. Options: `--conditions on` (memory on only), `--runs N`,
`--max-actions` (default 40), `--max-actions-off` (a separate limit for memory-off runs), `--pause` seconds between runs. The folder holds `results.jsonl` (one line per run),
`summary.json` and `report.md` with pass rates and 95% intervals, scenarios, replay and re-plan counts, and the
failed runs; for rewordings also whether the filter agent labelled the stored task "same".
