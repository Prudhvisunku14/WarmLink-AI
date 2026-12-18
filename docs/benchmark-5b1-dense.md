# Benchmark tables, raw

Produced by `py -3.12 -X utf8 -B tools\benchmark_5b1.py --dense 5,10,15,20,25,50,100 --seeds 3 --cap 20 --markdown dense.md` on 2026-12-18 (Windows 11, Python 3.12). Phase 5B and Phase 5B.1 on identical dense SYNTHETIC instances (`tools/benchmark_routing.py`, seeds 1000 x size + k). Not real operations.

Every cell is measured by the tool; none is typed in. Timings vary with the machine; plans do not. Interpretation and caveats: [performance-improvements.md](performance-improvements.md).

### Dense synthetic instances (about 1.6 volunteers per pickup; backup analysis for every planned pickup; Phase 5B stopped at 20 s)

| Pickups | Seed | Volunteers | Feasible pairs | Planned | Solve 5B ms | Solve 5B.1 ms | Criticality 5B s | Criticality 5B.1 s | Backups 5B s (done) | Backups 5B.1 s | 5B.1 backups complete / exact | Agreement (plan value, criticality, backups) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|
| 5 | 5000 | 10 | 19 | 5 | 0.2 | 0.3 | 0.001 | 0.0 | 0.002 (5/5) | 0.0 | yes / yes | yes, yes, yes |
| 5 | 5001 | 10 | 16 | 4 | 0.1 | 0.2 | 0.0 | 0.0 | 0.001 (4/4) | 0.0 | yes / yes | yes, yes, yes |
| 5 | 5002 | 10 | 10 | 4 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 (4/4) | 0.0 | yes / yes | yes, yes, yes |
| 10 | 10000 | 18 | 67 | 10 | 0.7 | 0.8 | 0.004 | 0.002 | 0.03 (10/10) | 0.001 | yes / yes | yes, yes, yes |
| 10 | 10001 | 18 | 79 | 10 | 0.7 | 0.8 | 0.004 | 0.003 | 0.025 (10/10) | 0.001 | yes / yes | yes, yes, yes |
| 10 | 10002 | 18 | 74 | 10 | 0.4 | 0.5 | 0.006 | 0.001 | 0.027 (10/10) | 0.001 | yes / yes | yes, yes, yes |
| 15 | 15000 | 26 | 88 | 13 | 0.6 | 0.7 | 0.007 | 0.001 | 0.042 (13/13) | 0.001 | yes / yes | yes, yes, yes |
| 15 | 15001 | 26 | 158 | 15 | 0.7 | 0.9 | 0.011 | 0.002 | 0.091 (15/15) | 0.002 | yes / yes | yes, yes, yes |
| 15 | 15002 | 26 | 174 | 15 | 1.4 | 1.8 | 0.021 | 0.004 | 0.179 (15/15) | 0.002 | yes / yes | yes, yes, yes |
| 20 | 20000 | 34 | 282 | 20 | 1.2 | 1.5 | 0.025 | 0.004 | 0.412 (20/20) | 0.003 | yes / yes | yes, yes, yes |
| 20 | 20001 | 34 | 229 | 20 | 1.4 | 2.8 | 0.037 | 0.006 | 0.293 (20/20) | 0.007 | yes / yes | yes, yes, yes |
| 20 | 20002 | 34 | 176 | 18 | 1.2 | 1.4 | 0.021 | 0.003 | 0.141 (18/18) | 0.004 | yes / yes | yes, yes, yes |
| 25 | 25000 | 42 | 345 | 25 | 2.0 | 2.3 | 0.053 | 0.007 | 0.65 (25/25) | 0.004 | yes / yes | yes, yes, yes |
| 25 | 25001 | 42 | 420 | 25 | 2.8 | 3.3 | 0.066 | 0.007 | 0.982 (25/25) | 0.005 | yes / yes | yes, yes, yes |
| 25 | 25002 | 42 | 316 | 25 | 4.7 | 4.4 | 0.072 | 0.008 | 0.659 (25/25) | 0.009 | yes / yes | yes, yes, yes |
| 50 | 50000 | 82 | 1476 | 50 | 8.6 | 9.2 | 0.509 | 0.033 | 14.081 (50/50) | 0.026 | yes / yes | yes, yes, yes |
| 50 | 50001 | 82 | 1392 | 50 | 12.5 | 14.5 | 0.37 | 0.027 | 9.446 (50/50) | 0.023 | yes / yes | yes, yes, yes |
| 50 | 50002 | 82 | 1395 | 50 | 14.5 | 16.3 | 0.733 | 0.033 | 17.194 (50/50) | 0.026 | yes / yes | yes, yes, yes |
| 100 | 100000 | 162 | 5763 | 100 | 50.9 | 60.2 | 5.342 | 0.148 | 20.011 (9/100) **capped** | 0.141 | yes / yes | yes, yes, yes |
| 100 | 100001 | 162 | 5851 | 100 | 27.8 | 65.2 | 3.032 | 0.093 | 20.008 (12/100) **capped** | 0.191 | yes / yes | yes, yes, yes |
| 100 | 100002 | 162 | 6024 | 100 | 41.3 | 111.8 | 3.938 | 0.14 | 20.01 (10/100) **capped** | 0.175 | yes / yes | yes, yes, yes |
