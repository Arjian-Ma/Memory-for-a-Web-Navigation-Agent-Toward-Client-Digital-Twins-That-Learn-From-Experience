# Reworded task: paraphrases_v3-013.json

8 runs. Pass rates with 95% Wilson intervals.

| Condition | Runs | Passed | Pass rate (95% CI) | Mean steps | Mean model calls | Mean tokens | Mean seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| memory off | 4 | 1 | 25% (5%–70%) | 21.75 | 22.5 | 300960.25 | 85.93 |
| memory on | 4 | 4 | 100% (51%–100%) | 3.0 | 3.75 | 14512.25 | 16.82 |

**Memory on:** scenarios same 4; pass rate by scenario same 4/4; mean replayed steps 2.0; replayed route broke in 0 runs; left the plan in 0; re-planned in 0.

**Memory off by group:** close rewording 1/4

**Memory on by group:** close rewording 4/4

## Failed runs

| Run | Condition | Scenario | Task | Reason |
| --- | --- | --- | --- | --- |
| 002-off | off |  | Open the notification preferences page on Amazon. Do not change any se | The agent did not finish (action_limit). |
| 003-off | off |  | Navigate to your Amazon notification preferences. Don't change anythin | Gold page check failed: the final page is not the gold page: its URL path differs; missing page text 'Account  |
| 004-off | off |  | Take me to the Notification Preferences page for this account. | The agent did not finish (action_limit). |
