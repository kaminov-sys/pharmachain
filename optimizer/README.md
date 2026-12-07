# PharmaChain optimizer (phase 3)

Off-chain decision models for the pharmaceutical supply chain. Results feed the contracts
(`PharmaLogistics.setPolicy`, `commitPlan`) and the paper. Design: `../../docs/ARCHITECTURE.md` §6.

| Module | Content |
|---|---|
| `pharmaopt/network.py` | Seeded Moroccan network: DA central store, regional warehouses, hospitals, community pharmacies; real city coordinates, road distances; 12 essential medicines (cold-chain, narcotic, cytotoxic, VEN classes); one year of daily demand with smooth / erratic / intermittent / lumpy patterns and seasonality. |
| `pharmaopt/demand.py` | Syntetos-Boylan classification (ADI, CV²); SES, Holt, Croston, SBA, TSB; holdout MASE selection; ABC / XYZ / VEN → target service levels. |
| `pharmaopt/inventory.py` | EOQ (Wilson), EOQ with backorders, all-units quantity discounts, perishable cap; safety stock with demand and lead-time variability; (s,Q), (s,S), (R,S), newsvendor; FEFO simulator with expiry and lost sales; mapping to the on-chain `InventoryPolicy`. |
| `pharmaopt/lotsizing.py` | Wagner-Whitin (exact DP), Silver-Meal, Least Unit Cost, Part-Period Balancing, POQ, Lot-for-Lot. |
| `pharmaopt/routing/` | Heterogeneous-fleet VRP with time windows and cold-chain constraints (refrigerated vs ambient vehicles, cold-exposure cost). Evaluator with latest-feasible-departure scheduling; independent validator; constructors (Solomon insertion, Clarke-Wright, nearest neighbour); granular local search (relocate, swap, Or-opt, 2-opt, 2-opt*, fleet-mix, route split); metaheuristics **SA, Tabu, VNS, ILS, ALNS, memetic GA, MAX-MIN ACO** (SA and Tabu with adaptive penalties); exact 3-index MILP (HiGHS). |
| `pharmaopt/transshipment.py` | MILP for lateral transshipment of near-expiry stock (waste vs transport, fixed cost, minimum lot, storage-class restrictions). |
| `pharmaopt/chain.py` | Canonical JSON + keccak256 plan hashes, model hashes, `cast` commands for `commitPlan` / `setPolicy`. |
| `pharmaopt/benchmark.py` | Computational study for the paper, phase 3 (see below). |
| `pharmaopt/location.py` | Cold-hub network design: CFLP with single sourcing (MILP; Lagrangian relaxation with exact knapsack DP on rounded-down weights, so the bound stays valid; Lagrangian heuristic; VNS over hub sets with an exact GAP step; greedy DROP), UFLP, p-median (MILP + Teitz-Bart), set covering on cold-transit time (MILP + Chvátal greedy). |
| `pharmaopt/multiechelon.py` | Guaranteed-service safety-stock placement on the tree central → regional → sites: exact DP over service times, decoupled and leaves-only baselines, daily simulation of the GSM operating rule. |
| `pharmaopt/irp.py` | Inventory routing (maximum-level policy, multi-vehicle): single-commodity-flow MILP, ALNS matheuristic over visit days (just-in-time quantities, cached savings + 2-opt routing, LP polish of quantities), replenish-when-needed baseline, independent validator. |
| `pharmaopt/stochastic.py` | Two-stage prepositioning of a vital cold-chain product under outbreak and cold-chain-failure scenarios: SAA extensive form (HiGHS), EV/WS → VSS/EVPI, mean-CVaR and min-max variants, out-of-sample evaluation, Mak-Morton-Wood bounds. |
| `pharmaopt/multiobjective.py` | Cost vs CO₂ cold-hub design: augmented ε-constraint (exact front) vs NSGA-II; hypervolume, IGD, additive ε. |
| `pharmaopt/packing.py` | Validated insulated shippers (hold time ≥ transit × 1.25): variable-sized bin packing by FFD, FFD + downsizing, exact MILP; continuous and L2 bounds. |
| `pharmaopt/benchmark4.py` | Computational study, phase 3b (network models) → `results/phase4/`. |

## Run (inside WSL Ubuntu; Windows Smart App Control blocks unsigned native wheels)

```bash
python3 -m venv ~/pharmaopt-venv && ~/pharmaopt-venv/bin/pip install -r requirements.txt
cd "/mnt/c/Pharma Dapp/pharmachain/optimizer"
~/pharmaopt-venv/bin/python -m pytest -q                       # 55 tests
~/pharmaopt-venv/bin/python -m pharmaopt.benchmark --quick       # smoke run
~/pharmaopt-venv/bin/python -m pharmaopt.benchmark --seeds 5 --workers 6 --out ../results/phase3
~/pharmaopt-venv/bin/python -m pharmaopt.benchmark4 --workers 6 --out ../results/phase4   # ~50 min
```

## Validation built into the code
- Every routing solution in the study is re-checked by `routing/validate.py`, which shares no code
  with the heuristics and finds the latest departure by bisection instead of the backward pass;
  tests assert both give the same cost.
- The MILP and the heuristic evaluator use the same objective; tests assert the validator cost of
  the MILP routes equals the MILP objective and that no heuristic beats a proven optimum.
- Wagner-Whitin is checked against brute force; no lot-sizing heuristic may beat it.
- `keccak256` is checked against Ethereum's value for the empty string, so plan hashes match
  `cast keccak` / Solidity.

## Study protocol (from the algorithm-benchmarking-statistics skill)
Instance = experimental unit; seeds collapsed to per-instance means before testing; equal
wall-clock budget per run (5 / 10 / 15 s for 25 / 50 / 80 customers); no algorithm tuned (all
defaults); infeasible runs counted as 100 % gap, never dropped; Friedman + Iman-Davenport,
Nemenyi CD, Holm-corrected Wilcoxon vs ALNS, Vargha-Delaney A12; shifted geometric mean of
time-to-best. Limitations: runs execute 6 in parallel on a hybrid-core laptop CPU (P/E cores), so
wall-clock budgets carry some noise; Python implementations, so absolute iteration counts are low.
