# Memory for a Web Navigation Agent

**Toward client digital twins that learn from experience**

[Paper, 12 pages (PDF)](paper/Memory_Web_Agent_Paper_12pages.pdf) · [Full paper with appendices (PDF)](paper/Memory_Web_Agent_Paper.pdf) · [Poster (PDF)](paper/Memory_Agent_Poster_36x24.pdf) · [Demo videos](media/) · [Results](results/)

A web navigation agent that works on amazon.com in a real Chrome browser. Its language model (gpt-4o-mini) never
changes; the harness around it keeps a **procedural memory** of its own past runs: which route each task took, where
failed runs went wrong, and how the website's pages connect. Before each task, a filter finds related past tasks and
a planner replays a stored route, adapts a similar task's route, or plans one through a map of the site.

On 250 amazon.com tasks, each run four times with memory off and four times with memory on (2,000 runs), memory
raised the pass rate from **63.8% to 81.3%** and cut the average run from **14.2 to 9.2 steps**, with 39% fewer
tokens (paired permutation test, p < 0.001 for both).

![Agent architecture](docs/figures/architecture.png)

## Results

| Tasks | Measure | Memory off | Memory on | Change | p |
| --- | --- | --- | --- | --- | --- |
| All 250 | Pass rate | 63.8% | 81.3% | +17.5 points | < 0.001 |
| All 250 | Steps per run | 14.2 | 9.2 | −5.1 | < 0.001 |
| Seen (150) | Pass rate | 62.3% | 85.5% | +23.2 points | < 0.001 |
| Held-out (100, never stored in memory) | Pass rate | 66.0% | 75.0% | +9.0 points | 0.026 |
| All 250 | Tokens per run | 228k | 140k | −39% | |
| All 250 | Runs that hit the 40-step limit | 179 | 83 | | |

Other findings (see the paper for details):

- **Consistency:** tasks passing all 4 of their runs rose from 102 to 171; tasks passing none fell from 37 to 22.
- **Durability:** the same task run 50 times with memory on passed 50/50, in 3 steps each; memory off passed 0/20.
- **Rewordings:** memory on passed 48 of 50 rewordings of that task.
- **Transfer to new tasks:** held-out runs that found a similar seen task passed 81.5% against 70.9% without memory.
- **Difficulty:** the gain grows with difficulty; hard tasks rose from 53.5% to 77.3%.
- **Another website:** on 50 eBay tasks, memory built on Amazon passed 23 against 18 (p = 0.063, one run each).

Which file backs which table or figure: [results/README.md](results/README.md).

## How the agent works

| Part | Idea it borrows | Code |
| --- | --- | --- |
| Task memory: one record per past run (goal, route, final page, pass or fail, reflection) | Mem0-style write: a reflection agent extracts a lesson from each failure, and code adds, updates and retires records | `browser_agent/redesign/stores.py`, `learn.py`, `reflect.py`, `routes.py` |
| Retrieval and task judge | RAG-style read: BM25 finds the 5 most similar past tasks; one model call labels them same, similar or unrelated | `browser_agent/redesign/filter_agent.py` |
| Four planners: same task, similar task, failures only, nothing found | | `browser_agent/redesign/planners.py` |
| Site map: about 11,600 Amazon pages and the links between them | Zep-style graph, built by an explorer agent and grown by every run | `browser_agent/sitemap/` |
| Decision loop, plan tracker, final check | ReHarness-style harness around a fixed model; memory off is the stateless baseline | `browser_agent/redesign/agent.py`, `tracker.py`, `done_check.py` |
| Prompts (all eight model agents) | | `browser_agent/redesign/prompts.py` |
| Answer-key judge | | `browser_agent/evaluation/amazon_judge.py` |

More detail on the agent's files and commands: [browser_agent/redesign/README.md](browser_agent/redesign/README.md).

## Repository layout

```text
browser_agent/        Source code (Python package)
  redesign/           The agent in the paper: filter, planners, decision loop, memory, learning, experiments, chat
  sitemap/            Site map: explorer, harvest from runs, page summaries, route planning
  agents/             Browser layer (Playwright actions, page observation, safety checks), shared by the agent
  evaluation/         Answer-key judge
  memory/, experiments/, web/   Earlier memory versions, the first memory experiment, the chat UI server
scripts/              How every experiment was run (shell scripts, macOS .command launchers) and the analysis scripts
tasks/                Task sets with answer keys, and the scripts that build them
tests/                Offline unit tests (no browser, no model)
results/              Summaries of every run in the paper: main evaluation, pressure tests, eBay
data/                 Task-memory snapshots from the evaluation
paper/                Paper (12-page version, its Overleaf source, and the full version with appendices) and poster
media/                Demo videos: memory off vs memory on, and a held-out task
docs/                 Figures from the paper, and the development notes of the earlier pilot agent
```

## Setup

Python 3.10 or later (developed on 3.14); the only package is Playwright. On macOS the agent uses the installed Google Chrome.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium     # only needed if Google Chrome is not installed
cp .env.example .env                                # then add your OpenAI API key and model (gpt-4o-mini)
scripts/use_paper_data.sh                           # put the paper's task memory and results where the code reads them
```

The agent runs in a dedicated Chrome profile under `.amazon-profiles/<name>`. Sign in to the Amazon test account
once yourself:

```bash
.venv/bin/python scripts/open_profile.py --profile pilot-new-account --url https://www.amazon.com/
```

The site map is not included (see [data/README.md](data/README.md)). Build it with `scripts/build_site_map.sh`, or
copy `site_map/` from the original project folder.

## Reproducing the paper

Everything runs from the repository root. Long runs continue where they stopped when started again.

| Step | Command | Output |
| --- | --- | --- |
| Build the site map | `scripts/build_site_map.sh` | `site_map/site_map.sqlite3` |
| Build the task sets (already in `tasks/`; the v4 builder reads the site map) | `.venv/bin/python tasks/build_amazon_goals_v4.py` (200 new tasks), `tasks/build_amazon_goals_v3.py` (50 original), `tasks/build_ebay_tasks.py` (50 eBay) | `tasks/*_gold.json` |
| Main evaluation, round 1 of the 200 new tasks | `.venv/bin/python -m browser_agent.redesign run --task-set tasks/amazon_goals_v4_gold.json --max-actions 40 --memory off --learn`, then the same with `--memory on --no-learn` | `runs/redesign-batch-*` |
| Main evaluation, rounds 2–4 and the 50 original tasks | `scripts/run_stream_a.sh` and `scripts/run_stream_b.sh`, in two terminals; memory-on round 4 was redone with `scripts/run_v4_round4_retry.sh` | `runs/repeats-2026-11-23/` |
| Site map without held-out runs (for memory-on rounds) | `.venv/bin/python scripts/build_site_map_no_heldout.py` (the streams call it) | `site_map/site_map_no_heldout.sqlite3` |
| Pressure tests: same task 50 times, 50 rewordings | `scripts/run_pressure_tests.sh` | `runs/repeats-2026-11-23/pressure/` |
| eBay transfer test | `scripts/run_ebay.sh` | `runs/repeats-2026-11-23/ebay-*` |
| Tables and statistical tests | `.venv/bin/python scripts/repeat_report.py` and `.venv/bin/python scripts/ab_test.py` | `report.md`, `ab_test.md` |

Single runs:

```bash
.venv/bin/python -m browser_agent.redesign run --memory on  --task-set tasks/amazon_goals_v4_gold.json --ids v4-190
.venv/bin/python -m browser_agent.redesign run --memory off --task-set tasks/amazon_goals_v4_gold.json --start 1 --end 10
.venv/bin/python -m browser_agent.redesign chat --memory on --open      # chat UI: type a task, watch the agent
```

The demo launchers `scripts/Demo memory on.command` and `scripts/Demo memory off.command` open Chrome on the left
and the chat on the right, as in the videos in `media/`.

Offline tests: `.venv/bin/python -m unittest discover -s tests -v`

## Safety rules built into the agent

The agent may not buy anything, change account settings, submit forms or leave the website; tasks end on the page
where a client would act. Before writing memory, code removes emails, phone numbers and ZIP codes from stored text
and drops personal labels such as the account name. Sign-ins and verification pages are left to a person.

## Not included

- Raw run traces and screenshots (about 13 GB), browser profiles, API keys and run logs. They stay in the original
  project folder; `results/` holds the summaries that every number in the paper is computed from.
- The site map databases (see [data/README.md](data/README.md)).
