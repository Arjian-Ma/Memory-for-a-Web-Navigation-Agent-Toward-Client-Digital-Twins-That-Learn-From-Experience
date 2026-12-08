# Data

| File | What it is |
| --- | --- |
| `task_memory.sqlite3` | Task memory after every memory-off run of the evaluation: 678 passing runs (`successes`) and 622 failed runs (`failures`). |
| `task_memory_without_heldout.sqlite3` | The same memory with every record of the 100 held-out tasks removed (414 passes, 408 failures). Memory-on rounds 2–4 read exactly these records; the demo launcher uses this file. |

`scripts/use_paper_data.sh` copies them to `redesign_memory/`, where the agent reads task memory by default
(`REDESIGN_MEMORY_DB` points it at another file).

Each record holds the goal, the route (page, control and action for every step), the final page and title, and the
judge's reason; a failure also holds the failing step, its cause, a short reflection, pages to avoid and steps worth
keeping. Passing routes also count how often they were replayed and where a replay broke.

## Site map: not included

The site map (`site_map/site_map.sqlite3`, about 100 MB, and `site_map_no_heldout.sqlite3`, about 98 MB) holds about
11,600 Amazon pages and the links between them. It is left out because each file is close to GitHub's 100 MB limit
and because a few page summaries contain text from the test account's own pages (for example its name on Amazon
Photos). Rebuild it with `scripts/build_site_map.sh` and `scripts/build_site_map_no_heldout.py`, or copy `site_map/`
from the original project folder (`Week_7/browser-agent/site_map/`).
