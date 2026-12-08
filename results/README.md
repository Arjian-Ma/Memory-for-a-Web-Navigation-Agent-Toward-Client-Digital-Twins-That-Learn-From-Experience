# Results

Summaries of every run reported in the paper. Each `summary.json` lists every task with its attempts: verdict
(pass or fail), steps, tokens, model calls, time, how the run ended, and, with memory on, the planning case and the
plan. Every number in the paper is computed from these files; no browser or model is needed to recompute them.

```bash
scripts/use_paper_data.sh                    # copies these folders into runs/, where the scripts read them
.venv/bin/python scripts/repeat_report.py    # -> runs/repeats-2026-11-23/report.md and summary.json
.venv/bin/python scripts/ab_test.py          # -> runs/repeats-2026-11-23/ab_test.md and ab_test.json
```

Pass rates, steps, tokens and task counts match the paper. Two small differences to expect:

- The p-values and intervals come from random resampling, so `ab_test.py` can differ from the paper in the last
  digit (for example p = 0.025 instead of 0.026 for the held-out pass rate).
- Runs at the 40-step limit: the paper counts runs that took 40 steps (179 with memory off, 83 with memory on);
  `report.md` counts runs stopped by the limit (177 and 83), because two memory-off runs reached step 40 and then
  ended another way.

## Which file backs which part of the paper

| In the paper | Files |
| --- | --- |
| Table 1 (main results), Table 3 (difficulty), Figures 1–4, Tables C1–C5 | The round folders below, summarised in `repeats-2026-11-23/report.md` and `summary.json` |
| Table 2 (paired permutation tests) | `repeats-2026-11-23/ab_test.md`, `ab_test.json` |
| Table 4 and Figure 5 (the same task 50 times) | `repeats-2026-11-23/pressure/same/` |
| Table 5 (50 rewordings) | `repeats-2026-11-23/pressure/paraphrase/` |
| Figure 6 (held-out runs by what memory found) | The planning case of each memory-on attempt in the round folders |
| Table 6 and Figure 7 (eBay) | `repeats-2026-11-23/ebay-off-1/`, `repeats-2026-11-23/ebay-on-1/` |

`pressure/similar/` holds a third pressure test (30 tasks similar to v3-043) that the paper does not report.

## The main evaluation: where each round is

| Tasks | Condition | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | --- | --- | --- | --- | --- |
| 200 new tasks (v4: 100 seen, 100 held-out) | Memory off | `redesign-batch-2026-11-20_16-30-07-40179`, `redesign-batch-2026-11-20_20-42-39-86c89` | `off-2` | `off-3` | `off-4` |
| 200 new tasks | Memory on | `redesign-batch-2026-11-20_20-51-39-ce321`, `redesign-batch-2026-11-20_23-03-36-281f1` | `on-2` | `on-3` | `on-4-retry-seen`, `on-4-retry-heldout`, `on-4-retry-heldout-a` |
| 50 original tasks (v3, all seen) | Memory off | `v3-off-1` | `v3-off-2` | `v3-off-3` | `v3-off-4` |
| 50 original tasks | Memory on | `v3-on-1` | `v3-on-2` | `v3-on-3` | `v3-on-4` |

Folders other than the round-1 batches are under `repeats-2026-11-23/`. When a round has two folders, the later
one overrides the earlier one for the tasks it reran. Runs that stopped on an OpenAI server error or a missed
Amazon sign-in say nothing about the agent and are left out (`scripts/repeat_data.py`).

- **Memory off** runs were saved into memory (`learn: true`). **Memory on** runs read a frozen copy of memory with
  every held-out task removed, and a site map built without held-out runs; they saved nothing (`learn: false`).
- **`on-4`** ran with an empty task-memory copy after the disk filled on 24 Nov 2026, so it is a site-map-only run,
  not memory on. It is kept for reference and is not used; round 4 of memory on is the three `on-4-retry-*` folders.
- **eBay:** `ebay-on-1/summary.json` is the memory-on result in the paper (it counts the second attempt for five
  tasks); `summary.full-history.json` keeps every attempt, and the `ebay-on-*-retry-*` folders hold those reruns.

## Not included

Each run's full trace (`trace.json`), model prompts and final screenshot, about 13 GB in all, and the run logs.
They stay in the original project folder (`Week_7/browser-agent/runs/`).
