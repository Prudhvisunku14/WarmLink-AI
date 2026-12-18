# Benchmark tables, raw

Produced by `py -3.12 -X utf8 -B tools\benchmark_5b1.py --repeat 5 --road-graph --markdown bench.md` on 2026-12-18 (Windows 11, Python 3.12). Phase 5B and Phase 5B.1 on identical frozen snapshots of the SIMULATED demonstration (fixed seed, fixed clock 2026-12-18 10:00 IST) on the 382 real DUSIB shelters.

Every cell is measured by the tool; none is typed in. Timings vary with the machine; plans do not. Interpretation and caveats: [performance-improvements.md](performance-improvements.md).

### Provider: Estimated travel time — simulation model

| Pickups | Method | Blankets | Trips | Shelters covered | Unfulfilled | Distance km | Time min | Utilisation % | Backup coverage % | Runtime ms (mean / median / worst) | Optimality |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 5 | First eligible | 133 | 5 | 5 | 0 | 90.2 | 353 | 57 | 60 | 0.04 / 0.04 / 0.06 | heuristic |
| 5 | Nearest feasible | 125 | 4 | 4 | 8 | 46.8 | 204 | 63 | 75 | 0.06 / 0.05 / 0.07 | heuristic |
| 5 | Phase 5B optimisation | 133 | 5 | 5 | 0 | 80.2 | 325 | 56 | 60 | 0.21 / 0.2 / 0.27 | proven |
| 5 | Phase 5B.1 optimisation | 133 | 5 | 5 | 0 | 80.2 | 325 | 56 | 60 | 0.32 / 0.28 / 0.45 | proven |
| 5 | Phase 5B.1 + multi-stop trips | 133 | 5 | 5 | 0 | 80.2 | 325 | 56 | 60 | 1.43 / 1.48 / 1.86 | heuristic (single-delivery optimum, then local search) |
| 10* | First eligible | 178 | 8 | 8 | 65 | 144.5 | 557 | 57 | 38 | 0.07 / 0.06 / 0.08 | heuristic |
| 10* | Nearest feasible | 170 | 7 | 7 | 73 | 77.9 | 344 | 64 | 86 | 0.07 / 0.07 / 0.09 | heuristic |
| 10* | Phase 5B optimisation | 220 | 8 | 8 | 23 | 91.3 | 398 | 72 | 38 | 0.33 / 0.32 / 0.36 | proven |
| 10* | Phase 5B.1 optimisation | 220 | 8 | 8 | 23 | 91.3 | 398 | 72 | 38 | 0.4 / 0.39 / 0.43 | proven |
| 10* | Phase 5B.1 + multi-stop trips | 220 | 7 | 8 | 23 | 77.2 | 352 | 75 | 50 | 2.24 / 1.91 / 2.94 | heuristic (single-delivery optimum, then local search) |
| 15* | First eligible | 183 | 9 | 9 | 197 | 157.5 | 604 | 57 | 33 | 0.09 / 0.09 / 0.1 | heuristic |
| 15* | Nearest feasible | 185 | 9 | 9 | 195 | 101.2 | 438 | 62 | 89 | 0.1 / 0.1 / 0.12 | heuristic |
| 15* | Phase 5B optimisation | 265 | 10 | 10 | 115 | 139.9 | 563 | 78 | 0 | 0.52 / 0.51 / 0.55 | proven |
| 15* | Phase 5B.1 optimisation | 265 | 10 | 10 | 115 | 139.9 | 563 | 78 | 0 | 0.62 / 0.62 / 0.65 | proven |
| 15* | Phase 5B.1 + multi-stop trips | 275 | 10 | 11 | 105 | 143.4 | 585 | 81 | 0 | 1.63 / 1.6 / 1.71 | heuristic (single-delivery optimum, then local search) |
| 20* | First eligible | 191 | 10 | 9 | 342 | 172.6 | 665 | 57 | 0 | 0.1 / 0.1 / 0.11 | heuristic |
| 20* | Nearest feasible | 215 | 10 | 10 | 318 | 115.5 | 493 | 64 | 0 | 0.12 / 0.12 / 0.13 | heuristic |
| 20* | Phase 5B optimisation | 280 | 10 | 10 | 253 | 136.9 | 556 | 83 | 0 | 0.74 / 0.7 / 0.91 | proven |
| 20* | Phase 5B.1 optimisation | 280 | 10 | 10 | 253 | 136.9 | 556 | 83 | 0 | 0.79 / 0.78 / 0.85 | proven |
| 20* | Phase 5B.1 + multi-stop trips | 290 | 10 | 11 | 243 | 142.2 | 584 | 86 | 0 | 4.99 / 5.1 / 6.33 | heuristic (single-delivery optimum, then local search) |
| 25* | First eligible | 191 | 10 | 9 | 457 | 172.6 | 665 | 57 | 0 | 0.14 / 0.13 / 0.15 | heuristic |
| 25* | Nearest feasible | 215 | 10 | 10 | 433 | 115.5 | 493 | 64 | 0 | 0.16 / 0.15 / 0.17 | heuristic |
| 25* | Phase 5B optimisation | 280 | 10 | 10 | 368 | 130.3 | 538 | 83 | 0 | 0.96 / 0.97 / 1.02 | proven |
| 25* | Phase 5B.1 optimisation | 280 | 10 | 10 | 368 | 130.3 | 538 | 83 | 0 | 1.09 / 1.08 / 1.16 | proven |
| 25* | Phase 5B.1 + multi-stop trips | 290 | 9 | 11 | 358 | 123.7 | 525 | 91 | 27 | 11.42 / 11.4 / 11.68 | heuristic (single-delivery optimum, then local search) |
| 50* | First eligible | 206 | 13 | 10 | 815 | 199.7 | 777 | 58 | 0 | 0.31 / 0.3 / 0.37 | heuristic |
| 50* | Nearest feasible | 230 | 13 | 11 | 791 | 142.6 | 605 | 65 | 0 | 0.34 / 0.33 / 0.35 | heuristic |
| 50* | Phase 5B optimisation | 298 | 13 | 12 | 723 | 153.0 | 635 | 84 | 0 | 2.19 / 2.17 / 2.26 | proven |
| 50* | Phase 5B.1 optimisation | 298 | 13 | 12 | 723 | 153.0 | 635 | 84 | 0 | 2.43 / 2.4 / 2.56 | proven |
| 50* | Phase 5B.1 + multi-stop trips | 308 | 13 | 13 | 713 | 161.6 | 674 | 87 | 0 | 14.35 / 14.09 / 18.13 | heuristic (single-delivery optimum, then local search) |
| 100* | First eligible | 211 | 14 | 10 | 1558 | 204.4 | 817 | 58 | 0 | 0.64 / 0.62 / 0.77 | heuristic |
| 100* | Nearest feasible | 235 | 14 | 11 | 1534 | 147.3 | 645 | 65 | 0 | 0.68 / 0.68 / 0.7 | heuristic |
| 100* | Phase 5B optimisation | 305 | 14 | 11 | 1464 | 164.5 | 695 | 84 | 0 | 5.44 / 5.23 / 6.3 | proven |
| 100* | Phase 5B.1 optimisation | 305 | 14 | 11 | 1464 | 164.5 | 695 | 84 | 0 | 6.37 / 6.23 / 6.78 | proven |
| 100* | Phase 5B.1 + multi-stop trips | 333 | 14 | 11 | 1436 | 199.6 | 835 | 92 | 0 | 33.92 / 33.4 / 36.83 | heuristic (single-delivery optimum, then local search) |

Backup analysis for every planned pickup (budget 8 s each version), memory of one solve, and the first-build versus cached travel matrix:

| Pickups | Phase 5B backups | Phase 5B.1 backups | Memory 5B MB | Memory 5B.1 MB | Matrix first build ms | Matrix cached ms | Pairs (feasible/evaluated) | Exhaustive optimum |
|---:|---|---|---:|---:|---:|---:|---|---|
| 5 | 0.0 s, 5/5 | 0.0 s, 5/5 | 0.01 | 0.01 | 12.7 | 0.565 | 20/190 | 133 (5B =, 5B.1 =) |
| 10* | 0.0 s, 8/8 | 0.016 s, 8/8 | 0.02 | 0.02 | 20.2 | 0.512 | 42/380 | 220 (5B =, 5B.1 =) |
| 15* | 0.016 s, 10/10 | 0.0 s, 10/10 | 0.03 | 0.03 | 30.8 | 0.523 | 59/570 | not run (space too large) |
| 20* | 0.016 s, 10/10 | 0.0 s, 10/10 | 0.03 | 0.03 | 38.3 | 0.486 | 73/760 | not run (space too large) |
| 25* | 0.032 s, 10/10 | 0.0 s, 10/10 | 0.06 | 0.06 | 50.1 | 0.496 | 95/950 | not run (space too large) |
| 50* | 0.109 s, 13/13 | 0.0 s, 13/13 | 0.08 | 0.11 | 88.6 | 0.507 | 220/1900 | not run (space too large) |
| 100* | 0.328 s, 14/14 | 0.016 s, 14/14 | 0.24 | 0.25 | 216.7 | 1.922 | 363/3800 | not run (space too large) |

\* topped up with synthetic pickups (fixed seed) because the demonstration seeder cannot post that many within stock and demand: 10 pickups = 9 seeded + 1 synthetic, 15 pickups = 14 seeded + 1 synthetic, 20 pickups = 19 seeded + 1 synthetic, 25 pickups = 24 seeded + 1 synthetic, 50 pickups = 46 seeded + 4 synthetic, 100 pickups = 67 seeded + 33 synthetic.

### Provider: Road-network route

| Pickups | Method | Blankets | Trips | Shelters covered | Unfulfilled | Distance km | Time min | Utilisation % | Backup coverage % | Runtime ms (mean / median / worst) | Optimality |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 5 | First eligible | 125 | 4 | 4 | 8 | 60.3 | 234 | 70 | 100 | 0.03 / 0.03 / 0.04 | heuristic |
| 5 | Nearest feasible | 125 | 4 | 4 | 8 | 47.5 | 204 | 63 | 75 | 0.04 / 0.04 / 0.05 | heuristic |
| 5 | Phase 5B optimisation | 125 | 4 | 4 | 8 | 42.4 | 198 | 57 | 75 | 0.19 / 0.17 / 0.25 | proven |
| 5 | Phase 5B.1 optimisation | 125 | 4 | 4 | 8 | 42.4 | 198 | 57 | 75 | 0.29 / 0.28 / 0.34 | proven |
| 5 | Phase 5B.1 + multi-stop trips | 125 | 4 | 4 | 8 | 42.4 | 198 | 57 | 75 | 2.32 / 0.7 / 5.62 | heuristic (single-delivery optimum, then local search) |
| 10* | First eligible | 220 | 8 | 8 | 23 | 128.0 | 478 | 71 | 38 | 0.06 / 0.06 / 0.06 | heuristic |
| 10* | Nearest feasible | 170 | 7 | 7 | 73 | 82.0 | 358 | 64 | 86 | 0.07 / 0.06 / 0.08 | heuristic |
| 10* | Phase 5B optimisation | 220 | 8 | 8 | 23 | 94.7 | 403 | 72 | 25 | 0.28 / 0.28 / 0.32 | proven |
| 10* | Phase 5B.1 optimisation | 220 | 8 | 8 | 23 | 94.7 | 403 | 72 | 25 | 0.36 / 0.36 / 0.39 | proven |
| 10* | Phase 5B.1 + multi-stop trips | 220 | 7 | 8 | 23 | 80.2 | 352 | 75 | 38 | 10.71 / 1.7 / 28.81 | heuristic (single-delivery optimum, then local search) |
| 15* | First eligible | 225 | 9 | 9 | 155 | 143.0 | 529 | 71 | 33 | 0.16 / 0.16 / 0.17 | heuristic |
| 15* | Nearest feasible | 185 | 9 | 9 | 195 | 109.0 | 460 | 62 | 89 | 0.18 / 0.18 / 0.2 | heuristic |
| 15* | Phase 5B optimisation | 255 | 10 | 10 | 125 | 142.2 | 559 | 75 | 0 | 0.84 / 0.82 / 0.89 | proven |
| 15* | Phase 5B.1 optimisation | 255 | 10 | 10 | 125 | 142.2 | 559 | 75 | 0 | 0.98 / 1.05 / 1.08 | proven |
| 15* | Phase 5B.1 + multi-stop trips | 255 | 9 | 10 | 125 | 127.8 | 508 | 78 | 20 | 43.64 / 2.1 / 126.74 | heuristic (single-delivery optimum, then local search) |
| 20* | First eligible | 233 | 10 | 9 | 300 | 159.7 | 590 | 69 | 0 | 0.1 / 0.1 / 0.11 | heuristic |
| 20* | Nearest feasible | 215 | 10 | 10 | 318 | 124.7 | 516 | 64 | 0 | 0.11 / 0.11 / 0.13 | heuristic |
| 20* | Phase 5B optimisation | 280 | 10 | 10 | 253 | 145.3 | 563 | 83 | 0 | 0.61 / 0.61 / 0.64 | proven |
| 20* | Phase 5B.1 optimisation | 280 | 10 | 10 | 253 | 145.3 | 563 | 83 | 0 | 0.74 / 0.74 / 0.77 | proven |
| 20* | Phase 5B.1 + multi-stop trips | 290 | 10 | 11 | 243 | 150.4 | 588 | 86 | 0 | 85.06 / 3.49 / 248.24 | heuristic (single-delivery optimum, then local search) |
| 25* | First eligible | 233 | 10 | 9 | 415 | 159.7 | 590 | 69 | 0 | 0.13 / 0.12 / 0.15 | heuristic |
| 25* | Nearest feasible | 215 | 10 | 10 | 433 | 124.7 | 516 | 64 | 0 | 0.15 / 0.14 / 0.17 | heuristic |
| 25* | Phase 5B optimisation | 280 | 10 | 10 | 368 | 138.5 | 546 | 83 | 0 | 1.11 / 0.92 / 1.68 | proven |
| 25* | Phase 5B.1 optimisation | 280 | 10 | 10 | 368 | 138.5 | 546 | 83 | 0 | 1.81 / 1.93 / 2.05 | proven |
| 25* | Phase 5B.1 + multi-stop trips | 290 | 9 | 11 | 358 | 130.8 | 525 | 91 | 27 | 175.52 / 10.21 / 506.42 | heuristic (single-delivery optimum, then local search) |
| 50* | First eligible | 248 | 13 | 10 | 773 | 188.3 | 713 | 70 | 0 | 0.31 / 0.3 / 0.37 | heuristic |
| 50* | Nearest feasible | 230 | 13 | 11 | 791 | 154.4 | 641 | 65 | 0 | 0.34 / 0.34 / 0.35 | heuristic |
| 50* | Phase 5B optimisation | 298 | 13 | 12 | 723 | 167.1 | 663 | 84 | 0 | 3.51 / 3.82 / 3.99 | proven |
| 50* | Phase 5B.1 optimisation | 298 | 13 | 12 | 723 | 167.1 | 663 | 84 | 0 | 2.45 / 2.44 / 2.62 | proven |
| 50* | Phase 5B.1 + multi-stop trips | 308 | 13 | 13 | 713 | 176.4 | 694 | 87 | 0 | 710.36 / 11.24 / 2110.1 | heuristic (single-delivery optimum, then local search) |
| 100* | First eligible | 248 | 13 | 10 | 1521 | 188.3 | 713 | 70 | 0 | 0.61 / 0.6 / 0.67 | heuristic |
| 100* | Nearest feasible | 230 | 13 | 11 | 1539 | 154.4 | 641 | 65 | 0 | 0.76 / 0.74 / 0.91 | heuristic |
| 100* | Phase 5B optimisation | 300 | 13 | 11 | 1469 | 166.7 | 656 | 84 | 0 | 4.12 / 4.13 / 4.28 | proven |
| 100* | Phase 5B.1 optimisation | 300 | 13 | 11 | 1469 | 166.7 | 656 | 84 | 0 | 5.63 / 5.5 / 6.22 | proven |
| 100* | Phase 5B.1 + multi-stop trips | 335 | 13 | 11 | 1434 | 205.1 | 814 | 94 | 0 | 5232.25 / 24.44 / 15649.16 | heuristic (single-delivery optimum, then local search) |

Backup analysis for every planned pickup (budget 8 s each version), memory of one solve, and the first-build versus cached travel matrix:

| Pickups | Phase 5B backups | Phase 5B.1 backups | Memory 5B MB | Memory 5B.1 MB | Matrix first build ms | Matrix cached ms | Pairs (feasible/evaluated) | Exhaustive optimum |
|---:|---|---|---:|---:|---:|---:|---|---|
| 5 | 0.0 s, 4/4 | 0.0 s, 4/4 | 0.01 | 0.01 | 5757.2 | 9.556 | 18/190 | 125 (5B =, 5B.1 =) |
| 10* | 0.016 s, 8/8 | 0.0 s, 8/8 | 0.01 | 0.02 | 7889.3 | 19.772 | 40/380 | 220 (5B =, 5B.1 =) |
| 15* | 0.015 s, 10/10 | 0.0 s, 10/10 | 0.02 | 0.03 | 8987.8 | 39.485 | 56/570 | not run (space too large) |
| 20* | 0.016 s, 10/10 | 0.0 s, 10/10 | 0.03 | 0.03 | 9587.7 | 38.086 | 69/760 | not run (space too large) |
| 25* | 0.016 s, 10/10 | 0.015 s, 10/10 | 0.04 | 0.05 | 9883.9 | 49.91 | 89/950 | not run (space too large) |
| 50* | 0.078 s, 13/13 | 0.016 s, 13/13 | 0.08 | 0.1 | 13761.9 | 212.488 | 205/1900 | not run (space too large) |
| 100* | 0.156 s, 13/13 | 0.015 s, 13/13 | 0.18 | 0.21 | 21911.9 | 224.146 | 335/3800 | not run (space too large) |

\* topped up with synthetic pickups (fixed seed) because the demonstration seeder cannot post that many within stock and demand: 10 pickups = 9 seeded + 1 synthetic, 15 pickups = 14 seeded + 1 synthetic, 20 pickups = 19 seeded + 1 synthetic, 25 pickups = 24 seeded + 1 synthetic, 50 pickups = 46 seeded + 4 synthetic, 100 pickups = 67 seeded + 33 synthetic.
