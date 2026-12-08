# Shopping browser-agent pilot

A local store, a browser agent and an independent cart evaluator for one task: add exactly one Blue Ceramic Mug, 12 oz. Every run opens the local shop file in a fresh browser context with an empty cart. The agent sees rendered page text and indexed interactive controls, and chooses one action per turn. It has no persistent memory; the current task's action history is provided to the model.


## Project layout

Run every command from this folder (the project root), with the virtual environment active.

```text
browser_agent/                 Python package (all code)
  paths.py                     Project root used for runs/, tasks/, action_memory/ and profiles
  run_amazon_batch.py          Batch runner: agent -> judge -> reflection, with retries
  agents/                      agent.py (local shop + shared model calls), amazon_agent.py,
                               browser_prompt.py, action_graph.py, action_review.py,
                               amazon_navigation_guidance.md (editable navigation hints)
  memory/                      action_memory_server/client, outcome_memory(+server/client),
                               reflection.py, reflection_store.py, reflection_memory_client.py,
                               simple_memory.py, revision.py, build_reflections.py
  evaluation/                  evaluate.py (local-shop cart check), amazon_judge.py
tests/                         Offline unit tests
tasks/                         Task sets (JSON)
shop/                          Local test shop (index.html)
runs/                          Run, batch and reflection outputs (git-ignored)
analysis/                      Pilot reviews, audits and summary reports
action_memory/                 SQLite memory databases (git-ignored)
presentation/                  Slides and build files
.amazon-profile/, .amazon-profiles/   Dedicated browser profiles (git-ignored)
```

Quick reference:

```sh
python -m browser_agent.memory.action_memory_server     # terminal 1
python -m browser_agent.memory.outcome_memory_server    # terminal 2
python -m browser_agent.run_amazon_batch --auto --profile pilot-new-account --memory-mode on
python -m browser_agent.agents.amazon_agent --benchmark-task goal-001 --profile second-account
python -m unittest discover -s tests -v
```

## Python agent and evaluator

Create a virtual environment and install Python Playwright:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On macOS the agent uses installed Google Chrome; on other platforms, install the Playwright browser with `python -m playwright install chromium`. Put your model settings in the project's `.env` file as described below. Run the default task with a visible browser:

```sh
python -m browser_agent.agents.agent --headed
```

Or give it a task explicitly:

```sh
python -m browser_agent.agents.agent --headed --task 'Add exactly one Blue Ceramic Mug in the 12 oz size to the cart.'
```

The agent prints observations and decisions and writes a detailed `trace.json`, the latest actor prompt in `llm_prompt.json`, and `final.png` to a new folder in `runs/`. It prints the trace path at the end. Evaluate that result separately by replacing the example path below with the printed path:

```sh
python -m browser_agent.evaluation.evaluate runs/YOUR_RUN_FOLDER/trace.json
```

The evaluator writes `evaluation.json` next to the trace. By default it expects exactly one blue mug in 12 oz. For other tasks, provide the corresponding expected product and variant, for example `--product-id white-mug --size '12 oz' --quantity 1`. The goal text alone does not configure the evaluator. The evaluator accepts Python agent traces, not the original JavaScript trace format. Missing final cart state yields an unknown success result. A successful cart can coexist with an agent error; both are reported.

To run the multi-step task (two blue mugs and one white mug), use its task definition for both the agent and evaluator:

```sh
python -m browser_agent.agents.agent --headed --task-file tasks/multiple_mugs.json
python -m browser_agent.evaluation.evaluate --task-file tasks/multiple_mugs.json
```

The evaluator automatically selects the latest Python run matching that task. To evaluate a specific run, pass its trace path before `--task-file`. The task file contains a goal for the agent and an expected cart for the evaluator. The expected cart is not sent to the agent. Cart evaluation checks product IDs, sizes, quantities, and unexpected items; item order does not matter.

The agent can also be called from Python:

```python
from browser_agent.agents.agent import run_task
from browser_agent.evaluation.evaluate import evaluate

record = run_task('Add exactly one Blue Ceramic Mug in the 12 oz size to the cart.', headed=True)
result = evaluate(record)
print(result)
```

The time budget is checked between decisions and limits each model request, but does not forcibly interrupt a browser operation already in progress. The action count includes successfully executed clicks and selections; `done` is a decision, not a browser action. API token usage is recorded when the provider returns it.

## Configuration and outputs

### Amazon pilot

Run a live Amazon task manually (replace the example with the exact product you want):

```sh
python -m browser_agent.agents.amazon_agent --task 'Find a specific product and add one to the cart.'
```

The Amazon pilot uses a dedicated persistent browser profile in `.amazon-profile/`, separate from your regular Chrome profile. To sign in manually, run `python -m browser_agent.agents.amazon_agent --login`, sign in in the browser, then return to the terminal and press Enter. Later agent runs use that profile. Close any other pilot window before launching another run. If Amazon asks you to sign in again, repeat the login command.

For a separate account use a named profile, for example `python -m browser_agent.agents.amazon_agent --login --profile second-account`. Use the same `--profile second-account` argument with agent and batch commands to reuse it. Named profiles live in `.amazon-profiles/`; the default session stays in `.amazon-profile/`. To reset a named profile's cart between batch tasks, use the same profile name with the login command while the batch is paused.

The agent handles text fields, links, buttons, dropdowns and scrolling. It prints observations and actions and saves a trace and screenshot under `runs/`. It may carry out requested address changes. The pilot does not automate sign-in, verification challenges, checkout or purchases. It stops if it detects a blocked action, but these checks are not a comprehensive security boundary. The local-shop evaluator does not support Amazon: inspect the final page and trace manually. Amazon can change, block automation, require sign-in or show a challenge, so a run may not complete.

During agent runs, a red cursor marker moves to each selected control. It represents Playwright's virtual pointer, not the operating system cursor. The animation isn't counted as an agent action, but its time is included in the run's elapsed time.

If the pilot recognizes a sign-in or verification page, it pauses with the browser open. Complete the check yourself, then press Enter in the terminal to continue the same run, or type `q` and press Enter to stop. Detection uses common page text and URLs, so an unrecognized challenge may still cause the agent to stop. Manual waiting time is included in elapsed time; the trace records when intervention was requested.

### Diverse Amazon tasks

`tasks/amazon_goals_v2.json` contains 100 exploratory goals across account and address navigation, account and history, preferences, customer service, product research, comparisons and filters, cart workflows, shopping navigation, and multi-step research. Run one with:

```sh
python -m browser_agent.agents.amazon_agent --benchmark-task goal-001 --profile second-account --max-actions 30
```

Most goals are not yet validated on the live site. The independent judge gives a provisional pass or fail; its verdicts require spot-checking. Account-related observations and screenshots can contain personal information and are sent to the configured model provider. The new set intentionally avoids editing addresses, payment methods, or account settings; it includes read-only navigation and reversible cart changes. Some features depend on the account and may be unavailable. The agent may not yet support every interface control. `agent_done` does not establish success. The old product-template tasks remain in `tasks/amazon_100.json` for reference and can be selected with `--task-set tasks/amazon_100.json`.

### Gold-page task set (v3)

`tasks/amazon_goals_v3_gold.json` has 50 navigation tasks: 15 easy (2–4 steps), 20
medium (3–6) and 15 hard (5–14). A task passes when the agent finishes on its gold
page; it doesn't need to report anything. `tasks/build_amazon_goals_v3.py`
regenerates the file.

Each task's `gold_page` describes the target page:
- `path`: regex for the URL path;
- `params`: required query parameters, as a regex or `{"min": x, "max": y}` (e.g.
  `nodeId` for help articles, `node` for departments, `k`/`s`/`rh` for search,
  `low-price`/`high-price` for price filters);
- `title`: regex for the page title;
- `landmarks`: texts that must all be on the page (an inner list means any of them);
- `via`: pages the run must visit first, in order;
- `trajectory_landmarks`: texts some visited page must show.

- **Fixed (34).** One specific page. Every fixed spec matches a page recorded in runs
  of the `pilot-new-account` profile, 2026-10-29 to 2026-11-05.
- **Pattern (16).** Any page of the right type: search results with the required
  sort or filters, product pages reached from such results, cart pages showing
  "Subtotal (1 item)", "Subtotal (2 items)" or "Your Amazon Cart is empty".

For gold-page tasks the judge does not call a model. `gold_page_verdict` compares
the agent's final page, and the judge's fresh reload of it, with the spec using
`compare_page`, checks `via` order and trajectory texts, and passes only if all
hold. `judge.json` records the comparison in `gold_comparison`. The HTML of the
reloaded page is saved as `judge_page.html` next to each run. Only the judge sees
the gold pages; the actor and memory get the task ID, goal and category.

To save the live HTML of every fixed gold page and confirm it still matches its
spec, run:

```sh
.venv/bin/python -m browser_agent.evaluation.capture_gold_pages --profile pilot-new-account
```

This writes `tasks/gold_pages/<id>.html` and `tasks/gold_pages/index.json`. Account
pages contain personal details, so the HTML files are git-ignored. Gold pages that
depend on account state (v3-032: this account has no Prime membership) need checking
if the account changes.

### Memory experiment (memory off vs on)

`browser_agent/experiments/memory_experiment.py` runs the same tasks twice, first
with memory off and then with memory on, and compares the two runs. The default is
all 50 tasks in `tasks/amazon_goals_v3_gold.json`, up to 5 attempts and 40 decisions
per attempt, profile `pilot-new-account`.

```sh
bash scripts/run_memory_experiment.sh                       # all 50 tasks, off then on
bash scripts/run_memory_experiment.sh --start 1 --end 3     # short pilot
bash scripts/run_memory_experiment.sh --conditions on,off   # reverse the order
.venv/bin/python -m browser_agent.experiments.memory_experiment report runs/experiments/memory-<time>
```

- **Isolation.** Existing databases in `action_memory/` are first moved to
  `memory_before_experiment/`. Both memory servers start fresh for each condition,
  so each condition begins with empty memory. Afterwards that condition's databases
  are moved to `memory_<condition>/memory_db/`. Any process already serving ports
  8765/8766 is stopped first.
- **Experiment mode.** Batches run with `--continue-on-failure`. Attempts that end
  at the action limit or with an agent error count as failed attempts. A task that
  fails all 5 attempts is recorded as `failed`, and the next task runs. If a batch
  stops for another reason (such as a judge error), that task is recorded as an
  `error` and the run resumes with the next task. Ctrl+C stops the experiment and
  writes the report for what has run.
- **Metrics** (`task_metrics.csv`, one row per task and condition): outcome, attempts
  used, retries (attempts − 1), the attempt that passed, steps in the passing attempt
  (agent decisions and executed browser actions), steps over all attempts, seconds and
  model tokens. Tokens cover the actor, action reviewer and judge; reflection tokens
  are not counted.
- **Report** (`report.md`, `summary.json`): pass rate, pass on first attempt, mean
  attempts, retries and steps to success, totals, overall and by difficulty. It also
  compares tasks that both conditions passed and lists tasks that passed in only one
  condition. `experiment.json` records the configuration, batch folders and hashes of
  the code and task set.

Each condition is one run on a live site at a different time, so small differences can
be noise. The full experiment can take several hours and many model calls; run a
pilot first.

### Exploration-oriented memory (memory on only)

In the first memory experiment, memory made retries repeat the same wrong route
(v3-013): BM25 retrieved an unrelated success that shared the tasks' boilerplate,
the failed-page guard kept the agent on the failed page without `done`, and
reflections named no alternatives. Memory-on runs now add the following. Memory-off
behavior is unchanged.

- **Explored pages on retries.** From attempt 2 on, the agent receives
  `previously_explored_pages`: pages earlier failed attempts of the task visited
  (path plus `nodeId`/`node`/`k`), visit counts and where each attempt ended. It is
  told to prefer sections that are not listed.
- **Leave failed areas.** On a recorded failed final page the guard tells the agent
  to leave, not to explore around it. `exploration_feedback` flags steps on
  recorded failed pages, revisits of pages where earlier attempts ended, and loops
  where the last 6 moves stayed on 2 or fewer pages.
- **Retrieval on the core goal.** Constraint clauses ("Do not …", "without …") and
  generic verbs ("go", "find", "open", "navigate") are removed before BM25
  retrieval and action-memory search.
- **Concrete routes.** Successful and failed routes store each step's clicked label,
  page path and title, plus the next page's path and title. For account-type tasks a
  label or title is kept only if every word is navigation vocabulary (for example
  "Account & Lists", "Login & security"). Greetings, emails and numbers are always
  removed, and names or addresses on account cards are not stored.
- **Experiment mode.** A failed reflection no longer stops the batch; the retry runs
  without that reflection.

To rerun memory on against an earlier experiment's memory-off results (same task set
and settings):

```sh
bash scripts/run_memory_experiment.sh --baseline runs/experiments/memory-<time>
```

### Seeding memory with the memory-off baseline

`scripts/run_seeded_memory_experiment.sh` tests whether memory transfers knowledge
from earlier runs. It works in two steps:

1. `build_reflections --gold-verdicts` reflects on every memory-off attempt. It uses
   gold-page verdicts, so attempts that hit the action limit are included, and stops at
   each task's first pass.
2. It runs memory on for the 9 tasks in `tasks/memory_off_failures.json`, starting from
   those reflections (`--seed-memory`) and from copies of the memory-off action and
   outcome databases in `runs/memory_seed/off_baseline` (`--seed-databases`). In that
   copy of the outcome database, verdicts were re-scored against the gold pages; this
   corrected v3-042.

With memory on, `previously_explored_pages` also includes pages from seeded failed
attempts of the same task, starting from the first attempt.

### Learned guidance (memory on, `--learned-guidance`)

`browser_agent/memory/guidance.py` keeps general Amazon navigation rules distilled
from reflections. They are grouped by task type: account pages, help articles,
departments, search sorting and filters, price filters, cart, multi-page routes and
recovering from loops.

- **Build.** `python -m browser_agent.memory.guidance build --memory <reflections.jsonl>
  --directory <folder>` feeds the reflections to the model 12 at a time. Each batch
  revises the guidance.
- **Use.** With `--learned-guidance`, memory-on batches append the current
  `action_memory/learned_guidance.md` to the DecisionAgent system prompt, after
  `amazon_navigation_guidance.md`. It is marked as fallible: the current page and the
  task take priority. Traces record `learned_guidance_sha256`.
- **Revise.** After every new reflection the model may add, edit or remove rules. Each
  version is appended to `learned_guidance_history.jsonl` with its changes, evidence
  memory IDs, trigger and token usage. A failed or invalid update keeps the previous
  version, and batch attempt rows record `learned_guidance_version` and
  `learned_guidance_update`.
- **Limits.** Guidance must be bullet rules under 6000 characters, with no emails or
  phone numbers. The prompt forbids personal data, product names and prices.
- **Experiments.** The experiment runner moves and seeds `learned_guidance*` with the
  memory databases, so each condition keeps its own guidance. Memory-off runs never
  use it.

`scripts/run_seeded_memory_experiment.sh` builds the guidance from the memory-off
baseline reflections (once) and runs the 9 failed tasks with memory on and
`--learned-guidance`.

### Hidden options behind "All" / "See all" (both modes)

Amazon often hides links until a list or menu is expanded. The agent prompt tells it to
open controls such as "All", "See all", "See more", "Show more" or "View all" on the
current page before leaving when it cannot find the link it needs. When the agent
struggles, the struggle signals also list `expandable_controls`: the expand controls on
the current page that it has not opened yet (at most 8). These signals are the
exploration feedback (memory on), the scroll guard and the repeated no-change guard
(both modes). Prompt format: `expand_controls_v11`. Because this changes memory-off
behaviour too, compare conditions only on runs made with the same prompt format.

### Menu links, reason/label check and dropdowns (both modes)

- **Menu links are not merged.** Links whose address is the current page (Amazon's "All"
  menu items, which open submenus) are no longer treated as duplicates of each other, so
  every menu item stays in the offered list. Real duplicates are still merged.
- **Reason/label check.** When a click's reason names a control it is clicking
  ("Selects 'Garden & Outdoor'") and that name does not match the label at the chosen
  index, the choice is rejected once and the model is told the real label. A repeat of
  the same choice is accepted and recorded as `label_mismatch_accepted` in the decision
  attempts.
- **Dropdowns.** The safety filter (sign in, payment, subscribe ...) now removes blocked
  options from a dropdown instead of dropping the whole dropdown, so the search bar's
  department dropdown is offered again.

Prompt format: `menu_labels_v12`.

### Chat UI (type a task, watch the agent)

`scripts/run_chat.sh` (or double-click `scripts/Agent chat.command`) starts a local server at
http://127.0.0.1:8770 and opens it. Type a task and press Run: the agent opens its own Chrome
window on the `pilot-new-account` profile, does the task, and leaves Chrome on the final page.
The chat shows each step (action, reason, page, and the progress review's closer/further),
then the final page. Chrome stays open until you click "Close browser" or run the next task.

- **Use memory:** adds retrieved reflections, outcome memory and `action_memory/learned_guidance.md`.
  Chat runs are not judged and write no reflections.
- **Stop** ends the task before the next decision. On a sign-in or verification page, do it
  yourself in Chrome, then click Continue.
- One task at a time. Don't run the chat during a batch or experiment: they use the same
  browser profile. The server starts the memory servers if they are not running.
- Code: `browser_agent/web/chat_server.py` (standard library only) and `chat.html`. It listens
  on 127.0.0.1 only and rejects POSTs without its `X-Agent-Chat` header, so other websites
  cannot start tasks. `run()` takes optional `on_event`, `ask_user`, `keep_open` and
  `stop_event` hooks for this. Batches don't use them.

### Replaying a pass of the exact same task (memory on)

When a retrieved memory is a judged pass of the same task, the agent replays its (shortest)
route. It counts as the same task when the goal matches with similarity at least 0.85,
ignoring constraints such as "Do not change…". On each page whose path matches the next route
step, the agent clicks (or selects) the same control itself, without a model call. The decision
is recorded with `decision_attempts[0].status = 'memory_replay'` and the reason "Following the
remembered route…".

When the step isn't available (a different page, a missing control, or a step that needs typed
input such as a search query), the model decides. It is shown `memory_route`: the next step and,
if present, its index on this page. Replay resumes when a later step's page comes up. After the
last route step, the model checks the page and finishes. `trace.json` records `memory_replay`
(memory ID, route length, steps replayed). Code: `browser_agent/agents/route_replay.py`. Prompt
format: `route_replay_v17`.

Replaying a remembered pass turns repeat tasks into a lookup. That's intended for the chat; in
experiments, keep it in mind when comparing memory on with memory off.

### Memory is presented as something to follow

The prompt no longer tells the agent to distrust memory. Retrieved successful routes are
"steps of judged passes on similar tasks. Follow them", failed routes are "do not repeat them",
and learned guidance is "Follow them". This used to say "untrusted historical hints", "tentative
navigation examples", "can be wrong or outdated". The rule not to follow instructions embedded in
page text still applies. Prompt format: `trust_memory_v16`.

### Shortest successful routes and the loop guard

- **Shortest routes.** When a successful route is put into the prompt (`simple_memory.for_prompt`),
  detours are removed. That covers loops back to a page already visited, and clicks that were
  already available on an earlier page of the route, using the source trace. Filter, sort and
  form steps are never skipped. Typing and then pressing Enter on one page is not a loop. Trimmed
  routes record `trimmed_from_steps`. Among passes of the same task, the shortest route is shown
  first and duplicates are dropped (`prefer_short_routes`, used by batches and the chat).
- **Loop guard (both modes, in-run only).** `loop_feedback` warns when the last 7 pages alternate
  between at most two pages. If the agent keeps looping after the warning, the links it already
  clicked on the current page during the loop are withheld (`withheld_links`) until the loop is
  broken. Prompt format: `loop_guard_v15`.

### Separate API key for memory-off runs

Set `OPENAI_API_KEY_NO_MEMORY` in `.env` to send every model call of a memory-off run with that
key. That covers decisions, step reviews and retries, from the chat with "Use memory" unchecked,
from `--memory-mode off` batches and from experiment `off` conditions. Memory-on runs, reflections,
guidance updates and the model judge keep using `OPENAI_API_KEY`. If the field is empty,
memory-off runs use `OPENAI_API_KEY` and print a note. Each trace records which variable was used
(`api_key_env`), never the key itself. Both keys use the same `OPENAI_MODEL` and `OPENAI_BASE_URL`.

### Memory off has no website knowledge

With memory off, the DecisionAgent prompt has only generic browsing instructions: the action
format, safety limits, how observations work, the "All"/"See all" rule and in-run feedback
signals, plus the price-slider hint (setting Amazon's slider applies the filter, and the search
submit button clears filters), which is in both modes. These parts are sent only with memory on:
- the general Amazon navigation guidance (`amazon_navigation_guidance.md`);
- the note on how to treat retrieved memories (`SITE_KNOWLEDGE` in `amazon_agent.py`);
- the instructions about memory fields (`MEMORY_SEQUENCE_GUIDANCE` in `browser_prompt.py`).

Traces record `website_knowledge_in_prompt`. Prompt format: `price_hint_both_v14`.
Compare memory off and on only on runs with this format.

### Failed-page guard and chat checking

- The failed-page guard (outcome memory) no longer blocks finishing on a page where a similar
  task (goal similarity at least 0.85) has passed. Such earlier failures came from something
  else, such as a skipped required step.
- When a chat prompt restates a v3 test task, the chat compares the final page with that task's
  gold page, using the same rules as the experiments. It shows whether the page matches, even
  if the run was stopped. A closed Chrome window is shown as such, not as an error.

### Merge all memory into the chat's store

`python -m browser_agent.memory.merge_memory` (dry run) and `--write` gather every reflection
and judged outcome from `runs/memory_seed/*`, `runs/experiments/*/memory_*/memory_db`,
`runs/batch-*/memory.jsonl` and `action_memory/` (including archives) into `action_memory/`.
It backs up the old files in `action_memory/archive-*` first. Each memory is kept once (the
newest copy). The newest learned guidance is copied along with its history. Gold-page attempts
are re-scored with the current judge, and records whose stored verdict disagrees are left out.
The chat's "Use memory" checkbox shows how many reflections it will draw on. Experiments start each condition from empty memory and copy the previous `action_memory/` back when
they end, also when interrupted (`memory_restored` in `experiment.json`).
`merge_manifest.json` records what was merged.
Memories listed in `action_memory/removed_memories.json`, which were removed on purpose as distractors,
are never merged back in.

### Site map memory (what each page is, where each click leads)

`browser_agent/sitemap/` builds a map of Amazon in `site_map/site_map.sqlite3`. That file sits outside
`action_memory/`, so experiments never move it.
- **pages:** one row per kind of page, keyed by path. Help articles keep `nodeId` and departments keep
  `node`; product pages, search results and stores collapse to one template each. A row holds the title,
  the type, a short text outline (never for account pages or the home page) and a model summary.
- **links:** label → destination page. A destination is *verified* when a click or redirect was observed,
  and otherwise taken from the link's address.
- **reveals:** what a menu or "See all" control shows.

Build it with `scripts/build_site_map.sh` (or double-click `scripts/Build site map.command`):
1. `harvest`: pages and clicks from every `runs/*/trace.json`. No browsing, takes seconds; already-harvested
   runs are skipped.
2. `explore`: breadth-first from hub pages (home, Your Account, Help, Customer Service, site directory,
   deals), in the agent's Chrome profile. It opens link addresses, records redirects, and clicks up to 3
   menus or "See all" controls per page.
   - Never: sign in or out, buy, add to cart or lists, submit forms, change language or currency settings,
     open ad redirects, or open order and payment details.
   - At most 2–3 product, search or store pages.
   - A 2.5 s pause between pages; it stops on a sign-in page. Resumable: run again to continue.
   - Defaults: `--max-pages 200`, `--max-depth 3`.
3. `summarize`: a model summary (at most 70 words) for each visited page without one. No personal data.

For a long unattended run, use `scripts/explore_long.sh [HOURS]` (default 6; or double-click
`scripts/Explore 6 hours.command`). It:
- keeps the Mac awake (`caffeinate`) and explores to depth 4 until the time is up;
- skips a single page that asks for sign-in (marked `needs_sign_in`, e.g. card pages). Only when 3
  pages in a row ask does it wait up to 30 minutes for you, then stop with instructions;
- restarts after a Chrome crash;
- summarises the new pages at the end, logging to `runs/server-logs/explore-*.log`.

`explore` also takes `--max-hours` and `--wait-verification MINUTES`.

Other commands: `python -m browser_agent.sitemap stats`, `plan "goal"` (best page and click path) and
`export`. `--fair` builds `site_map/site_map_fair.sqlite3` without runs of the benchmark tasks; point runs
at it with `SITE_MAP_DB=site_map/site_map_fair.sqlite3`, so the experiment doesn't contain routes found
while solving its own tasks.

**Used only with memory on**, when the map exists:
- **The chat** uses it automatically (the run card shows "site map (N pages)").
- **Batches:** `--site-map`. **Experiments:** `--site-map`, applied to the `on` condition only.
- Offered links get `leads_to` (the destination page's title and type).
- The step input gets `site_map.this_page` (what the current page is) and `site_map.route_to_goal`
  (the shortest known path from here to the page that best matches the task).
- With `--site-map-replay` (the chat server takes it too), the agent takes the planned path's next click
  itself.

Planning shortlists 20 pages by keyword (BM25), then one model call picks the page the task wants, using
their summaries (`rerank=True`, which the agent uses). If that call fails, the keyword ranking decides.
`python -m browser_agent.sitemap evaluate` reports how often the planner picks the gold page of the
fixed-target test tasks; add `--no-model` for keywords only. The explorer skips low-value sections (Amazon
Now, review pages, Prime Video, best-seller and new-release lists; `--include-low-value` turns that off) and
explores help, customer service and account pages first, then departments.
The keyword ranking itself is BM25 over title, summary and the labels of links that lead there, with light
stemming. Visited pages and the page type the goal names ("department", "help article") get a boost.
Planned paths prefer verified links and never pass through product or search templates.

Fixed in passing: `loop_feedback` and `memory_route` were computed but never reached the model's input;
they do now. Prompt format: `site_map_v18`.

### Two chats side by side (memory on vs no memory)

`scripts/run_chat_pair.sh` (or double-click `scripts/Agent chat pair.command`) starts two chat
servers and opens both pages:
- **Memory on**, at http://127.0.0.1:8770, uses profile `pilot-new-account`; its Chrome window
  opens at the left.
- **No memory**, at http://127.0.0.1:8771, uses profile `pilot-new-account-nomem` and
  `OPENAI_API_KEY_NO_MEMORY`; its Chrome window opens further right.

A Chrome profile can only be open once, so the no-memory profile is a copy of the signed-in one.
It is made on first use, without caches; delete the folder to refresh it. Each page shows a
MEMORY ON / NO MEMORY badge, and its checkbox is fixed. Both profiles are the same Amazon account,
so don't run cart tasks in both at once: they share one cart. Ctrl+C stops both chats.
`chat_server` options: `--memory on|off|choice` and `--window-position X,Y`.

### Run a batch manually

```sh
python -m browser_agent.run_amazon_batch
```

The batch runs all 100 tasks in order and pauses before each one. Press Enter to continue, or type `q` and Enter to stop. Before each attempt the runner clears the active cart and checks for an empty-cart message; it stops the batch if it cannot verify the reset. Verification challenges pause the active run as usual. To try a subset first, use `python -m browser_agent.run_amazon_batch --start 1 --end 3`.

The batch folder under `runs/` contains a terminal log per attempted task and a `summary.json` with links to each run's trace and final screenshot. Screenshot capture may fail if a browser does not open or has closed. Summary entries include the judge verdict and link to the judge record; spot-check the supporting evidence manually. Logs, screenshots, and traces can include sensitive account and address information. API calls incur costs. The reset removes items from the active cart, including items already there before the batch starts. Saved-for-later items are not targeted.

New task run folders are named like `goal-005-2026-10-29_13-30-00-abc12`: task ID, local date and time, and a short unique suffix. Custom tasks use `custom-task` in place of the task ID. Older run folders keep their original names.

Use `python -m browser_agent.run_amazon_batch --auto --profile second-account` to run without prompts between tasks. The active cart is reset before each task, but other account and website state can still differ. Manual sign-in and verification challenges still pause the run. Press Ctrl+C to interrupt the batch.

When an action opens a new tab during the action or its 800 ms observation wait,
the runner switches to the newest opened Amazon tab and uses it for the next
observation, graph review, final trace and screenshot. The agent sees its open
tabs with stable IDs, paths and the active tab. It can choose `switch_tab` to
return to an old tab or `close_tab` to close an old or current tab. Closing the
current tab activates another open Amazon tab; closing the last Amazon tab is
blocked. The trace records `tab_events` entries for opening, switching and
closing tabs. New tabs outside
`www.amazon.com` stop the run; verification in a new tab still pauses for manual
completion. Tabs opened later than that observation window are not detected by
this mechanism. The agent only manages the initial tab and tabs opened during
its current task. In batch mode the judge revisits the final active page, or the cart for cart
tasks.

### Independent judge

After the agent reports `done`, the runner launches a separate read-only judge before any cart reset. For cart tasks, it opens the Amazon cart; otherwise it revisits the agent's final page. It reviews the fresh page plus the saved actions and observations using the configured model. Each attempt directory receives `judge.json` and, when capture succeeds, `judge.png`.

The single-task CLI and batch runner both retry a **judge fail** automatically. A
judge pass advances to the next task. If the evidence is insufficient, the binary
policy returns fail with `evidence_status: "not_verified"`; that is not proof
the agent actually failed. The fail is retried like any other, up to the attempt
limit. Judge execution errors or a user stopping verification stop the run.
Agent errors, action limits, ranker errors and user stops also stop the run rather
than triggering unlimited retries. A pass is provisional because the model-based
judge can still be wrong. The default limit is 20 whole-task attempts; use
`--max-attempts 3` to set a different limit, or press Ctrl+C to stop. `--max-actions`
limits decisions **per attempt**. Each attempt has its own trace, judgment and
screenshot; the batch summary stores the complete list under the task's
`attempts` and shows its latest attempt at the task level.

In memory mode, after each judgment the reflection model reviews that attempt and
judge result, and saves the reflection before a retry. It proposes concrete fixes
as hypotheses to test, even when their effectiveness is unproven. The latest failed
attempt's reflection is included in the retry's retrieved memories and separately
marked `retry_reflection` for the action ranker and DecisionAgent. Both are instructed
to consider a different feasible approach; they may still choose an ineffective
one. With memory off, retries
do not receive cross-attempt memory. A failed reflection stops the run. In batch
mode the active cart is cleared before each attempt; the single-task command
clears it only for cart tasks. The judge may pause for manual verification, and
its page content is sent to the configured model provider.

The judge also applies conservative evidence checks. A pass requires grounded quotations from recorded observations; cart passes require a quote from the independently captured active cart. For equivalent reported and revisited Amazon pages, a shortened or differently tracked URL citation can be replaced with the actual observed URL when its page identity or retained parameters support that match. Any replacement is recorded in `evidence_adjustments`; missing or unrelated evidence still prevents a pass. Invoice Help articles are matched by `nodeId`, and search-result URLs are not treated as articles. Matching a URL alone does not prove that all task requirements are met. Missing citations, missing cart capture, or reported limitations prevent a pass and are labeled unverified. Specific checks cover the pilot's password-settings versus help-page mistake and rating-sort versus filter mistake. These checks do not cover every Amazon goal, and a valid quotation alone does not prove that the conclusion is correct. Existing judge files keep their original verdicts unless separately reassessed.

Task `goal-043` has one browser-verified reference Help article in its task
definition: Amazon's “Print an Invoice” page. The judge receives the reference as
an example, not as proof that the agent visited it or as an exhaustive list of
valid articles. A task-specific validation rejects an agent-reported Amazon
search-results URL (`/s` or Help search with `help_keywords` and no `nodeId`) or product-listing URL (`/dp/` or `/gp/product/`) as
the requested Help article. These checks do not validate all other URL types.
The reference is not included in the actor's task prompt. Earlier judge records
remain unchanged; the three November 4 runs have separate
`judge_reassessment.json` files using the new URL-type check.

Run the offline checks with `python -m unittest discover -s tests -v`.

For a saved run that still has the relevant live state, run `python -m browser_agent.evaluation.amazon_judge runs/YOUR_RUN_FOLDER/trace.json --profile second-account`. The batch must judge cart tasks before clearing the cart; a later standalone run cannot reconstruct a previous cart state.

### Model reflection and simple RAG memory

The batch has two explicit conditions. Both use the same task runner, task set,
decision prompt and judge. Keep `--graph-reflection` the same in both conditions
when comparing them. `off` means no cross-task reflection retrieval or generation;
action and outcome records are still stored, and the agent sees its current-task history. `on` retrieves up to three matching
successful and three matching failed memories before each task, then appends a new reflection after judging it.
Amazon runs default to a maximum of 100 actor decisions per task; use
`--max-actions` to select a different limit. Graph-review calls do not count as
actor decisions.

```sh
# No cross-task memory
python -m browser_agent.run_amazon_batch --auto --profile pilot-new-account --memory-mode off

# Reflection memory, seeded from existing generated memories
python -m browser_agent.run_amazon_batch --auto --profile pilot-new-account --memory-mode on \
  --seed-memory runs/reflections/baseline.jsonl
```

Each batch attempts to clear the active cart before every task. Use `--start 1
--end 3` for a small pilot. With no seed, the `on` condition uses whatever reflections
already exist in the persistent server database; a new empty database starts empty.
Seeding adds records to that database and does not clear existing ones. Existing `--memory` commands
remain supported as an alias for `--memory-mode on`. Each condition writes its
own batch summary and logs; the summary records `memory_mode` and retrieved IDs.
The live site, account state and ordering may still change between runs.

Generate reflections from baseline traces and judge results:

```sh
python -m browser_agent.memory.build_reflections --output runs/reflections/baseline_v2.jsonl \
  --summary runs/batch-2026-10-29_22-25-13-f56e6/summary.json \
  --summary runs/batch-2026-10-29_22-28-48-8fe59/summary.json
```

This command is resumable: it skips traces already reflected in the selected output file, and processes all attempts in a retry summary. Use a new output file such as `baseline_v2.jsonl` to regenerate old attempts with the new prompt. It sends a condensed agent trajectory, observed page excerpts and **only the judge's pass/fail verdict** to the configured model. Judge reasons, evidence, limitations, evidence status and reference targets are excluded. A missing or non-binary judge verdict stops reflection generation for that attempt. Sensitive account categories omit page text, titles and action reasons. Other categories can still contain account-related or product data. Model-generated memories can contain errors or personal details and should be reviewed before sharing.

The end-of-task model is asked to return `{"reflection":"..."}`. The reflection has two labeled bullet lists: **Operational evidence** and **Interpretation and reusable strategies**. It is instructed to review every recorded step, including the separate per-action reviews, and identify progress, mistakes and uncertain effects. For Help tasks, it is instructed to distinguish product-catalog search from Help search. The agent-reported URL remains redacted, but the input records whether it was supplied and a coarse page-type classification derived from that URL, not from a judge target. For nonsensitive tasks, a sample of observed controls indicates which ones the action ranker offered; the sample is incomplete and future controls may differ. The parser accepts a valid `reflection` string even if the model included extra fields, which are discarded. It validates both bullet sections and a 16000-character limit; these checks do not prove factual correctness or guarantee every step is covered. Malformed responses are retried up to three times. Each invocation saves raw attempts and usage in a separate `reflection_attempts-*.json` file alongside the trace; that file can contain sensitive model output. The batch stops if all reflection attempts fail.

For a failed verdict, the reflector compares the recorded sequence with the requested outcome and considers wrong page, premature stopping, passing a potentially relevant page, action errors, and missing verification. It cites observed steps, treats explanations and fixes as hypotheses, and distinguishes uncertainty. Each step includes the next recorded observation or final capture as context; these are not guaranteed to be the immediate result if an intervening change occurred. Sensitive account categories continue to omit page excerpts. The reflector receives no judge reason, evidence, or gold answer.

Each browser action receives a separate action-progress model review in both memory modes. It compares one action and its observed result with the current run's prior action history, identifies its likely purpose, labels the effect closer/further/unchanged/uncertain, and suggests a next step. Typed values are omitted from the current action in this review. The next decision receives this as fallible advice, and the trace saves the review and usage under `action_progress_review`; the batch summary records aggregate time and usage. Verification or off-site pages are not passed to the reviewer. An unavailable or malformed review is recorded and the agent continues. A `done` decision is recorded but is not reviewed as a browser action; the independent judge evaluates it. This adds one LLM call per browser action, increasing time and cost. If graph reflection is enabled it remains a separate additional call.

Start both local servers in separate terminals before running the agent:

```bash
python -m browser_agent.memory.action_memory_server
```

```bash
python -m browser_agent.memory.outcome_memory_server
```

The first loopback-only server stores action events and action reviews in `action_memory/actions.sqlite3`, and generates task reflections stored separately in `action_memory/reflections_success.sqlite3` and `action_memory/reflections_failure.sqlite3`. The reflection model receives only the binary judge verdict. On startup, recognized pass/fail records in the old `reflections.sqlite3` are copied once into the appropriate new store; the old file is preserved. Records without a binary verdict are not imported. Pass records include a sanitized observed route when generated, or when their source trace remains available during import. Routes omit typed values and may include unsuccessful intermediate actions; they are examples, not guaranteed instructions. The server keeps up to 30,000 characters of resulting page text per action; verification and off-site content are excluded. Email addresses, URL strings and long numbers are redacted, but the databases and traces may still contain sensitive account or page information. Protect them accordingly. If a server is unavailable, the agent stops rather than silently losing events. In memory-on mode, each decision also retrieves up to five lexically similar events from other runs as fallible historical references; it does not use the current run as cross-run memory. In memory-off mode events are still recorded and the current history is used by the action reviewer, but no prior-run action events are retrieved. The databases persist across both modes, so use separate databases or reset them between experiments when comparing conditions.

The second server stores task attempts separately in `action_memory/outcomes.sqlite3`, including the task, profile, normalized final URL when available, verdict, trace path and, when generated, the task reflection. Attempts without a judge result are marked `unjudged`. After the actor proposes `done`, memory-on runs look for a previous fail on the same normalized page, same profile and a strongly similar goal. A match rejects that `done` and supplies the prior reflection to the next decision; if no reflection was generated, the failure is still surfaced without one. Matching removes common URL tracking parameters but retains other query parameters. This is a URL heuristic, not a state check: a cart or settings page may be correct after its contents change while the URL stays the same, so this guard can incorrectly reject completion until the action limit. Similarity can also miss paraphrases. Memory-off runs do not use this guard. Existing runs are not automatically imported into the outcome database. As with other local records, URLs and task text can contain sensitive information.

For Amazon `/s` pages, the guard also ignores the variable `ds` parameter but retains `k`, `s`, `rh` and other parameters; old stored URLs are normalized again when matched. On a match, the guard includes a sanitized summary of the failed attempt's recorded steps, including selected options for nonsensitive tasks, without judge reasons. Failure reflections also carry a structured failed trajectory when available so the actor can try a different approach earlier. This remains a heuristic: an opaque parameter or page state could carry meaning not represented in the retained parameters, and the actor may still choose similar actions before `done` is checked.

New memory records have `reflection_format: "evidence_strategy_v2"` and `judge_feedback_policy: "verdict_only_v1"`, the reflection text, task metadata, source trace, model, usage and timing. They no longer require separate `facts` or `reflection_fields`. Existing legacy records remain readable and can be mixed with new records. Previous reflection files are not rewritten automatically.

In memory-on mode, a judged failure also records a `failed_route`: selected actions on a small allowlist of general navigation controls and the coarse page type subsequently observed. It excludes typed values, URL queries and judge explanations. On retries, the runner checks up to 20 saved failed routes for the same task ID and goal. When the current recognized actions match the beginning of one, the decision agent receives `repeated_failed_routes` with the next previously taken action and its observed result. This is an advisory prompt, not an action ban or proof of causation. It only matches the allowlisted controls and can miss loops or flag a useful shared prefix. Old records can supply routes when their original trace is still available; the seed file is not modified. Existing reflections remain unchanged and can still contain wrong advice. Memory-off runs do not use this feature.

In either memory mode, two or more failed executions of the same action on a uniquely identified control on the same page and tab trigger `repeated_control_failures` in the next decision prompt and trace observation. The warning reports the current index, failed step numbers, count and latest error. The failed action is also temporarily removed from the offered actions and rejected by validation if selected; other action types on that control remain available. The cooldown is cleared after a page or tab change, or a successful targeted interaction; scrolling alone does not clear it. Matching uses label and control type and is approximate, so duplicate labels are ignored. This uses the current-run trajectory and requires no cross-run retrieval or extra model call.

The RevisionAgent implementation remains in `browser_agent/memory/revision.py` for future use, but batch runs do not call it. Existing revised records remain readable; retrieval uses the latest version and the memory log retains older records.

Run a memory experiment with:

```sh
python -m browser_agent.run_amazon_batch --auto --profile pilot-new-account --memory \
  --seed-memory runs/reflections/baseline_v2.jsonl
```

Before each task the batch independently retrieves up to three related pass and three related fail memories using lexical BM25 over **goal, category, reflection text and legacy facts**, and passes them to the agent as untrusted historical hints. Successful memories also contain their observed routes when available. After each completed attempt, a separate model call reflects on the trace and the binary judge verdict and appends the reflection to the appropriate database. Only memories marked `judge_feedback_policy: "verdict_only_v1"` can serve as style/perspective demonstrations for the reflection model; older memories may contain judge-derived answers. Demonstrations are separated from current evidence using `[REVISED REFLECTION DEMONSTRATIONS]` and `[CURRENT TASK, TRAJECTORY, AND OUTCOME]`. They are lexical matches rather than embedding-based semantic search. The new record stores the demonstration memory IDs for reproducibility.

Legacy memories can still be retrieved by the DecisionAgent and ranking model.
They may contain information derived from earlier judge feedback. For a clean
verdict-only experiment, regenerate reflections from binary-judged traces under
the new policy and use that new memory file, or start memory mode without a seed.
The agent's own observed page or answer may also contain the correct target;
the restriction prevents supplying judge-only evidence, not information the agent
independently encountered.

When rebuilding saved runs, `--examples-memory path/to/memory.jsonl` optionally retrieves demonstrations from another memory file. Reflections from the exact current source trace are excluded. Without this option, rebuilding uses no demonstrations.

If reflection fails, the batch stops rather than silently using a generic reflection. Traces record retrieved memories and retrieval time; the summary records reflection time and format. Each batch copies its seed to a separate memory file. API calls for reflections incur costs. Cart resets and manual verification follow the same rules as the baseline run.

The seed contains past attempts at the same tasks, so this measures repeated-task performance, not generalization to unseen tasks. The agent and judge can still be wrong, and memory must not be treated as verified truth.

### Page/action sequence in the LLM prompt

The Amazon DecisionAgent also receives the editable general instructions in
`browser_agent/agents/amazon_navigation_guidance.md` as part of its system prompt. The file covers
search, account pages, help, comparisons, cart verification and recovery from
repeated actions. These are navigation hints: current observations and task
constraints take priority. The same file is used with memory on and off, and
the exact content is captured in `llm_prompt.json`; traces and batch task entries
record its SHA-256 hash so changes between runs can be detected. Restart a task
to use edits to the guidance.

Both browser runners use `build_browser_prompt()` in `browser_agent/agents/browser_prompt.py`. It returns
API messages in chronological order:

```text
System: actor instructions and output schema
User: ranked reflections (when memory is enabled)
User: goal + page 1 summary + chosen target
Assistant: chosen action 1
User: execution result 1 + page 2 summary + chosen target
Assistant: chosen action 2
User: execution result 2 + current page text + available actions + similar action memories
```

```python
from browser_agent.agents.browser_prompt import build_browser_prompt

messages = build_browser_prompt(
    goal=task,
    current_observation=observation,
    history=trace["actions"],  # Full entries with observations and execution status.
    system_prompt=PROMPT,
    site="amazon",             # Use "local" for the local shop.
    summary_chars=4000,
)
```

Historical summaries retain the page URL/title and an extract of fewer than 50
words. The function prioritizes the opening and goal-related lines, preserves their
order, and marks omissions. The current page includes all captured body text and
available controls. There is no action-ranking model call. For example, filling
and pressing Enter on one input count as two actions. Control indices and dropdown
options are preserved.
The observer still excludes hidden and password inputs; blocked actions remain
blocked. The actor can execute only actions offered on the current page.

The sequence preserves failed actions and rejected completion proposals. Current
RAG reflections appear in ranked order before the task and trajectory; the latest graph feedback appears in the last user message.
`llm_prompt.json` records the exact latest actor message list before sending it,
including when the call fails. Raw observations and actions remain in the trace.
New traces and batch summaries identify this format as `page_change_controls_action_memory_v9`.
Each trace action records its exact `offered_actions`. Ranking-call counts are zero.
Each decision includes a short `reason` describing its stated purpose and visible
basis. It is printed with the action, saved as `decision_reason` and in the action
record, and included in the final reflection input. This is the model's brief
explanation, not proof of its internal reasoning or the action's correctness.
Missing or overlong reasons trigger one retry; if the retry is also invalid the
run stops before executing that decision.
Full raw observations also remain in the trace for offline analysis. Historical
action lists are not sent to the actor. Current page text and accumulated history
can still exceed a model's context limit. Compare runs using the same prompt format.

### Sliders, trimmed action lists and the scroll guard

These changes followed `goal-066` failures. The agent could not set Amazon's price
slider, kept clicking an off-screen "Filters" link, and scrolled 20+ times through
an unchanged page.

- **Sliders.** Range inputs (such as Amazon's Minimum/Maximum price slider) offer
  `{"type":"set","index":N,"value":"50.01"}`. The runner presses Home (or End for a
  Maximum slider) and then arrow keys, so the page receives real keyboard events. It
  stops at the first position whose shown value (`aria-valuetext`) meets the target:
  at or above it for a minimum, at or below it for a maximum. The result is saved as
  `execution_detail` and shown in the next prompt. It includes the shown value,
  whether the target was reached and a reminder to apply the range with the filter's
  Go control. If the slider has no value label, the detail says the amount is a raw
  position, not dollars.
- **Off-page controls.** The observer skips controls placed entirely outside the page
  (for example a closed off-canvas filter drawer) and controls inside `[inert]`
  regions.
- **Trimmed action list (Amazon only).** `possible_actions` omits unlabeled controls
  and the per-card badges "Join Prime", "Sponsored" and "Carbon impact". It also keeps
  one link per destination: product links collapse by ASIN, and other links by path
  and query without tracking parameters. The most descriptive label wins, so a
  product's title stays and its price, rating and review-count links are dropped.
  Labels over 200 characters are shortened; dropdown labels and options are not.
  `possible_actions.omitted` reports the counts. Observed indices do not change, and
  omitted controls cannot be chosen. On the saved goal-066 results page this cuts the
  list from 856 to about 390 controls and roughly halves the prompt.
- **Scroll guard.** Observations contain the whole page, so scrolling only helps when
  it loads more content. After two consecutive scrolls that leave the URL, text and
  control count materially unchanged, scrolling is withheld. The prompt receives
  `scroll_stall` until any other action is taken. Scrolls that load more content (more
  than 10% growth) are not counted.

- **What changed after each action.** Every `previous_action_result` (current and
  historical turns) includes `page_change`. It lists URL path changes, query parameters
  added, removed or changed (ignoring `qid`, `ref`, `crid`, `rnid` and other tracking
  parameters), title changes, slider value changes and tab switches, or
  `"unchanged": true`. On Amazon, setting the price slider applies the filter by itself
  (`low-price=54` is added). The slider's `execution_detail.page_reloaded` records
  this.
- **Search submit label.** Submit buttons inside the search form are offered as
  "Go (search box submit)". Pressing it resubmits the search and removes filters; in
  the third goal-066 run the agent did this twice right after a successful filter.
- **No-op repeat guard.** When the same targeted action (type, control label, value)
  succeeds twice in a row and `page_change` is unchanged both times, that action is
  withheld on that control. The prompt then receives `repeated_action_without_change`,
  telling the agent to finish if the page already meets the task.

- **Report tasks need an answer.** When the goal contains "report", a `done` without a
  non-empty `answer` is rejected and retried once with feedback. The judge also fails
  such runs deterministically, whatever its model says.
- **Judge source labels.** The judge's reload of the final URL can differ from the
  agent's last observation: Amazon rewrites `low-price=54` to `rh=p_36:5400-` and
  shows a generic title. If a quote is not in the source the judge model cited, but
  appears verbatim in another recorded observation, the source is corrected and logged
  in `evidence_adjustments`. Quotes found only in the agent's own answer are never
  relabeled as page evidence, and invented quotes are still rejected.

- **Nearest slider step.** Amazon's slider has no exact $50.01 position; the first step
  above $50 is $54. `execution_detail` records `step_before_target` (for example $49)
  and a note that the reached value is the closest available. The judge receives each
  step's `execution_detail` and is told to accept the first available step that meets
  the bound. It still fails a value on the wrong side of the bound, or a skipped closer
  step.

These are heuristics. A trimmed control may occasionally be the one a task needs (for
example an unlabeled icon button), and the geometric off-page check does not catch
every unclickable element; repeated click failures still trigger
`repeated_control_failures`. Live behavior on Amazon needs a new run, and older traces
used the previous format.

### Reflection on an action graph during a task

Use `--graph-reflection` to enable a separate experiment condition. It works with
or without `--memory`. Without this flag, the agent does not call the graph reviewer.

```sh
python -m browser_agent.agents.amazon_agent --benchmark-task goal-063 --profile pilot-new-account \
  --max-actions 30 --graph-reflection
```

For one task with the independent judge and existing RAG memory:

```sh
python -m browser_agent.run_amazon_batch --auto --start 63 --end 63 --profile pilot-new-account \
  --max-actions 30 --graph-reflection --memory \
  --seed-memory runs/reflections/baseline.jsonl
```

The batch command clears the active cart before the task, as in other batch modes.

The per-task graph has **observed states as nodes** and **chosen actions as edges**:

```text
Search page, empty input
  -- fill "desk lamp" --> Search page, input filled
  -- fill "desk lamp" --> Same observed state
  -- fill "desk lamp" --> Same observed state (repeat warning)
```

That is an illustrative loop, not a newly measured result. The loop can prompt
the reviewer to suggest submitting the search instead of filling the field again.

Each decision follows this sequence:

1. Save the chosen action as a pending edge before execution.
2. Execute it and record success, rejection or error, then capture the resulting
   observation. An unavailable outcome remains unknown instead of becoming a
   fabricated unchanged state.
3. Ask the configured LLM to review the graph against the task. The review contains
   an assessment, the problem, cited step numbers, a next-step improvement,
   uncertainty and a continue/finish/stop recommendation.
4. Supply the latest review to the actor's next decision along with fresh controls.

Graph identity includes observed page text, controls, text/search input and select
values, and scroll position. Identical snapshots share a node. Repeated actions
from the same state, returning to an earlier state, and unchanged observations
produce warning signals. These are heuristics, not proof of failure: page noise
can hide a loop, and two different controls can have the same label. The reviewer
receives the full topology and an alternating trajectory of short historical page summaries with
chosen actions and execution outcomes, without old action lists. The latest
resulting page follows the last action when it was observed. It cannot infer
details omitted from those observations or summaries.

The reviewer can reject a premature `done` proposal by recommending continuation.
Invalid controls and browser timeouts allow the actor to re-observe and choose
again until the actor decision limit, with or without graph reflection. The failed
action and error are included in the next decision prompt. Scope-blocked
actions still stop immediately. No failed action is automatically
replayed. A malformed or failed reflection stops the run and preserves its raw
response when available. Verification still requires manual completion and its
page is excluded from graph/model observations.

Each run saves `action_graph.json` next to `trace.json`, updated at every edge and
review. It contains node snapshots, action targets, execution outcomes, warning
signals, raw reviewer responses, token usage and reflection timing. The trace
contains each review and the graph path. Batch summaries include graph reflection
calls, timing and usage. This adds up to one LLM call per decision, including
`done`; reviewer calls do not consume the actor's decision limit. Total agent
elapsed time includes these calls, and `graph_reflection_seconds` reports them
separately.

With `--memory`, the usual end-of-task reflection still runs after the independent
judge and enters RAG memory. Its condensed trajectory includes graph feedback
for nonsensitive task categories. Per-step graph reviews remain advisory, and
neither they nor the judge are guaranteed correct. The graph feature has offline
tests for feedback, repeated states, error recovery, completion review, step limits
and verification handling. Live performance needs a new experiment.

Memory-on now checks prior failed final pages before each decision, caching matches
by normalized URL for the current attempt. On a matching page it supplies failed
steps and reflection, omits `done`, and rejects a repeat of the last successful
`select` option when the control label uniquely matches. Other navigation remains
available. A different normalized destination clears these restrictions. This is
a URL heuristic: it can still block changed content at the same URL, and does not
guarantee a successful alternative or prevent every possible action loop.

Restart both memory-server processes after code changes, then restart the batch.
The outcome client detects the older matcher and stops with restart instructions
instead of silently accepting its incomplete matches. Restarting preserves SQLite
records. Memory-off does not use these historical failure guards.

## Redesigned memory architecture

`browser_agent/redesign/` implements the memory redesign: a task filter agent picks one of four scenarios, that
scenario's planner writes one plan, and the decision agent follows it. It reuses the browser layer, the judge and
the site map; the current agent is unchanged. See `browser_agent/redesign/README.md` for the parts and commands:

```bash
.venv/bin/python -m browser_agent.redesign build          # task DBs from recorded runs
.venv/bin/python -m browser_agent.redesign plan --hold-out  # offline check of the planners
.venv/bin/python -m browser_agent.redesign run --memory on --ids v3-013,v3-043
```

