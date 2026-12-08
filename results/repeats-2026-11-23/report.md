# 4 runs per task: memory off vs memory on (250 tasks)

## Progress

| Tasks | Condition | Round | Done | Status | Left out (API error / missed sign-in) |
| --- | --- | --- | --- | --- | --- |
| v4 | Memory off | 1 | 200 / 200 | finished, finished | 0 |
| v4 | Memory off | 2 | 200 / 200 | finished | 0 |
| v4 | Memory off | 3 | 200 / 200 | finished | 0 |
| v4 | Memory off | 4 | 200 / 200 | finished | 0 |
| v4 | Memory on | 1 | 200 / 200 | finished, finished | 0 |
| v4 | Memory on | 2 | 200 / 200 | finished | 0 |
| v4 | Memory on | 3 | 200 / 200 | finished | 0 |
| v4 | Memory on | 4 | 200 / 200 | finished, finished, finished | 0 |
| v3 | Memory off | 1 | 50 / 50 | finished | 0 |
| v3 | Memory off | 2 | 50 / 50 | finished | 0 |
| v3 | Memory off | 3 | 50 / 50 | finished | 0 |
| v3 | Memory off | 4 | 50 / 50 | finished | 0 |
| v3 | Memory on | 1 | 50 / 50 | finished | 0 |
| v3 | Memory on | 2 | 50 / 50 | finished | 0 |
| v3 | Memory on | 3 | 50 / 50 | finished | 0 |
| v3 | Memory on | 4 | 50 / 50 | finished | 0 |
| ebay | Memory off | 1 | 50 / 50 | finished | 0 |
| ebay | Memory off | 2 | 0 / 50 | not started | 0 |
| ebay | Memory off | 3 | 0 / 50 | not started | 0 |
| ebay | Memory off | 4 | 0 / 50 | not started | 0 |
| ebay | Memory on | 1 | 50 / 50 | finished | 0 |
| ebay | Memory on | 2 | 0 / 50 | not started | 0 |
| ebay | Memory on | 3 | 0 / 50 | not started | 0 |
| ebay | Memory on | 4 | 0 / 50 | not started | 0 |

## All 250 Amazon tasks

| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memory off | 250 | 1000 | 64% (59%–68%) | 4/4: 102 · 3/4: 42 · 2/4: 35 · 1/4: 34 · 0/4: 37 (of 250) | 14.2 · 6 · 1–40 | 228k | 14.6 | 67 | 177 |
| Memory on | 250 | 1000 | 81% (77%–85%) | 4/4: 171 · 3/4: 27 · 2/4: 18 · 1/4: 12 · 0/4: 22 (of 250) | 9.2 · 5 · 0–40 | 140k | 9.5 | 47 | 83 |

## All seen tasks (150: 100 new seen + 50 original; memory on sees their task memory)

| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memory off | 150 | 600 | 62% (56%–68%) | 4/4: 61 · 3/4: 21 · 2/4: 22 · 1/4: 23 · 0/4: 23 (of 150) | 14.4 · 6 · 1–40 | 232k | 14.8 | 68 | 116 |
| Memory on | 150 | 600 | 86% (81%–90%) | 4/4: 113 · 3/4: 15 · 2/4: 6 · 1/4: 4 · 0/4: 12 (of 150) | 8.1 · 5 · 0–40 | 96k | 7.2 | 37 | 39 |

## New tasks, seen (100)

| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memory off | 100 | 400 | 64% (57%–72%) | 4/4: 41 · 3/4: 16 · 2/4: 14 · 1/4: 18 · 0/4: 11 (of 100) | 14.8 · 6 · 1–40 | 255k | 15.1 | 73 | 81 |
| Memory on | 100 | 400 | 90% (85%–94%) | 4/4: 77 · 3/4: 14 · 2/4: 3 · 1/4: 3 · 0/4: 3 (of 100) | 7.2 · 5 · 2–40 | 83k | 6.1 | 34 | 16 |

## New tasks, held-out (100)

| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memory off | 100 | 400 | 66% (59%–73%) | 4/4: 41 · 3/4: 21 · 2/4: 13 · 1/4: 11 · 0/4: 14 (of 100) | 13.9 · 6 · 1–40 | 222k | 14.3 | 65 | 61 |
| Memory on | 100 | 400 | 75% (68%–82%) | 4/4: 58 · 3/4: 12 · 2/4: 12 · 1/4: 8 · 0/4: 10 (of 100) | 10.9 · 5 · 0–40 | 207k | 12.9 | 63 | 44 |

## Original tasks (50, all seen)

| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memory off | 50 | 200 | 58% (46%–69%) | 4/4: 20 · 3/4: 5 · 2/4: 8 · 1/4: 5 · 0/4: 12 (of 50) | 13.8 · 6 · 1–40 | 188k | 14.0 | 57 | 35 |
| Memory on | 50 | 200 | 77% (66%–87%) | 4/4: 36 · 3/4: 1 · 2/4: 3 · 1/4: 1 · 0/4: 9 (of 50) | 9.7 · 5 · 0–40 | 121k | 9.4 | 42 | 23 |

## New tasks, all (200)

| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memory off | 200 | 800 | 65% (60%–70%) | 4/4: 82 · 3/4: 37 · 2/4: 27 · 1/4: 29 · 0/4: 25 (of 200) | 14.4 · 6 · 1–40 | 239k | 14.7 | 69 | 142 |
| Memory on | 200 | 800 | 82% (78%–86%) | 4/4: 135 · 3/4: 26 · 2/4: 15 · 1/4: 11 · 0/4: 13 (of 200) | 9.0 · 5 · 0–40 | 145k | 9.5 | 48 | 60 |

## eBay transfer (50 tasks; memory on uses Amazon memory)

| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memory off | 50 | 50 | 36% (22%–50%) | 1/1: 18 · 0/1: 32 (of 50) | 6.8 · 6 · 2–33 | 46k | 6.9 | 25 | 0 |
| Memory on | 50 | 50 | 36% (24%–48%) | 1/1: 18 · 0/1: 32 (of 50) | 6.0 · 5.5 · 1–40 | 39k | 7.6 | 28 | 1 |

Pass rate = mean over tasks of each task's share of passing runs; intervals bootstrap the tasks. Runs that stopped on an OpenAI server error or a missed Amazon sign-in are left out. The A/B test (permutation tests) is in ab_test.md.
