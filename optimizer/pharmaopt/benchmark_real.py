"""Computational study on real data (phase 5).

* Inventory policies and lot sizing on the real point-of-sale series of a pharmacy (Kaggle, 8 ATC classes),
  priced with the median Moroccan public price (CNOPS) of a representative molecule, with lead-time
  variability taken from the USAID SCMS shipment history.
* Cold-chain vehicle routing (7 metaheuristics) on the real network of Meknès / Fès-Meknès (OpenStreetMap
  sites, OSRM road distances and times), with weekly orders derived from the real demand series.
* Inventory routing and cold-hub location on the same real network.
* Multi-echelon safety stock with real import lead times (SCMS quantiles).
* Summary statistics of the real lead times and of the FDA recall history.

Run: python -m pharmaopt.benchmark_real --out ../results/phase5 [--quick] [--workers 6]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy import stats

from . import demand as dm
from . import inventory as inv
from . import irp
from . import location as L
from . import lotsizing as ls
from . import multiechelon as me
from . import realdata as R
from .benchmark import a12, environment, routing_statistics, shifted_geometric_mean
from .network import generate_network
from .routing import ALGORITHMS, Evaluator, insertion_heuristic, validate
from .routing.model import instance_from_network

# ATC class of the Kaggle data -> representative molecule in the CNOPS list, VEN class, shelf life (days)
ATC_ITEMS = {
    "M01AB": ("DICLOFENAC", "E", 1095), "M01AE": ("IBUPROFENE", "E", 1095),
    "N02BA": ("ACIDE ACETYLSALICYLIQUE", "N", 1095), "N02BE": ("PARACETAMOL", "E", 1095),
    "N05B": ("BROMAZEPAM", "E", 1095), "N05C": ("ZOLPIDEM", "N", 1095),
    "R03": ("SALBUTAMOL", "V", 730), "R06": ("CETIRIZINE", "N", 1095),
}
TRAIN_END = "2017-12-31"
PHARMACY_LT_MEAN = 2.0  # days, wholesaler to community pharmacy (assumption)
ORDER_COST = 60.0  # MAD per order line at a community pharmacy (assumption)
HOLDING_RATE = 0.20


def atc_prices() -> dict[str, float]:
    df = R.load_cnops()
    out = {}
    for atc, (dci, _, _) in ATC_ITEMS.items():
        s = df[df.DCI1.astype(str).str.upper().str.strip().eq(dci) & (df.PPV > 0)]
        out[atc] = float(s.PPV.median())
    return out


# ============================================================ 1. inventory policies on real demand

def run_real_inventory(out: str) -> dict:
    daily = R.load_kaggle_daily()
    train, test = daily.loc[:TRAIN_END], daily.loc[pd.Timestamp(TRAIN_END) + pd.Timedelta(days=1):]
    prices = atc_prices()
    lt_cv = R.scms_summary()["lead_time_cv"]
    values = {a: float(train[a].sum()) * prices[a] for a in ATC_ITEMS}
    abc = dm.abc_classes(values)
    rows, fc_rows = [], []
    for atc, (dci, ven, shelf) in ATC_ITEMS.items():
        y_tr, y_te = train[atc].to_numpy(), test[atc].to_numpy()
        fc, info = dm.select_forecast(y_tr, holdout=56)
        fc_rows.append({"atc": atc, "pattern": info["pattern"], "forecaster": fc.method, "rate": fc.rate, "sigma": fc.sigma,
                        **{f"mase_{k}": v for k, v in info.get("mase", {}).items()}})
        sl = dm.target_service_level(ven, abc[atc])
        c = inv.ItemContext(d_mean=max(fc.rate, 0.01), d_sd=max(fc.sigma, 0.1), lt_mean=PHARMACY_LT_MEAN,
                            lt_sd=PHARMACY_LT_MEAN * lt_cv, unit_cost=prices[atc], order_cost=ORDER_COST,
                            holding_rate=HOLDING_RATE, usable_days=0.8 * shelf, service_level=sl)
        policies = {"(s,Q)": inv.design_sQ(c), "(s,S)": inv.design_sS(c), "(R,S) R=7": inv.design_RS(c, 7),
                    "(R,S) R=14": inv.design_RS(c, 14)}
        shortage = prices[atc] * (3.0 if ven == "V" else 1.5 if ven == "E" else 1.0)
        for name, pol in policies.items():
            r = inv.simulate(pol, y_te, c, shortage, seed=11)
            rows.append({"atc": atc, "molecule": dci, "ven": ven, "abc": abc[atc], "pattern": info["pattern"],
                         "forecaster": fc.method, "target_sl": sl, "policy": name, "total_cost": r.total,
                         "holding": r.holding, "ordering": r.ordering, "shortage_cost": r.shortage,
                         "fill_rate": r.fill_rate, "stockout_days": r.stockout_days, "orders": r.orders})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "real_inventory_policies.csv"), index=False)
    pd.DataFrame(fc_rows).to_csv(os.path.join(out, "real_forecasting.csv"), index=False)
    summ = df.groupby("policy").agg(total_cost=("total_cost", "sum"), fill_rate=("fill_rate", "mean"),
                                    stockout_days=("stockout_days", "sum"), orders=("orders", "sum")).round(3)
    return {"items": len(ATC_ITEMS), "train_days": int(len(train)), "test_days": int(len(test)),
            "unit_prices_MAD": prices, "lead_time_cv_from_scms": lt_cv,
            "patterns": {r["atc"]: r["pattern"] for r in fc_rows}, "forecasters": {r["atc"]: r["forecaster"] for r in fc_rows},
            "by_policy": summ.reset_index().to_dict("records")}


def run_real_lotsizing(out: str) -> dict:
    weekly = R.load_kaggle_daily().resample("W").sum()
    prices = atc_prices()
    rows = []
    for year in range(2014, 2019):
        w = weekly.loc[str(year)]
        for atc in ATC_ITEMS:
            y = w[atc].to_numpy()[:52]
            if len(y) < 52 or y.sum() == 0:
                continue
            h = HOLDING_RATE * prices[atc] / 52.0
            costs = {name: fn(y.tolist(), ORDER_COST, h)[1] for name, fn in ls.ALL_METHODS.items()}
            opt = costs["Wagner-Whitin"]
            for name, cst in costs.items():
                rows.append({"year": year, "atc": atc, "method": name, "cost": cst,
                             "gap_to_WW_pct": 100.0 * (cst - opt) / opt if opt > 0 else 0.0})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "real_lotsizing.csv"), index=False)
    s = df.groupby("method").gap_to_WW_pct.agg(["mean", "median", "max"]).round(2).sort_values("mean")
    return {"series": int(df[["year", "atc"]].drop_duplicates().shape[0]), "gap_to_WW_pct": s.reset_index().to_dict("records")}


# ============================================================ 2. routing on the real network

def _real_network(kind: str, seed: int, n_pharm: int):
    net = R.meknes_network(n_pharmacies=n_pharm, seed=seed, include_region=(kind == "region"))
    return R.attach_kaggle_demand(net, days=365, seed=seed)


def _weekly_orders(net, week: int) -> dict[int, tuple[float, float]]:
    vol = {p.gtin: p.unit_volume_l for p in net.products}
    cold = {p.gtin: p.cold for p in net.products}
    orders = {}
    for s in net.sites:
        if s.kind not in ("hospital", "pharmacy"):
            continue
        tot = cl = 0.0
        for (j, g), y in net.demand.items():
            if j == s.idx:
                litres = float(y[7 * week:7 * week + 7].sum()) * vol[g]
                tot += litres
                cl += litres if cold[g] else 0.0
        if tot > 0:
            orders[s.idx] = (round(max(tot, 1.0), 1), round(cl, 1))
    return orders


def routing_instances_real(quick: bool) -> dict[str, dict]:
    specs = {}
    city_seeds = [0] if quick else [0, 1, 2, 3, 4]
    region_seeds = [] if quick else [0, 1, 2]
    for s in city_seeds:
        specs[f"meknes-city-s{s}"] = {"kind": "city", "seed": s, "n_pharm": 30, "week": 10 + 7 * s, "budget": 3.0 if quick else 10.0}
    for s in region_seeds:
        specs[f"fes-meknes-region-s{s}"] = {"kind": "region", "seed": s, "n_pharm": 20, "week": 20 + 7 * s, "budget": 15.0}
    return specs


def _build_routing_instance(spec):
    net = _real_network(spec["kind"], spec["seed"], spec["n_pharm"])
    orders = _weekly_orders(net, spec["week"])
    inst = instance_from_network(net, 0, orders)
    inst.name = f"{spec['kind']}-s{spec['seed']}"
    return inst


def _routing_job(args):
    name, spec, algo, seed = args
    inst = _build_routing_instance(spec)
    ev = Evaluator(inst)
    t0 = time.perf_counter()
    res = ALGORITHMS[algo](ev, seed=seed, time_limit=spec["budget"])
    runtime = time.perf_counter() - t0
    ok, vcost, errors = validate(inst, res.solution.as_lists())
    start = insertion_heuristic(ev).cost
    return {"instance": name, "n": inst.n, "algorithm": algo, "seed": seed, "budget_s": spec["budget"],
            "objective": vcost if ok else math.inf, "feasible": ok, "errors": "; ".join(errors), "runtime_s": runtime,
            "time_to_best_s": res.history[-1][0] if res.history else runtime, "iterations": res.iterations,
            "insertion_cost": start, "routes": len(res.solution.routes),
            "cold_vehicles": sum(1 for vt, _ in res.solution.routes if inst.vehicles[vt].refrigerated)}


def run_real_routing(out: str, quick: bool, seeds: int, workers: int) -> dict:
    specs = routing_instances_real(quick)
    for name, spec in specs.items():  # build (and cache OSRM tables) once, sequentially
        inst = _build_routing_instance(spec)
        spec["customers"] = inst.n
        spec["litres"] = float(inst.demand.sum())
        spec["cold_litres"] = float(inst.cold.sum())
    jobs = [(name, spec, algo, s) for name, spec in specs.items() for algo in ALGORITHMS for s in range(seeds)]
    with ProcessPoolExecutor(workers) as ex:
        rows = list(ex.map(_routing_job, jobs))
    df = pd.DataFrame(rows)
    best = df[df.feasible].groupby("instance")["objective"].min()
    df["gap_pct"] = 100.0 * (df["objective"] - df["instance"].map(best)) / df["instance"].map(best)
    df["best_known"] = df["instance"].map(best)
    df.loc[~df.feasible, "gap_pct"] = 100.0  # infeasible run counted as a failure, as in phase 3
    df["improvement_vs_insertion_pct"] = 100.0 * (df["insertion_cost"] - df["objective"]) / df["insertion_cost"]
    df.to_csv(os.path.join(out, "real_routing_runs.csv"), index=False)
    st = routing_statistics(df.copy()) if df.instance.nunique() >= 2 else {}
    return {"instances": {k: {kk: v[kk] for kk in ("kind", "seed", "customers", "litres", "cold_litres", "budget")} for k, v in specs.items()},
            "runs": int(len(df)), "feasible_runs": int(df.feasible.sum()), "statistics": st}


# ============================================================ 3. IRP and location on the real network

def _irp_job(args):
    n_pharm, seed, budget, milp_limit = args
    net = _real_network("city", seed, n_pharm)
    inst = irp.irp_from_network(net, 0, T=6, start_day=60 + 30 * seed)
    inst.name = f"irp-meknes-n{inst.n}-s{seed}"
    rows = []
    b = irp.replenish_when_needed(inst)
    rows.append(dict(algorithm="RWN", seed=0, cost=b.cost, runtime_s=b.runtime_s, valid=not irp.validate(inst, b) and b.status == "feasible",
                     bound=np.nan, routes=sum(len(r) for r in b.routes)))
    best = None
    for s in range(3):
        a = irp.alns(inst, seed=s, time_limit=budget)
        rows.append(dict(algorithm="ALNS matheuristic", seed=s, cost=a.cost, runtime_s=a.runtime_s, valid=not irp.validate(inst, a),
                         bound=np.nan, routes=sum(len(r) for r in a.routes)))
        if best is None or a.cost < best.cost:
            best = a
    m = irp.solve_milp(inst, time_limit=milp_limit, warm=best)
    rows.append(dict(algorithm="MILP (HiGHS)", seed=0, cost=m.cost, runtime_s=m.runtime_s,
                     valid=bool(np.isfinite(m.cost)) and not irp.validate(inst, m), bound=m.lower_bound,
                     routes=sum(len(r) for r in m.routes) if np.isfinite(m.cost) else np.nan))
    for r in rows:
        r.update(instance=inst.name, n=inst.n, T=inst.T)
    return rows


def run_real_irp(out: str, quick: bool, workers: int) -> dict:
    grid = [(2, 0, 5, 60)] if quick else [(n, s, 15 if n <= 2 else 30, 600) for n in (2, 12, 30) for s in (0, 1)]
    rows = []
    for n, s, *_ in grid:  # cache OSRM tables before parallel work
        R.meknes_network(n_pharmacies=n, seed=s)
    with ProcessPoolExecutor(workers) as ex:
        for rr in ex.map(_irp_job, grid):
            rows += rr
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "real_irp_runs.csv"), index=False)
    best = df[df.valid == True].groupby("instance").cost.min()  # noqa: E712
    milp = df[df.algorithm == "MILP (HiGHS)"].set_index("instance")
    proven = milp[np.isfinite(milp.cost) & np.isfinite(milp.bound) & ((milp.cost - milp.bound).abs() <= 1e-4 * milp.cost.clip(lower=1))].index
    df["gap_to_best_pct"] = 100 * (df.cost - df.instance.map(best)) / df.instance.map(best)
    summ = df.groupby(["algorithm"]).agg(mean_gap_pct=("gap_to_best_pct", "mean"), max_gap_pct=("gap_to_best_pct", "max"),
                                         all_valid=("valid", "all")).round(3)
    alns = df[df.algorithm == "ALNS matheuristic"].groupby("instance").cost.mean()
    rwn = df[df.algorithm == "RWN"].groupby("instance").cost.mean()
    saving = 100 * (1 - alns / rwn)
    per_inst = df.groupby(["instance", "algorithm"]).cost.mean().unstack().round(1)
    return {"instances": int(df.instance.nunique()), "proven_optimal": [str(i) for i in proven],
            "summary": summ.reset_index().to_dict("records"),
            "alns_saving_vs_rwn_pct": {"mean": float(saving.mean()), "min": float(saving.min()), "max": float(saving.max())},
            "per_instance_cost": per_inst.reset_index().to_dict("records"),
            "milp_status": {k: {"cost": float(v.cost), "bound": float(v.bound)} for k, v in milp.iterrows()}}


def real_location_instance(capacity_ratio: float, seed: int, n_pharm: int = 20, fixed_base: float = 250_000.0) -> L.LocationInstance:
    """Fès-Meknès: candidate hubs = the regional store and every hospital; customers = hospitals and pharmacies."""
    net = _real_network("region", seed, n_pharm)
    rng = np.random.default_rng(20_000 + seed)
    customers = [s.idx for s in net.sites if s.kind in ("hospital", "pharmacy")]
    vol = {p.gtin: p.unit_volume_l for p in net.products}
    demand = np.array([sum(y.sum() * vol[g] for (j, g), y in net.demand.items() if j == c) for c in customers])
    facilities = [s.idx for s in net.sites if s.kind in ("regional", "hospital")]
    freq = np.array([52.0 if net.sites[j].kind == "hospital" else 26.0 for j in customers])
    d = net.dist_km[np.ix_(facilities, customers)]
    t = net.time_min[np.ix_(facilities, customers)]
    trip_km = freq[None, :] * 2.0 * d / L.STOPS_PER_ROUTE
    kinds = [net.sites[i].kind for i in facilities]
    n = len(facilities)
    fixed = np.array([fixed_base * (1.0 if k == "regional" else 0.7) for k in kinds]) * rng.uniform(0.8, 1.2, n)
    w = rng.uniform(0.5, 1.5, n)
    w = np.where(np.array(kinds) == "hospital", 0.5 * w, w)
    capacity = np.maximum(w / w.sum() * capacity_ratio * demand.sum(), demand.max() * 1.01)
    hub_co2 = np.array([L.HUB_KWH_YEAR.get(k, L.HUB_KWH_YEAR["hospital"]) * L.GRID_KG_CO2_PER_KWH for k in kinds])
    return L.LocationInstance(name=f"real-cflp-n{n}-m{len(customers)}-r{capacity_ratio:g}-s{seed}", facilities=facilities,
                              customers=customers, fixed=fixed, capacity=capacity, demand=demand,
                              cost=trip_km * L.COST_PER_KM, dist_km=d, time_min=t, co2=trip_km * L.REEFER_KG_CO2_PER_KM,
                              labels=[net.sites[i].name for i in facilities], hub_co2=hub_co2)


def _loc_job(args):
    r, s, budget, milp_limit = args
    inst = real_location_instance(r, s)
    rows = []
    m = L.solve_cflp_milp(inst, time_limit=milp_limit)
    rows.append(dict(algorithm="MILP (HiGHS)", seed=0, cost=m.cost, bound=m.lower_bound, runtime_s=m.runtime_s,
                     status=m.status, hubs=int(m.open.sum()), valid=not L.validate(inst, m)))
    rows.append(dict(algorithm="LP relaxation", seed=0, cost=np.nan, bound=L.solve_cflp_lp(inst), runtime_s=np.nan, status="",
                     hubs=np.nan, valid=True))
    g = L.greedy_drop(inst)
    rows.append(dict(algorithm="Greedy-DROP", seed=0, cost=g.cost, bound=np.nan, runtime_s=g.runtime_s, status="",
                     hubs=int(g.open.sum()), valid=not L.validate(inst, g)))
    for k in range(3):
        lg, v = L.lagrangian(inst, time_limit=budget, seed=k), L.vns(inst, seed=k, time_limit=budget)
        rows.append(dict(algorithm="Lagrangian heuristic", seed=k, cost=lg.cost, bound=lg.lower_bound, runtime_s=lg.runtime_s,
                         status=lg.status, hubs=int(lg.open.sum()), valid=not L.validate(inst, lg)))
        rows.append(dict(algorithm="VNS + GAP", seed=k, cost=v.cost, bound=np.nan, runtime_s=v.runtime_s, status=v.status,
                         hubs=int(v.open.sum()), valid=not L.validate(inst, v)))
    for row in rows:
        row.update(instance=inst.name, n=inst.n, m=inst.m, ratio=r)
    return rows


def run_real_location(out: str, quick: bool, workers: int) -> dict:
    grid = [(3.0, 0, 3, 60)] if quick else [(r, s, 20, 600) for r in (2.0, 3.0, 5.0) for s in (0, 1, 2)]
    for _, s, *_ in grid:
        R.meknes_network(n_pharmacies=20, seed=s, include_region=True)
    rows = []
    with ProcessPoolExecutor(workers) as ex:
        for rr in ex.map(_loc_job, grid):
            rows += rr
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "real_location_runs.csv"), index=False)
    opt = df[df.algorithm == "MILP (HiGHS)"].set_index("instance")
    proven = ((opt.cost - opt.bound).abs() <= 1e-4 * opt.cost).all()
    df["gap_pct"] = 100 * (df.cost - df.instance.map(opt.cost)) / df.instance.map(opt.cost)
    df["bound_gap_pct"] = 100 * (df.instance.map(opt.cost) - df.bound) / df.instance.map(opt.cost)
    per = df.groupby(["algorithm", "instance"]).agg(gap=("gap_pct", "mean"), bgap=("bound_gap_pct", "mean"), t=("runtime_s", "mean")).reset_index()
    summ = per.groupby("algorithm").agg(mean_gap_pct=("gap", "mean"), max_gap_pct=("gap", "max"), mean_bound_gap_pct=("bgap", "mean"),
                                        mean_runtime_s=("t", "mean")).round(3)
    return {"instances": int(len(opt)), "all_milp_proven_optimal": bool(proven), "milp_runtime_max_s": float(opt.runtime_s.max()),
            "hubs_opened_by_milp": opt.hubs.astype(int).to_dict(), "summary": summ.reset_index().to_dict("records"),
            "invalid_solutions": int((~df.valid.astype(bool)).sum())}


# ============================================================ 4. multi-echelon with real import lead times

def run_real_echelon(out: str) -> dict:
    lt = R.scms_lead_time_samples()
    q = {"median": float(np.median(lt)), "p75": float(np.quantile(lt, 0.75)), "p90": float(np.quantile(lt, 0.90))}
    net = generate_network(seed=7, n_regions=4)
    sl = {"V": 0.99, "E": 0.975, "N": 0.95}
    rows = []
    for label, L_imp in q.items():
        tot = {"GSM": 0.0, "decoupled": 0.0, "leaves_only": 0.0}
        lead = dict(me.DEFAULT_LEAD, central=int(round(L_imp)))
        for p in net.products:
            stages, _, _ = me.stages_from_network(net, p.gtin, service_level=sl, lead=lead)
            tot["GSM"] += me.optimize_gsm(stages).cost_per_day
            tot["decoupled"] += me.decoupled(stages).cost_per_day
            tot["leaves_only"] += me.leaves_only(stages).cost_per_day
        rows.append({"import_lead_time": label, "days": L_imp, **{k: round(v, 1) for k, v in tot.items()},
                     "leaves_only_penalty_pct": round(100 * (tot["leaves_only"] / tot["GSM"] - 1), 1)})
    pd.DataFrame(rows).to_csv(os.path.join(out, "real_multiechelon.csv"), index=False)
    return {"import_lead_time_days": q, "results": rows,
            "note": "network and demand synthetic; only the import lead times are real (SCMS)"}


# ============================================================ main

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "..", "results", "phase5"))
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--only", default="")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    if not R.kaggle_available():
        raise SystemExit("Kaggle sales data missing: see data/real/README.md")
    report = {"environment": environment(), "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    steps = {
        "data": lambda: {"scms": R.scms_summary(), "recalls": R.recall_summary()},
        "inventory": lambda: run_real_inventory(a.out),
        "lotsizing": lambda: run_real_lotsizing(a.out),
        "echelon": lambda: run_real_echelon(a.out),
        "routing": lambda: run_real_routing(a.out, a.quick, 2 if a.quick else a.seeds, a.workers),
        "irp": lambda: run_real_irp(a.out, a.quick, a.workers),
        "location": lambda: run_real_location(a.out, a.quick, a.workers),
    }
    for name, fn in steps.items():
        if a.only and name not in a.only.split(","):
            continue
        t0 = time.perf_counter()
        report[name] = fn()
        report[name + "_seconds"] = round(time.perf_counter() - t0, 1)
        print(f"[{name}] done in {report[name + '_seconds']} s", flush=True)
        json.dump(report, open(os.path.join(a.out, "report.json"), "w"), indent=2, default=str)
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    json.dump(report, open(os.path.join(a.out, "report.json"), "w"), indent=2, default=str)


if __name__ == "__main__":
    main()
