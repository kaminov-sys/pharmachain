"""Computational study for the paper (phase 3).

Studies
-------
1. routing   : 7 metaheuristics x N synthetic HF-VRPTW-CC instances x seeds, equal wall-clock budget.
               Friedman + Iman-Davenport, Nemenyi CD, Holm-corrected Wilcoxon vs a control, A12.
2. exact     : MILP optimum (HiGHS) vs heuristics on small instances (gap to proven optimum).
3. inventory : (s,Q), (s,S), (R,S) policies designed on the first half-year of the network demand,
               evaluated by FEFO simulation on the second half (cost, fill rate, expiry).
4. lotsizing : Wagner-Whitin vs Silver-Meal / LUC / PPB / POQ / L4L on weekly demand.
5. transship : near-expiry rebalancing on the network (waste avoided vs transport cost).

Protocol (algorithm-benchmarking-statistics skill): the instance is the experimental unit, seeds
are collapsed into per-instance means before testing, every solution is re-validated by the
independent validator, gaps are measured against the best value found by any run (or the
proven optimum), runtimes are aggregated with the shifted geometric mean. No algorithm is tuned:
all run with their default parameters (equal tuning effort = none).

Usage:  python -m pharmaopt.benchmark --out ../results/phase3 [--quick] [--workers 6]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy import stats

from . import demand as dm
from . import inventory as inv
from . import lotsizing as ls
from .network import generate_network
from .routing import ALGORITHMS, Evaluator, generate_instance, insertion_heuristic, validate
from .routing.exact import solve_milp
from .transshipment import SiteStock, plan_transshipment

Q_ALPHA_05 = {2: 1.960, 3: 2.343, 4: 2.569, 5: 2.728, 6: 2.850, 7: 2.949, 8: 3.031, 9: 3.102, 10: 3.164}


# ============================================================ routing study


def routing_instances(quick: bool) -> dict[str, dict]:
    """Instance design: size x spatial layout x cold-chain share (seeded, reproducible)."""
    specs = []
    sizes = [(25, 5.0), (50, 10.0), (80, 15.0)] if not quick else [(15, 1.5), (25, 2.0)]
    variants = [(False, 0.4, 180.0), (True, 0.4, 180.0), (False, 0.7, 120.0), (True, 0.2, 240.0)]
    if quick:
        variants = variants[:2]
    seed = 100
    for n, budget in sizes:
        for clustered, cold_share, tw in variants:
            seed += 1
            specs.append({"n": n, "seed": seed, "clustered": clustered, "cold_share": cold_share,
                          "tw_width": tw, "budget": budget})
    out = {}
    for s in specs:
        inst = generate_instance(s["n"], seed=s["seed"], cold_share=s["cold_share"], tw_width=s["tw_width"],
                                 clustered=s["clustered"])
        out[inst.name + f"-cs{s['cold_share']}-tw{int(s['tw_width'])}"] = s
    return out


def _routing_job(args):
    name, spec, algo, seed = args
    inst = generate_instance(spec["n"], seed=spec["seed"], cold_share=spec["cold_share"],
                             tw_width=spec["tw_width"], clustered=spec["clustered"])
    ev = Evaluator(inst)
    t0 = time.perf_counter()
    res = ALGORITHMS[algo](ev, seed=seed, time_limit=spec["budget"])
    runtime = time.perf_counter() - t0
    ok, vcost, errors = validate(inst, res.solution.as_lists())
    ttb = res.history[-1][0] if res.history else runtime
    start = insertion_heuristic(ev).cost
    return {
        "instance": name, "n": spec["n"], "clustered": spec["clustered"], "cold_share": spec["cold_share"],
        "tw_width": spec["tw_width"], "algorithm": algo, "seed": seed, "budget_s": spec["budget"],
        "objective": vcost if ok else math.inf, "feasible": ok, "errors": "; ".join(errors),
        "runtime_s": runtime, "time_to_best_s": ttb, "iterations": res.iterations,
        "routes": len(res.solution.routes), "insertion_cost": start,
        "cold_vehicles": sum(1 for vt, _ in res.solution.routes if inst.vehicles[vt].refrigerated),
    }


def run_routing(out_dir: str, quick: bool, seeds: int, workers: int) -> pd.DataFrame:
    insts = routing_instances(quick)
    jobs = [(name, spec, algo, s) for name, spec in insts.items() for algo in ALGORITHMS for s in range(seeds)]
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for r in pool.map(_routing_job, jobs):
            rows.append(r)
    df = pd.DataFrame(rows)
    best = df[df.feasible].groupby("instance")["objective"].min()
    df["best_known"] = df["instance"].map(best)
    df["gap_pct"] = 100.0 * (df["objective"] - df["best_known"]) / df["best_known"]
    df.loc[~df["feasible"], "gap_pct"] = 100.0  # infeasible run = failure, counted (not dropped) at a 100% gap
    df["improvement_vs_insertion_pct"] = 100.0 * (df["insertion_cost"] - df["objective"]) / df["insertion_cost"]
    df.to_csv(os.path.join(out_dir, "routing_runs.csv"), index=False)
    return df


def shifted_geometric_mean(values, shift: float = 1.0) -> float:
    v = np.asarray(values, dtype=float)
    return float(np.exp(np.log(v + shift).mean()) - shift)


def a12(x, y) -> float:
    d = np.asarray(x, dtype=float)[:, None] - np.asarray(y, dtype=float)[None, :]
    return float(((d > 0).sum() + 0.5 * (d == 0).sum()) / d.size)


def routing_statistics(df: pd.DataFrame, control: str = "ALNS") -> dict:
    solved = df.groupby("instance")["feasible"].any()
    unsolved = sorted(solved[~solved].index)
    df = df[df["instance"].isin(solved[solved].index)].copy()  # no method found a feasible plan: excluded, reported
    df.loc[~df["feasible"], "improvement_vs_insertion_pct"] = np.nan
    per_inst = df.groupby(["instance", "algorithm"])["gap_pct"].mean().unstack("algorithm")
    n, k = per_inst.shape
    ranks = per_inst.rank(axis=1, method="average")
    chi2, p_chi2 = stats.friedmanchisquare(*(per_inst[c].to_numpy() for c in per_inst.columns))
    ff = (n - 1) * chi2 / (n * (k - 1) - chi2) if n * (k - 1) - chi2 != 0 else math.inf
    p_id = float(stats.f.sf(ff, k - 1, (k - 1) * (n - 1)))
    cd = Q_ALPHA_05.get(k, float("nan")) * math.sqrt(k * (k + 1) / (6.0 * n))

    holm = []
    others = [c for c in per_inst.columns if c != control]
    raw = []
    for name in others:
        d = per_inst[control] - per_inst[name]
        if np.count_nonzero(d.to_numpy()) == 0:
            raw.append((name, 1.0))
            continue
        _, p = stats.wilcoxon(per_inst[control], per_inst[name], zero_method="pratt")
        raw.append((name, float(p)))
    raw.sort(key=lambda t: t[1])
    alive = True
    for i, (name, p) in enumerate(raw):
        thr = 0.05 / (len(raw) - i)
        alive = alive and p <= thr
        wins = int((per_inst[control] < per_inst[name] - 1e-9).sum())
        losses = int((per_inst[control] > per_inst[name] + 1e-9).sum())
        a12s = [a12(g.loc[g.algorithm == control, "gap_pct"], g.loc[g.algorithm == name, "gap_pct"])
                for _, g in df.groupby("instance")]
        holm.append({"vs_control": name, "p_raw": p, "holm_threshold": thr, "significant": bool(alive),
                     "control_wins": wins, "control_losses": losses, "ties": n - wins - losses,
                     "mean_A12_control_vs_other": float(np.mean(a12s))})

    summary = []
    for algo, g in df.groupby("algorithm"):
        pi = g.groupby("instance")["gap_pct"]
        summary.append({
            "algorithm": algo,
            "mean_gap_pct": float(pi.mean().mean()),
            "best_gap_pct": float(pi.min().mean()),
            "std_over_seeds": float(pi.std().mean()),
            "wins": int((per_inst.idxmin(axis=1) == algo).sum()),
            "avg_rank": float(ranks[algo].mean()),
            "feasible_runs_pct": 100.0 * float(g.feasible.mean()),
            "improvement_vs_insertion_pct": float(g.groupby("instance")["improvement_vs_insertion_pct"].mean().mean()),
            "sgm_time_to_best_s": shifted_geometric_mean(g.time_to_best_s),
            "mean_iterations": float(g.iterations.mean()),
        })
    by_size = df.groupby(["n", "algorithm"])["gap_pct"].mean().unstack("algorithm").round(3)
    return {
        "n_instances": n, "k_algorithms": k, "unsolved_instances": unsolved,
        "friedman_chi2": float(chi2), "friedman_p": float(p_chi2),
        "iman_davenport_F": float(ff), "iman_davenport_p": p_id, "nemenyi_cd": cd,
        "summary": sorted(summary, key=lambda r: r["avg_rank"]),
        "holm_vs_control": holm, "control": control,
        "mean_gap_by_size": by_size.to_dict(),
    }


# ============================================================ exact study


def run_exact(out_dir: str, quick: bool, budget: float = 3.0, milp_limit: float = 120.0) -> pd.DataFrame:
    rows = []
    sizes = [6, 7] if quick else [6, 7, 8, 9, 10]
    for n in sizes:
        inst = generate_instance(n, seed=500 + n, tw_width=240)
        routes, obj, status, gap, t = solve_milp(inst, time_limit=milp_limit)
        ok, vcost, _ = validate(inst, routes) if routes else (False, math.inf, [])
        rows.append({"n": n, "algorithm": "MILP (HiGHS)", "objective": vcost, "status": status,
                     "runtime_s": t, "gap_to_opt_pct": 0.0 if status == "Optimal" else float("nan")})
        ev = Evaluator(inst)
        for algo in ALGORITHMS:
            res = ALGORITHMS[algo](ev, seed=0, time_limit=budget)
            okh, hc, _ = validate(inst, res.solution.as_lists())
            rows.append({"n": n, "algorithm": algo, "objective": hc if okh else math.inf, "status": "feasible" if okh else "infeasible",
                         "runtime_s": res.runtime,
                         "gap_to_opt_pct": 100 * (hc - vcost) / vcost if (okh and status == "Optimal") else float("nan")})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out_dir, "exact_vs_heuristics.csv"), index=False)
    return df


# ============================================================ inventory & lot sizing


def run_inventory(out_dir: str, quick: bool) -> pd.DataFrame:
    net = generate_network(seed=7, n_regions=2 if quick else 4)
    values = {k: float(y.sum()) * net.product(k[1]).unit_cost for k, y in net.demand.items()}
    abc = dm.abc_classes(values)
    rows = []
    for (site, gtin), y in net.demand.items():
        p = net.product(gtin)
        train, test = y[:182], y[182:]
        fc, info = dm.select_forecast(train, holdout=42)
        sl = dm.target_service_level(p.ven, abc[(site, gtin)])
        c = inv.ItemContext(d_mean=max(fc.rate, 0.01), d_sd=max(fc.sigma, 0.1), lt_mean=5.0 if net.sites[site].kind == "hospital" else 3.0,
                            lt_sd=1.5, unit_cost=p.unit_cost, order_cost=p.order_cost, holding_rate=p.holding_rate,
                            usable_days=0.8 * p.shelf_life_days, service_level=sl)
        policies = {"(s,Q)": inv.design_sQ(c), "(s,S)": inv.design_sS(c),
                    "(R,S) R=7": inv.design_RS(c, 7), "(R,S) R=14": inv.design_RS(c, 14)}
        shortage = p.unit_cost * (3.0 if p.ven == "V" else 1.5 if p.ven == "E" else 1.0)
        for name, pol in policies.items():
            r = inv.simulate(pol, test, c, shortage, seed=site * 7 + 1)
            rows.append({"site": site, "kind": net.sites[site].kind, "gtin": gtin, "product": p.name, "ven": p.ven,
                         "abc": abc[(site, gtin)], "pattern": info["pattern"], "forecaster": fc.method,
                         "target_sl": sl, "policy": name, "total_cost": r.total, "holding": r.holding,
                         "ordering": r.ordering, "shortage_cost": r.shortage, "expired_units": r.expired_units,
                         "fill_rate": r.fill_rate, "stockout_days": r.stockout_days, "orders": r.orders})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out_dir, "inventory_policies.csv"), index=False)
    return df


def run_lotsizing(out_dir: str, quick: bool) -> pd.DataFrame:
    net = generate_network(seed=7, n_regions=2 if quick else 4)
    rows = []
    for (site, gtin), y in list(net.demand.items())[: (60 if quick else None)]:
        p = net.product(gtin)
        weekly = y[: 52 * 7].reshape(52, 7).sum(axis=1)
        if weekly.sum() == 0:
            continue
        h = p.holding_rate * p.unit_cost / 52.0
        costs = {}
        for name, fn in ls.ALL_METHODS.items():
            _, cst = fn(weekly.tolist(), p.order_cost, h)
            costs[name] = cst
        opt = costs["Wagner-Whitin"]
        for name, cst in costs.items():
            rows.append({"site": site, "gtin": gtin, "method": name, "cost": cst,
                         "gap_to_WW_pct": 100.0 * (cst - opt) / opt if opt > 0 else 0.0})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out_dir, "lotsizing.csv"), index=False)
    return df


def run_transshipment(out_dir: str, quick: bool) -> pd.DataFrame:
    """Scenario: each hospital/pharmacy of a region holds one lot per product with random remaining
    shelf life (20-120 days) and 0.5-3 months of forecast consumption; rebalance near-expiry surplus."""
    net = generate_network(seed=11, n_regions=2 if quick else 4)
    rng = np.random.default_rng(11)
    rows = []
    for p in net.products:
        stocks = []
        for s in net.sites:
            y = net.demand.get((s.idx, p.gtin))
            if y is None:
                continue
            rate = float(y.mean())
            stocks.append(SiteStock(site=s.idx, on_hand=float(np.round(rate * rng.uniform(15, 90))),
                                    days_to_expiry=float(rng.uniform(20, 120)), daily_rate=rate))
        if len(stocks) < 2:
            continue
        # cold-chain products may only move between sites of the same region (short trips)
        allowed = None
        if p.cold:
            allowed = {(a.site, b.site) for a in stocks for b in stocks
                       if a.site != b.site and net.sites[a.site].region == net.sites[b.site].region}
        plan = plan_transshipment(stocks, net.dist_km, unit_value=p.unit_cost, allowed=allowed)
        rows.append({"product": p.name, "cold": p.cold, "sites": len(stocks), "moves": len(plan.moves),
                     "waste_units_before": plan.waste_before, "waste_units_after": plan.waste_after,
                     "waste_value_saved_mad": (plan.waste_before - plan.waste_after) * p.unit_cost,
                     "transport_cost_mad": plan.transport_cost, "status": plan.status})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out_dir, "transshipment.csv"), index=False)
    return df


# ============================================================ figures & report


def convergence_figure(out_dir: str, quick: bool):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n = 25 if quick else 50
    inst = generate_instance(n, seed=999, cold_share=0.4)
    ev = Evaluator(inst)
    budget = 3.0 if quick else 10.0
    fig, ax = plt.subplots(figsize=(5.5, 3.4))
    for algo in ALGORITHMS:
        res = ALGORITHMS[algo](ev, seed=0, time_limit=budget)
        pts = [(t, c) for t, c in res.history if math.isfinite(c)]
        if pts:
            ts, cs = zip(*pts)
            ax.step(list(ts) + [budget], list(cs) + [cs[-1]], where="post", label=algo)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("best cost (MAD)")
    ax.set_title(f"Convergence on {inst.name}")
    ax.legend(frameon=False, fontsize=7, ncol=2)
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "convergence.png"), dpi=200)
    plt.close(fig)


def environment() -> dict:
    import pulp
    import scipy
    return {"python": platform.python_version(), "platform": platform.platform(),
            "cpu": next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "?"),
            "logical_cpus": os.cpu_count(), "numpy": np.__version__, "scipy": scipy.__version__,
            "pandas": pd.__version__, "pulp": pulp.__version__}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="../results/phase3")
    ap.add_argument("--quick", action="store_true", help="tiny smoke run")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", default="", help="comma list: routing,exact,inventory,lotsizing,transship,figures")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    only = set(a.only.split(",")) if a.only else {"routing", "exact", "inventory", "lotsizing", "transship", "figures"}
    report = {"environment": environment(), "quick": a.quick, "seeds": a.seeds, "workers": a.workers}
    t0 = time.perf_counter()

    if "routing" in only:
        df = run_routing(a.out, a.quick, a.seeds, a.workers)
        report["routing"] = routing_statistics(df)
    if "exact" in only:
        ex = run_exact(a.out, a.quick)
        report["exact"] = ex.groupby("algorithm").agg(mean_gap_to_opt_pct=("gap_to_opt_pct", "mean"),
                                                      max_gap_to_opt_pct=("gap_to_opt_pct", "max"),
                                                      mean_runtime_s=("runtime_s", "mean")).round(3).reset_index().to_dict("records")
    if "inventory" in only:
        idf = run_inventory(a.out, a.quick)
        report["inventory"] = idf.groupby("policy").agg(total_cost=("total_cost", "sum"), fill_rate=("fill_rate", "mean"),
                                                        expired_units=("expired_units", "sum"),
                                                        stockout_days=("stockout_days", "sum"), orders=("orders", "sum")).round(3).reset_index().to_dict("records")
        report["inventory_by_ven"] = idf.groupby(["ven", "policy"])["fill_rate"].mean().round(4).unstack().to_dict()
        report["forecasters"] = idf.drop_duplicates(["site", "gtin"]).groupby(["pattern", "forecaster"]).size().to_dict()
        report["forecasters"] = {f"{k[0]}/{k[1]}": int(v) for k, v in report["forecasters"].items()}
    if "lotsizing" in only:
        lsd = run_lotsizing(a.out, a.quick)
        report["lotsizing"] = lsd.groupby("method")["gap_to_WW_pct"].agg(["mean", "median", "max"]).round(3).reset_index().to_dict("records")
    if "transship" in only:
        tr = run_transshipment(a.out, a.quick)
        report["transshipment"] = {
            "waste_units_before": float(tr.waste_units_before.sum()), "waste_units_after": float(tr.waste_units_after.sum()),
            "waste_value_saved_mad": float(tr.waste_value_saved_mad.sum()), "transport_cost_mad": float(tr.transport_cost_mad.sum()),
            "moves": int(tr.moves.sum()),
        }
    if "figures" in only:
        convergence_figure(a.out, a.quick)
    report["total_runtime_s"] = time.perf_counter() - t0
    with open(os.path.join(a.out, "report.json"), "w") as f:
        json.dump(report, f, indent=2, default=float)
    print(json.dumps({k: v for k, v in report.items() if k != "environment"}, indent=1, default=float)[:6000])


if __name__ == "__main__":
    main()
