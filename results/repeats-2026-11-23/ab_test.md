# A/B test: memory off (A) vs memory on (B), paired by task

## All 250 Amazon tasks (250 tasks; 1000 runs A, 1000 runs B)

| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |
| --- | --- | --- | --- | --- | --- | --- |
| Accuracy (share of runs passing) | 63.8% | 81.3% | +17.5% (+12.6% to +22.5%) | < 0.001 | < 0.001 | 106 / 27 |
| Average steps per run | 14.2 | 9.2 | -5.1 (-6.5 to -3.7) | < 0.001 | < 0.001 | 155 / 52 |

Secondary: on the 205 tasks both conditions passed at least once, passing runs took 8.2 steps with memory off and 6.1 with memory on (-2.1, 95% interval -3.0 to -1.3; p < 0.001).

## All seen tasks (150: 100 new seen + 50 original; memory on sees their task memory) (150 tasks; 600 runs A, 600 runs B)

| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |
| --- | --- | --- | --- | --- | --- | --- |
| Accuracy (share of runs passing) | 62.3% | 85.5% | +23.2% (+17.0% to +29.2%) | < 0.001 | < 0.001 | 71 / 10 |
| Average steps per run | 14.4 | 8.1 | -6.4 (-8.2 to -4.7) | < 0.001 | < 0.001 | 99 / 21 |

Secondary: on the 124 tasks both conditions passed at least once, passing runs took 8.1 steps with memory off and 5.6 with memory on (-2.5, 95% interval -3.6 to -1.5; p < 0.001).

## New tasks, seen (100) (100 tasks; 400 runs A, 400 runs B)

| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |
| --- | --- | --- | --- | --- | --- | --- |
| Accuracy (share of runs passing) | 64.5% | 89.8% | +25.2% (+18.5% to +32.2%) | < 0.001 | < 0.001 | 52 / 5 |
| Average steps per run | 14.8 | 7.2 | -7.6 (-9.8 to -5.5) | < 0.001 | < 0.001 | 74 / 9 |

Secondary: on the 89 tasks both conditions passed at least once, passing runs took 8.5 steps with memory off and 5.9 with memory on (-2.6, 95% interval -4.1 to -1.4; p < 0.001).

## New tasks, held-out (100) (100 tasks; 400 runs A, 400 runs B)

| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |
| --- | --- | --- | --- | --- | --- | --- |
| Accuracy (share of runs passing) | 66.0% | 75.0% | +9.0% (+1.8% to +16.8%) | 0.025 | 0.025 | 35 / 17 |
| Average steps per run | 13.9 | 10.9 | -3.1 (-5.2 to -0.9) | 0.007 | 0.014 | 56 / 31 |

Secondary: on the 81 tasks both conditions passed at least once, passing runs took 8.3 steps with memory off and 6.8 with memory on (-1.5, 95% interval -2.9 to -0.3; p 0.019).

## Original tasks (50, all seen) (50 tasks; 200 runs A, 200 runs B)

| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |
| --- | --- | --- | --- | --- | --- | --- |
| Accuracy (share of runs passing) | 58.0% | 77.0% | +19.0% (+6.5% to +31.5%) | 0.006 | 0.011 | 19 / 5 |
| Average steps per run | 13.8 | 9.7 | -4.1 (-7.2 to -1.1) | 0.013 | 0.013 | 25 / 12 |

Secondary: on the 35 tasks both conditions passed at least once, passing runs took 7.0 steps with memory off and 4.9 with memory on (-2.1, 95% interval -3.8 to -0.7; p 0.008).

## New tasks, all (200) (200 tasks; 800 runs A, 800 runs B)

| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |
| --- | --- | --- | --- | --- | --- | --- |
| Accuracy (share of runs passing) | 65.2% | 82.4% | +17.1% (+12.0% to +22.4%) | < 0.001 | < 0.001 | 87 / 22 |
| Average steps per run | 14.4 | 9.0 | -5.3 (-7.0 to -3.8) | < 0.001 | < 0.001 | 130 / 40 |

Secondary: on the 170 tasks both conditions passed at least once, passing runs took 8.4 steps with memory off and 6.3 with memory on (-2.1, 95% interval -3.1 to -1.2; p < 0.001).

## eBay transfer (50 tasks; memory on uses Amazon memory) (50 tasks; 50 runs A, 50 runs B)

| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |
| --- | --- | --- | --- | --- | --- | --- |
| Accuracy (share of runs passing) | 36.0% | 36.0% | +0.0% (-12.0% to +12.0%) | 1.000 | 1.000 | 5 / 5 |
| Average steps per run | 6.8 | 6.0 | -0.8 (-2.3 to +0.5) | 0.308 | 0.615 | 21 / 11 |

Secondary: on the 13 tasks both conditions passed at least once, passing runs took 5.3 steps with memory off and 4.4 with memory on (-0.9, 95% interval -2.1 to +0.0; p 0.186).

Per task: accuracy = share of its runs passing; steps = mean over its runs (runs that hit the 40-step limit count as 40). Test: two-sided paired sign-flip permutation test on per-task differences; intervals bootstrap tasks; Holm correction over the two primary questions in each group. Runs stopped by an OpenAI server error or a missed Amazon sign-in are left out.
