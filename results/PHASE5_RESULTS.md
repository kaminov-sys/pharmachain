# Phase 5 results: real data (2026-12-17)

Data: `data/real/README.md` (sources, licences). Code: `optimizer/pharmaopt/realdata.py`, `benchmark_real.py`;
`test/RealReplay.t.sol` with fixture `test/fixtures/real_replay.json` (`script/make_replay_fixture.py`).
Raw outputs: `results/phase5/` (`report.json`, CSV files, `onchain_replay_*.json`).
Tests: 76 contract tests (incl. the replay), 60 optimizer tests, all passing.

## 0. Real inputs in numbers
| Source | Figure used |
|---|---|
| USAID SCMS (10,324 shipments) | PO-to-delivery lead time: median 101 d, mean 114.6 d, p90 217 d, CV 0.665 (n = 4,235); 11.5 % delivered late; freight USD/kg median: air 10.0, air charter 4.3, truck 2.5, ocean 1.7 |
| openFDA (18,207 records) | 4,777 recall events, about 322 per year (2015–2025); Class I 13.1 %, II 62.7 %, III 24.2 %; median 1 product per event (p90 5); 70 temperature-related events |
| OSM + OSRM | 41 hospitals/health centres in Fès-Meknès (13 in Meknès), 291 pharmacies in Meknès; road / great-circle distance ratio 1.39 (city), 1.32 (region), vs. 1.3 assumed before; matrices asymmetric |
| CNOPS (5,917 medicines) | Real EAN-13 (GS1 prefix 611) and hospital/public prices for the 12 study medicines and for the 8 ATC classes |
| Kaggle (Zdravković, CC BY-NC 4.0) | 2,106 days of real sales, 8 ATC classes; 6 smooth, N05C intermittent, R03 lumpy |

## 1. On-chain replay of real activity (90 days, 2019-01-01..03-31)
6,837 serialized dispensings (76/day, peak 162), 96 weekly condition reports, 8 batch creations, and the
1,788 product recalls of the 362 FDA events of 2019. Gas from `vm.lastFrameGas()` (execution gas of the call):

| Operation | Osaka (no EIP-8037) | Amsterdam (EIP-8037) | Sepolia observed (phase 4) |
|---|---|---|---|
| Create batch (mint + serial root), per call | 250,132 | 966,194 (170,594 regular + 795,600 state) | 897,302 |
| Dispense a serialized box (real proof depth 6–12), mean | 111,203 (max 146,110) | 142,476 | 332,448 (first box of a 4-box tree) |
| Weekly condition report | 60,662 | 68,997 | 159,145 |
| Recall | 43,473 | 45,073 | 44,860 |
| Peak day (162 boxes + reports) | 18.0 M | 23.0 M | — |

- The Sepolia deployment (2026-12-08) ran after the Glamsterdam fork (activated on Sepolia 2026-10-06), whose
  EIP-8037 reprices state creation. The Amsterdam replay reproduces the Sepolia figures for batch creation
  (966k vs 897k) and recall (45.1k vs 44.9k). **The local–Sepolia gap of phase 4 is explained.**
- One pharmacy dispensing every box on-chain needs about 76 × 142k ≈ 10.8 M gas per day under Amsterdam.

## 2. Inventory policies on real demand (train 2014–2017, test 2018-01-01..2019-10-08, 646 days)
Prices: median CNOPS public price of a representative molecule; lead time 2 d with SCMS coefficient of variation.

| Policy | Total cost (MAD) | Mean fill rate | Stock-out days | Orders |
|---|---|---|---|---|
| (s,S) | **24,644** | 0.993 | 34 | 142 |
| (s,Q) | 24,862 | **0.994** | 27 | 145 |
| (R,S), R = 14 d | 90,775 | 0.922 | 261 | 367 |
| (R,S), R = 7 d | 101,258 | 0.937 | 224 | 727 |

Periodic review fails mostly on the seasonal antihistamines (R06: fill rate 0.59–0.67 vs 0.96 under continuous
review) and the intermittent hypnotics (N05C). Same conclusion as the synthetic study, with real seasonality.

## 3. Lot sizing on real weekly sales (40 series = 8 classes × 5 years)
Gap to Wagner–Whitin: Silver–Meal 2.50 % (max 11.0), part-period balancing 3.40 %, least unit cost 5.29 %,
POQ 6.29 %, lot-for-lot 224.7 %. Smooth real demand narrows the gaps compared with the synthetic series.

## 4. Safety-stock placement with real import lead times
| Import lead time (SCMS) | GSM optimum | Decoupled | Stock only at sites |
|---|---|---|---|
| median 101 d | 519.6 | 521.0 | 1,351.5 (+160 %) |
| p75 149 d | 581.3 | 582.6 | 1,631.5 (+181 %) |
| p90 217 d | 653.4 | 654.8 | 1,960.8 (+200 %) |
(MAD of safety stock per day; network and demand synthetic, lead times real.) Real lead times make central pooling
more valuable than the 7–60-day scenarios of phase 3b suggested (+43 to +133 %).

## 5. Cold-chain routing on the real network (8 instances, 7 methods × 5 seeds, 280 runs, all feasible)
Meknès city: regional store + 13 hospitals + 30 pharmacies (43 customers), 10 s; Fès-Meknès region: 41 hospitals +
20 pharmacies (61 customers), 15 s. Weekly orders from the real sales; OSRM road times; real opening hours not known
(hospitals 08:00–15:00, pharmacies 09:00–13:00 assumed).

| Method | Mean gap % | Best gap % | Avg. rank | Wins |
|---|---|---|---|---|
| SA | **2.60** | 0.01 | **2.00** | 3 |
| ALNS | 3.15 | 1.75 | 2.25 | 2 |
| VNS | 4.12 | 2.45 | 3.75 | 1 |
| ILS | 5.10 | 3.11 | 4.38 | 0 |
| Tabu | 5.12 | 3.19 | 4.25 | 0 |
| ACO | 5.26 | 4.29 | 4.88 | 2 |
| GA (memetic) | 7.73 | 6.60 | 6.50 | 0 |

Friedman p = 3.7·10⁻⁴ (Iman–Davenport p = 1.7·10⁻⁵), Nemenyi CD = 3.19 (k = 7, N = 8). Holm-corrected Wilcoxon,
ALNS as control: better than GA and ILS (8/0, p = 0.0078); not separable from SA, VNS, Tabu, ACO (N = 8 is small).
SA has the lowest mean gap on both groups (city 1.19 % vs ALNS 1.52 %; region 4.94 % vs ALNS 5.87 %, ACO 4.98 %).
**The synthetic ranking (ALNS clearly first) does not transfer: on real asymmetric road times SA and ALNS lead
together and cannot be separated with eight instances.**

## 6. Inventory routing on the real Meknès network (6 instances, 15–43 sites, 6 days)
- ALNS matheuristic: 1.09 % mean gap to the best known (max 6.5 %); all solutions valid.
- Coordinated (vendor-managed) delivery is **16.6 % cheaper** than replenish-when-needed on average (10.96–32.5 %),
  cheaper on all 6 instances (exact Wilcoxon p = 0.031, the minimum for N = 6).
- MILP (600 s, warm start): optimum proven only for 15 sites; on 25 sites ALNS found the better plan (by up to
  5.6 %); on 43 sites the MILP found no feasible plan for one instance and improved ALNS by 6.1 % on the other.
- Bug found by real data: asymmetric road distances made the IRP 2-opt cycle; fixed (true-length acceptance) and
  covered by a test.

## 7. Cold-hub location in Fès-Meknès (9 instances, 42 candidates, 61 sites, capacity ratio 2/3/5)
- MILP proved optimality (gap ≤ 0.01 %) on 5 of 9 instances; 4 stopped at 600 s with 1.0–2.5 % gaps (all for tight
  capacity, ratio 2–3).
- Gap to the best known: Lagrangian heuristic 4.42 % (max 9.3), VNS + exact assignment 7.95 % (max 19.3), greedy
  drop 15.37 %. Lagrangian bound 2.70 % and LP bound 3.43 % below the best known.
- Real geography is harder than the synthetic national instances (Lagrangian 0.84 % there).
- Hubs opened: 16–18 (ratio 2), 10–11 (ratio 3), 6–7 (ratio 5).

## Remaining limitations
- Kaggle demand is one pharmacy's sales by ATC class; network-level demand scales it with seeded site sizes.
- Opening hours, fleet, costs and hub capacities remain assumptions.
- SCMS lead times are international HIV-commodity shipments, used for import lead times only.
- The GSM network and demand are still synthetic; only the import lead times are real.
