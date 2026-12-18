# Algorithm comparison and performance

**All figures on this page come from simulated instances.** They describe this code on synthetic data and one development laptop (Windows 11, Python 3.12). They are not operational results.

## Methods

All three receive identical pickups, volunteers, eligibility decisions, stock and demand. Only the way a volunteer is chosen differs.

* **A. First eligible**: pickups in id order; each takes the first eligible free volunteer in code order.
* **B. Nearest feasible**: pickups in id order; each takes the eligible free volunteer closest to its collection point.
* **C. WarmLink**: the lexicographic optimiser described in [geographical-optimisation.md](geographical-optimisation.md).

## Allocation quality

Means over 20 seeded instances per size (5 instances at 50 and 100 pickups), about 1.6 volunteers per pickup.

| Pickups | Method | Blankets assigned | Pickups covered | km per 100 blankets | Total minutes | Capacity used | Pickups with a free backup |
|---:|---|---:|---:|---:|---:|---:|---:|
| 5 | A | 88 | 4.1 | 225 | 551 | 34% | **52%** |
| 5 | B | 91 | 4.2 | 228 | **543** | 33% | 44% |
| 5 | C | **101** | **4.4** | **182** | 556 | **41%** | 38% |
| 10 | A | 214 | 8.8 | 150 | 1,090 | 38% | **65%** |
| 10 | B | 201 | 8.6 | 137 | **949** | 37% | 58% |
| 10 | C | **239** | **9.3** | **123** | 1,006 | **45%** | 62% |
| 12 | A | 245 | 10.5 | 169 | 1,379 | 38% | **62%** |
| 12 | B | 255 | 10.8 | 136 | **1,200** | 39% | 54% |
| 12 | C | **276** | **11.4** | **135** | 1,266 | **44%** | 58% |
| 15 | A | 340 | 14.1 | 152 | 1,835 | 38% | **72%** |
| 15 | B | 341 | 14.3 | 126 | 1,553 | 38% | 68% |
| 15 | C | **368** | **14.8** | **118** | **1,540** | **43%** | 71% |
| 20 | A | 440 | 18.7 | 159 | 2,456 | 37% | **67%** |
| 20 | B | 420 | 18.1 | 129 | **1,972** | 36% | 66% |
| 20 | C | **485** | **19.6** | **123** | 2,104 | **43%** | 65% |
| 25 | A | 563 | 23.9 | 161 | 3,178 | 39% | 62% |
| 25 | B | 547 | 23.4 | 128 | **2,535** | 38% | 63% |
| 25 | C | **603** | **24.9** | **123** | 2,630 | **44%** | **75%** |
| 50 | A | 1,261 | 49.4 | 145 | 6,477 | 41% | 85% |
| 50 | B | 1,143 | 46.8 | 114 | **4,870** | 38% | 77% |
| 50 | C | **1,288** | **50.0** | **107** | 4,882 | **47%** | **98%** |
| 100 | A | **2,478** | **100.0** | 144 | 12,685 | 43% | 96% |
| 100 | B | 2,342 | 97.2 | 107 | 9,399 | 38% | 74% |
| 100 | C | **2,478** | **100.0** | **100** | **9,001** | **48%** | **99%** |

No method produced a deadline violation: all three choose only among pairs already proved feasible.

## Reading the table

* C assigns the most blankets at every size, as it must: that is its first objective and it solves it exactly. The gain over the better baseline is about 2% to 12%, largest when volunteers are scarce. At 100 pickups there are enough volunteers that A also covers everything, and C's advantage is only distance and time.
* C does **not** always have the shortest total time. B is often faster in total because it delivers fewer blankets, or because C accepts a longer journey to deliver more.
* C does **not** always leave the best backup coverage. Up to 20 pickups, A leaves more pickups with a free backup than C does; at 5 pickups the gap is 52% against 38%. Objective 5 is only a tie-break proxy.

## Running time

Median seconds, worst case in brackets.

| Pickups | Volunteers | Routes | Optimal plan | Proven | Criticality, all volunteers | Proven | Backups for every assigned pickup | Finished inside 8 s |
|---:|---:|---:|---:|:---:|---:|:---:|---:|:---:|
| 5 | 10 | 0.00 | 0.00 (0.00) | 20/20 | 0.00 (0.00) | 20/20 | 0.00 (0.00) | 20/20 |
| 10 | 18 | 0.01 | 0.00 (0.00) | 20/20 | 0.00 (0.01) | 20/20 | 0.01 (0.04) | 20/20 |
| 12 | 21 | 0.01 | 0.00 (0.00) | 20/20 | 0.00 (0.01) | 20/20 | 0.02 (0.05) | 20/20 |
| 15 | 26 | 0.02 | 0.00 (0.00) | 20/20 | 0.01 (0.02) | 20/20 | 0.08 (0.12) | 20/20 |
| 20 | 34 | 0.03 | 0.00 (0.00) | 20/20 | 0.02 (0.02) | 20/20 | 0.22 (0.30) | 20/20 |
| 25 | 42 | 0.04 | 0.00 (0.00) | 20/20 | 0.04 (0.06) | 20/20 | 0.54 (0.77) | 20/20 |
| 50 | 82 | 0.17 | 0.01 (0.01) | 5/5 | 0.42 (0.49) | 5/5 | 8.01 (8.01) | **1/5** |
| 100 | 162 | 0.74 | 0.04 (0.08) | 5/5 | 3.30 (4.50) | 5/5 | 8.04 (8.06) | **0/5** |

## Honest bounds

* These instances are generated the way the board works: pickups are posted within stock and demand, so the optimiser rarely has to branch. Heavily oversubscribed stock can make the search exponential; it then stops at its limit and reports a bound.
* Checking backups for *every* assigned pickup in one go does not finish within 8 seconds from about 50 pickups. Route Intelligence computes backups for the selected pickup only. Untested candidates are reported as *Solver timeout*.
* The Phase 5A measurements (8 s for 15 to 20 pickups) were of the Phase 4 search solver. Phase 5B routes boards without route offers through the matching solver; the 15-pickup demonstration analysis now takes about 0.1 s. Boards with legacy route offers still use the Phase 4 solver and its old limits.

## Reproduce

```powershell
py -3.12 -X utf8 -B tools\benchmark_routing.py
```

About two minutes. Allocation figures are deterministic for the same seeds; running times depend on the machine.
