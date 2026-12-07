# Phase 3b results — network-level and strategic models (2026-12-07)

Raw data: `results/phase4/` (`report.json`, `location_runs.csv`, `set_covering.csv`, `pmedian.csv`,
`multiechelon.csv`, `irp_runs.csv`, `stochastic.csv`, `pareto.csv`, `pareto_fronts.json`, `pareto.png`,
`packing.csv`). Code: `optimizer/pharmaopt/{location,multiechelon,irp,stochastic,multiobjective,packing,benchmark4}.py`;
55 unit tests pass (16 new: brute-force checks of the location MILP, the knapsack DP and the GSM DP; the WS ≤ RP ≤ EEV and
E ≤ CVaR ≤ max identities; IRP heuristic = proven optimum on a small case; validators).
Same environment and protocol as phase 3 (Python 3.14.4, HiGHS via PuLP 3.3.2 / SciPy 1.18.1, WSL2 on an
Intel Core Ultra 5 235U, 6 parallel workers, no parameter tuning, every reported solution re-checked by an
independent validator). Study time: 51 min (IRP re-run separately after the fix noted in §3).

**Note on "optimal".** PuLP labels a HiGHS run that stops at its time limit with an incumbent as "Optimal".
Optimality is therefore claimed below only when the HiGHS dual bound equals the incumbent (relative gap ≤ 10⁻⁴)
or the run ended well before its limit.

## 1. Cold-hub location (CFLP with single sourcing)

Design: 18 instances = {64-site, 192-site} × capacity ratio Σcap/Σdemand ∈ {2, 3, 5} × 3 seeds; 33 candidate hubs
(central store, 16 regional warehouse cities, 16 large hospitals); real Moroccan city coordinates; annual cost =
fixed hub cost + route-share transport cost. Heuristic budget 20 s, 3 seeds each.

| Method | mean gap to optimum % | max gap % | optimal hits (of 18) | bound gap % | sgm time (s) |
|---|---|---|---|---|---|
| MILP (HiGHS) | 0 (all 18 proven, max 84 s) | 0 | 18 | — | 23.8 |
| Lagrangian heuristic (+ exact GAP polish) | **0.84** | 3.78 | 5 | **1.94** (Lagrangian bound) | 22.8 |
| VNS + exact GAP (matheuristic) | 1.23 | 7.85 | 2 | — | 20.8 |
| Greedy DROP | 6.29 | 15.30 | 1 | — | 0.4 |
| LP relaxation | — | — | — | 2.44 | — |

By capacity ratio (mean gap %): Lagrangian 0.39 / 1.23 / 0.89 for r = 2 / 3 / 5; VNS 2.80 / 0.71 / 0.18 — the
Lagrangian method is best when capacity is tight, VNS when it is loose. Wilcoxon on per-instance gaps:
Lagrangian vs Greedy p = 2.5·10⁻⁴ (16 W / 2 L); VNS vs Greedy p = 2.1·10⁻⁴ (17 / 0 / 1 tie);
Lagrangian vs VNS p = 0.52 (11 / 7) — not distinguishable. The Lagrangian bound (valid because knapsack weights
are rounded down) is tighter than the LP bound on average (1.94 % vs 2.44 %).
At this size the MILP itself is the method of choice (seconds to ~1.5 min); the heuristics matter for larger
candidate sets and as the engine of the Pareto study.

**Cold-transit coverage (set covering, national instance, 96 sites):** hubs needed so that every site is within
T minutes of a hub: 13 (T = 90), 12 (120), 9 (180), 7 (240). Chvátal's greedy is 0–9.7 % above the optimum.
**p-median curve:** average distance per litre falls from 363 km (p = 1) to 73 km (p = 8); Teitz-Bart matches the
MILP for 7 of 8 values of p (1.9 % gap at p = 5).

## 2. Multi-echelon safety stock (guaranteed-service model)

Tree central store → 4 regional warehouses → 40 hospitals/pharmacies, 12 products, VEN service levels
(V 0.99 / E 0.975 / N 0.95), σ estimated on the first half-year, simulation on the second half-year.
Totals over the 12 products (MAD of safety stock per day):

| Import lead time to central | GSM optimum | Decoupled (every stage S = 0) | Stock only at sites |
|---|---|---|---|
| 7 days | 306.5 | 309.4 | 437.5 (+43 %) |
| 30 days | 388.9 | 390.3 | 769.1 (+98 %) |
| 60 days | 453.8 | 455.1 | 1,055.2 (+133 %) |

- Holding safety stock upstream is what matters: putting it only at hospitals and pharmacies costs 1.4–2.3×
  more, and the penalty grows with the import lead time (risk pooling at the central store).
- The exact DP (milliseconds per product) moves away from "every stage decoupled" for some
  stages: 8 upstream service-time choices across the 36 product × lead-time cases. That saves only 0.3–0.9 %
  because sqrt(τ) is concave and pooling is strong.
- **Simulation caveat (to report):** simulated fill rates average 0.95 (minimum 0.87–0.92) against targets of
  0.95–0.99, with 2–3 % of upstream shipments late. The GSM assumes bounded demand; lumpy and seasonal medicine
  demand violates it. Leaves-only has no late shipments and the highest fill rate (0.96) at twice the cost.
  A practical recommendation is GSM placement with safety factors calibrated by simulation.

## 3. Inventory routing (vendor-managed replenishment)

18 instances: n ∈ {5, 8, 10} sites × T ∈ {3, 5} days × 2 seeds, and n ∈ {15, 25, 40} × T = 6 × 2 seeds; storage
room for 3–7 days of consumption, 1,500 L vans. ALNS: 3 seeds, 10 s (small) / 30 s (large); MILP: 600 s, warm
started from the best ALNS run.

| Group | Method | mean gap to best % | max % | gap to MILP bound % |
|---|---|---|---|---|
| 11 instances with proven optimum | **ALNS matheuristic** | **0.85** (optimal on 9/11) | 4.78 | 0.82 |
| | RWN (replenish when needed, retailer-managed) | 58.6 | 81.5 | 36.3 |
| 7 open instances (n ≥ 10, T ≥ 5) | **ALNS matheuristic** | **1.37** | 2.86 | 14.5 |
| | MILP incumbent after 600 s | — (no feasible solution for n = 40) | — | 16.0 |
| | RWN | 67.0 | 74.5 | 48.1 |

- Coordinating *when* and *how much* with routing (vendor-managed) is 37.1 % cheaper than each site ordering
  up to its maximum when it is about to run out. The saving ranges from 24.9 to 44.9 %, and the Wilcoxon test
  over 18 instances gives p = 7.6·10⁻⁶.
- On the Casablanca regional network instance (14 sites, 6 days) the saving is 32.4 %, with one route instead
  of two.
- ALNS beats the 10-minute MILP solution by 12–13 % on 25 sites. On 40 sites the MILP finds no feasible
  solution at all, while ALNS needs 30 s.
- **Bug found and fixed during the study:** the MILP required at least 1 L per stop while the heuristic allowed
  0.3 L stops. ALNS then "beat" a proven optimum by 1.3 MAD. The rule `MIN_DROP = 1 L` is now enforced in every
  method and in the validator, and the IRP study was re-run. No heuristic now beats a proven optimum.

## 4. Two-stage stochastic prepositioning (measles-rubella vaccine, 4 warehouses, 40 sites)

Scenarios: lognormal demand noise (σ = 0.3); a 15 % chance of an outbreak multiplying one region's demand by
2–4; a 10 % chance of a cold-chain failure destroying 30–70 % of one warehouse's stock. In-sample N = 300,
out-of-sample 5,000 scenarios.

| Quantity | Value (MAD) |
|---|---|
| RP (stochastic solution, in-sample) | 135,366 |
| EEV (mean-value solution evaluated on the scenarios) | 195,004 → **VSS = 59,638 (44 % of RP)** |
| WS (perfect information) | 31,196 → EVPI = 104,170 (77 % of RP) |
| SAA bounds (Mak-Morton-Wood, 10 × 100 scenarios, evaluated on 4,000) | LB 118,335 ± 10,355; UB 124,000 ± 4,164; gap 4.6 % |

Out-of-sample comparison of decision rules:

| Policy | units | E[cost] | CVaR95 | worst | fill rate |
|---|---|---|---|---|---|
| EV (plan for the average) | 6,625 | 166,625 | 1,541,211 | 3,563,181 | 0.961 |
| **Risk-neutral SAA** | 9,103 | **121,014** | 462,322 | 2,401,762 | 0.994 |
| mean-CVaR λ = 0.25 | 11,074 | 158,871 | 221,781 | 1,488,754 | 0.9992 |
| mean-CVaR λ = 0.75 | 11,728 | 172,776 | **215,951** | 1,177,719 | 0.9997 |
| min-max (robust) | 12,628 | 195,820 | 229,186 | 751,109 | 0.9999 |

Planning for average demand (the deterministic mean-value plan) is the worst option on every measure. The risk-neutral plan minimises expected cost. Moderate risk aversion (λ = 0.25) cuts the 5 % tail
cost by 52 % for 31 % more expected cost and raises the fill rate to 99.9 %. Full robustness halves the worst
case again, at +62 % expected cost. This gives decision makers an explicit price of protection against
outbreaks.

## 5. Cost vs CO₂ cold-hub design (bi-objective)

Two 64-site instances; CO₂ = refrigerated truck-km (0.9 kg/km) + cold-room electricity (0.7 kg/kWh).
Exact front by the augmented ε-constraint (10 MILPs, 60 s each; 320–460 s in total) vs NSGA-II (60 s, 5 seeds,
population 60). Indicators are normalised to the exact front:

| Method | points | hypervolume | IGD | additive ε | time (s) |
|---|---|---|---|---|---|
| ε-constraint (MILP) | 8 | 0.839 | 0 | 0 | 390 |
| NSGA-II | 8 | 0.642 | 0.201 | 0.276 | 60 |

Along the exact front, cutting CO₂ by 11–12 % (≈ 50 t/year) costs 9–10 % more (≈ 0.23–0.25 M MAD/year). The
first steps are cheap: on instance s4, −7 t/year for +0.4 % cost and −32 t/year (−7 %) for +2.2 % (`pareto.png`). NSGA-II reaches the front
in places (instance s4) but not consistently in 60 s. At this size the exact method is preferable; NSGA-II
remains the option for larger candidate sets or more objectives. The ε-constraint MILPs were not all checked
for time-limit stops, so the front is "best found with a 60 s limit per point".

## 6. Cold-box packing (validated insulated shippers)

400 random cold orders (2–14 order lines, 2–43 cartons) × transit times {6, 20, 40, 80 h}. Shipper types:
EPS 8 L / 24 h, EPS 20 L / 36 h, VIP 16 L / 96 h, VIP 32 L / 120 h. A type is eligible only if its hold time is at
least 1.25 × the transit time.

| Method | mean gap to MILP % | max % | optimal share |
|---|---|---|---|
| FFD (cheapest per litre) | 5.35 | 71.4 | 76 % |
| **FFD + downsizing** | **0.19** | 25.5 | **99 %** |
| MILP | — | — | proven on 399/400 (one 43-carton order hit 30 s; MILP = FFD + downsize) |

Mean shipper cost per order rises from 204 MAD (6 h transit) to 398 MAD (80 h transit). Longer routes force
vacuum-insulated shippers, which links routing decisions (cold exposure) to packaging cost.

## Limitations (for the paper)
- Synthetic, seeded instances on real city coordinates. Cost parameters (hub fixed costs, emission factors,
  penalties) are order-of-magnitude assumptions, documented in the code.
- GSM: normal approximation, independent site demands, deterministic lead times; the simulated fill rates fall
  short of targets (see §2).
- IRP: single aggregated commodity (litres), no terminal-inventory condition, homogeneous fleet. Holding cost
  is small relative to routing, so the model is routing-dominated.
- Stochastic: one product and one period; scenario parameters are assumed, not estimated from outbreak data.
- No method was tuned; Python implementations; 6 parallel runs on a hybrid-core laptop CPU.
