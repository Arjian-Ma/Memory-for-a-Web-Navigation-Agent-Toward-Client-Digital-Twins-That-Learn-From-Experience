# Similar tasks: similar_v3-043.json

2 runs. Pass rates with 95% Wilson intervals.

| Condition | Runs | Passed | Pass rate (95% CI) | Mean steps | Mean model calls | Mean tokens | Mean seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| memory off | 1 | 0 | 0% (0%–79%) | 0.0 | 1.0 | 0.0 | 11.05 |
| memory on | 1 | 0 | 0% (0%–79%) | 2.0 | 3.0 | 0.0 | 36.02 |

**Memory on:** scenarios explore 1; pass rate by scenario explore 0/1; mean replayed steps 2.0; replayed route broke in 0 runs; left the plan in 0; re-planned in 0.

**Memory off by group:** same product, other price 0/1

**Memory on by group:** same product, other price 0/1

## Failed runs

| Run | Condition | Scenario | Task | Reason |
| --- | --- | --- | --- | --- |
| 001-on | on | explore | Search for "desk lamp", set the maximum price to at most $20, and fini | The agent did not finish (error). |
| 001-off | off |  | Search for "desk lamp", set the maximum price to at most $20, and fini | The agent did not finish (error). |
