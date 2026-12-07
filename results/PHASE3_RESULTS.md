# Phase 3 results — optimizer (2026-12-07)

Raw data and figures: `results/phase3/` (`routing_runs.csv` one row per run, `report.json`,
`exact_vs_heuristics.csv`, `inventory_policies.csv`, `lotsizing.csv`, `transshipment.csv`,
`convergence.png`). Code: `optimizer/pharmaopt`, 39 unit tests passing.
Environment: Python 3.14.4, numpy 2.5.5, scipy 1.18.1, pandas 3.1.2, PuLP 3.3.2 + HiGHS, WSL2 on an
Intel Core Ultra 5 235U (14 logical CPUs), 6 runs in parallel. Total study time 15.5 min.

## 1. Routing: HF-VRPTW with cold chain — 7 metaheuristics

Design: 12 seeded instances = {25, 50, 80 customers} × {uniform, clustered} × cold-share
{0.2, 0.4, 0.7} × window width {120, 180, 240 min}; refrigerated trucks (2,000 L) and ambient vans
(1,500 L); 5 seeds per (algorithm, instance); equal wall-clock budget 5 / 10 / 15 s; default
parameters for every method (no tuning); every solution re-validated independently; gap vs the best
feasible value found by any run.

One instance (80 customers, 70 % cold, 120-min windows) had **no feasible solution from any method**
with 7 refrigerated trucks; it is excluded from the tests and reported (not proven infeasible).
Analysis on the remaining 11 instances (all 385 runs feasible):

| Algorithm | mean gap % | best gap % | avg rank | wins | improvement vs insertion % | sgm time-to-best (s) |
|---|---|---|---|---|---|---|
| **ALNS** | **1.52** | **0.00** | **1.32** | **9** | **26.1** | 3.76 |
| VNS | 4.58 | 1.60 | 2.86 | 2 | 24.1 | 4.80 |
| ILS | 4.80 | 1.78 | 4.00 | 0 | 23.8 | 5.42 |
| Tabu | 5.52 | 4.01 | 4.00 | 0 | 23.3 | 4.69 |
| SA | 4.83 | 2.40 | 4.27 | 0 | 23.8 | 5.38 |
| GA (memetic) | 9.82 | 7.40 | 5.36 | 0 | 20.5 | 8.17 |
| ACO (MMAS) | 9.23 | 5.37 | 6.18 | 0 | 20.9 | 3.58 |

Mean gap by size (25 / 50 / 80 customers): ALNS 0.68 / 1.45 / 2.74; VNS 0.65 / 6.59 / 7.13;
SA 2.34 / 6.18 / 6.36; ILS 2.28 / 6.17 / 6.33; Tabu 2.90 / 8.53 / 5.00; GA 1.94 / 9.51 / 20.73;
ACO 2.55 / 11.54 / 15.06.

**Statistics.** Friedman χ² p = 2.97·10⁻⁶; Iman-Davenport p = 9.7·10⁻⁹; Nemenyi CD = 2.72
(k = 7, N = 11). Holm-corrected Wilcoxon signed-rank tests, ALNS as control:

| ALNS vs | p (raw) | Holm threshold | significant | ALNS W / L / T | A12 (ALNS vs other) |
|---|---|---|---|---|---|
| ACO | 0.0010 | 0.0083 | yes | 11 / 0 / 0 | 0.07 |
| GA | 0.0010 | 0.0100 | yes | 11 / 0 / 0 | 0.08 |
| ILS | 0.0010 | 0.0125 | yes | 11 / 0 / 0 | 0.17 |
| SA | 0.0010 | 0.0167 | yes | 11 / 0 / 0 | 0.13 |
| Tabu | 0.0020 | 0.0250 | yes | 10 / 1 / 0 | 0.15 |
| VNS | 0.0156 | 0.0500 | yes | 8 / 2 / 1 | 0.24 |

Claim supported by the data: *under equal 5–15 s budgets, ALNS reaches lower cost than each of the
six other metaheuristics on this instance family* (large effect sizes, A12 ≤ 0.24). By the Nemenyi
CD (2.72) ALNS is not separable from VNS in the all-pairs view; the focused vs-control Holm
procedure does separate them. GA and ACO suffer from expensive Python decoding/construction
(GA ≈ 6 iterations in 10 s; see `convergence.png`) — a property of the implementations at this
budget, not of the methods in general.

## 2. Exact MILP vs heuristics (5 instances, 6–10 customers, 3 s heuristic budget)
The 3-index MILP (HiGHS) proved optimality on all 5 instances (mean 2.3 s). ALNS, VNS, GA and ACO
matched the optimum on every instance; SA and Tabu had a mean gap of 1.0 % (max 5.1 %), ILS 1.9 %
(max 5.1 %). The independent validator reproduces the MILP objective exactly, and no heuristic
ever beat a proven optimum.

## 3. Inventory policies (network: 4 regions, 40 sites, 12 medicines; 408 site-product series)
Forecaster chosen per series by holdout MASE (Croston/SBA/TSB for intermittent and lumpy demand).
Policies designed on the first 182 days with VEN/ABC service targets, simulated with FEFO, expiry,
lost sales and stochastic lead times on the remaining 183 days:

| Policy | total cost (MAD) | fill rate | stock-out days | orders |
|---|---|---|---|---|
| (s,S) | **859,290** | **0.996** | 149 | 782 |
| (s,Q) | 889,243 | 0.996 | 146 | 801 |
| (R,S), R = 14 d | 2,667,684 | 0.974 | 1,132 | 5,500 |
| (R,S), R = 7 d | 4,104,587 | 0.974 | 1,118 | 10,308 |

Fill rate by criticality under (s,S): Vital 0.995, Essential 0.997, Non-essential 0.993.
Continuous review dominates periodic review here because periodic review orders every period for
slow/intermittent items (ordering cost) and its protection interval is longer. No expiry occurred
in the simulation horizon (shelf lives of 18–36 months vs ≤ 1 year of stock cover).

## 4. Lot sizing (weekly demand, 52 periods, 408 series) — gap to Wagner-Whitin optimum
| Method | mean % | median % | max % |
|---|---|---|---|
| Part-Period Balancing | 5.59 | 3.56 | 45.4 |
| POQ | 7.37 | 4.92 | 53.5 |
| Least Unit Cost | 7.48 | 4.90 | 54.4 |
| Silver-Meal | 8.05 | 5.27 | 102.4 |
| Lot-for-Lot | 735.3 | 581.9 | 3,747.8 |

## 5. Near-expiry transshipment (12 products, 40 sites, random remaining shelf life 20–120 days)
24 transfers avoid the expiry of 816 units worth **41,526 MAD** for **3,725 MAD** of transport
(11.1 : 1), reducing expected waste from 11,119 to 10,303 units (−7.3 %). Cold-chain products may
only move within a region. Most remaining waste is structural (sites overstocked relative to network
demand), which points to better replenishment rather than redistribution.

## Limitations (to state in the paper)
- Synthetic (seeded) instances calibrated on real city coordinates, not real hospital data.
- No parameter tuning for any metaheuristic; Python implementations; parallel runs on a hybrid
  P/E-core laptop CPU add wall-clock noise.
- Inventory simulation is single-echelon per site; multi-echelon, IRP and facility-location models
  of ARCHITECTURE.md §6 are not yet implemented.
