"""Computational study for the paper, phase 4: network-level and strategic models.

Studies
-------
1. location   : CFLP-SS on 18 instances (2 sizes x 3 capacity ratios x 3 seeds): MILP, Lagrangian
                relaxation (+ heuristic, + exact-GAP polish), VNS matheuristic, greedy DROP; LP bound.
                Plus set covering (exact vs Chvatal greedy) for cold-transit limits, p-median curve.
2. echelon    : GSM safety-stock placement for 12 products vs decoupled / leaves-only, validated by
                simulation on the held-out half-year; sensitivity to the import lead time.
3. irp        : MILP vs ALNS matheuristic vs replenish-when-needed (RWN) on small instances (proven
                optima) and larger ones (MILP bound), plus a Moroccan network instance.
4. stochastic : two-stage prepositioning: RP / EV / WS, VSS, EVPI, SAA bounds, risk measures
                (expectation, mean-CVaR, min-max) evaluated out of sample.
5. pareto     : cost vs CO2 cold-hub design: exact augmented epsilon-constraint vs NSGA-II.
6. packing    : cold-box VSBPP: FFD, FFD+downsize vs exact MILP on random orders x transit times.

Protocol as in phase 3: instance = unit, seeds collapsed per instance, independent validators,
equal wall-clock budgets for heuristics, no tuning, failures reported (never dropped).

Usage:  python -m pharmaopt.benchmark4 --out ../results/phase4 [--quick] [--workers 6] [--only a,b]
"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy import stats

from . import irp
from . import location as L
from . import multiechelon as me
from . import multiobjective as mo
from . import packing as pk
from . import stochastic as st
from .benchmark import environment, shifted_geometric_mean
from .network import generate_network

# ============================================================ 1. facility location


def _loc_job(args):
    key, kw, budget, milp_limit, seeds = args
    inst = L.location_instance(**kw)
    rows = []
    m = L.solve_cflp_milp(inst, time_limit=milp_limit)
    assert np.isfinite(m.cost) and not L.validate(inst, m), "MILP failure"
    lp = L.solve_cflp_lp(inst)
    rows.append(dict(instance=key, algorithm="MILP (HiGHS)", seed=0, cost=m.cost, bound=m.lower_bound,
                     runtime_s=m.runtime_s, status=m.status, hubs=int(m.open.sum())))
    rows.append(dict(instance=key, algorithm="LP relaxation", seed=0, cost=np.nan, bound=lp, runtime_s=np.nan,
                     status="", hubs=np.nan))
    g = L.greedy_drop(inst)
    rows.append(dict(instance=key, algorithm="Greedy-DROP", seed=0, cost=g.cost, bound=np.nan, runtime_s=g.runtime_s,
                     status="", hubs=int(g.open.sum()), valid=not L.validate(inst, g)))
    for s in range(seeds):
        lg = L.lagrangian(inst, time_limit=budget, seed=s)
        v = L.vns(inst, seed=s, time_limit=budget)
        for name, sol in (("Lagrangian heuristic", lg), ("VNS + GAP", v)):
            rows.append(dict(instance=key, algorithm=name, seed=s, cost=sol.cost,
                             bound=sol.lower_bound if name.startswith("Lagr") else np.nan,
                             runtime_s=sol.runtime_s, status=sol.status, hubs=int(sol.open.sum()),
                             valid=not L.validate(inst, sol)))
    return rows, inst.n, inst.m


def run_location(out, quick, workers):
    grid = []
    sizes = [(3, 3)] if quick else [(3, 3), (6, 6)]
    ratios = [3.0] if quick else [2.0, 3.0, 5.0]
    seeds = [0] if quick else [0, 1, 2]
    budget, milp_limit, hseeds = (3, 60, 1) if quick else (20, 600, 3)
    for (hp, pp), r, s in ((a, b, c) for a in sizes for b in ratios for c in seeds):
        key = f"m{16 * (hp + pp)}-r{r:g}-s{s}"
        grid.append((key, dict(seed=s, hospitals_per_region=hp, pharmacies_per_region=pp, capacity_ratio=r),
                     budget, milp_limit, hseeds))
    rows = []
    with ProcessPoolExecutor(workers) as ex:
        for rr, n, m in ex.map(_loc_job, grid):
            for row in rr:
                row.update(n=n, m=m)
            rows += rr
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "location_runs.csv"), index=False)
    opt = df[df.algorithm == "MILP (HiGHS)"].set_index("instance")
    proven = (opt.status == "Optimal").all()
    ref = opt.cost
    df["gap_pct"] = 100 * (df.cost - df.instance.map(ref)) / df.instance.map(ref)
    df["bound_gap_pct"] = 100 * (df.instance.map(ref) - df.bound) / df.instance.map(ref)
    per_inst = df.groupby(["algorithm", "instance"]).agg(gap=("gap_pct", "mean"), bgap=("bound_gap_pct", "mean"),
                                                         t=("runtime_s", "mean")).reset_index()
    summ = per_inst.groupby("algorithm").agg(mean_gap_pct=("gap", "mean"), max_gap_pct=("gap", "max"),
                                             mean_bound_gap_pct=("bgap", "mean"),
                                             sgm_runtime_s=("t", lambda x: shifted_geometric_mean(x.dropna()) if x.notna().any() else np.nan))
    summ["optimal_hits"] = per_inst.assign(hit=per_inst.gap < 1e-4).groupby("algorithm").hit.sum()
    tests = {}
    piv = per_inst.pivot(index="instance", columns="algorithm", values="gap")
    for a, b in (("Lagrangian heuristic", "VNS + GAP"), ("Lagrangian heuristic", "Greedy-DROP"), ("VNS + GAP", "Greedy-DROP")):
        d = piv[a] - piv[b]
        if (d != 0).sum() >= 6:
            tests[f"{a} vs {b}"] = {"wilcoxon_p": float(stats.wilcoxon(piv[a], piv[b], zero_method="pratt").pvalue),
                                    "wins": int((d < 0).sum()), "losses": int((d > 0).sum()), "ties": int((d == 0).sum())}
        else:
            tests[f"{a} vs {b}"] = {"wins": int((d < 0).sum()), "losses": int((d > 0).sum()), "ties": int((d == 0).sum()),
                                    "note": "fewer than 6 non-zero differences"}
    by_ratio = per_inst.assign(r=per_inst.instance.str.extract(r"-r([\d.]+)-")[0]).groupby(["algorithm", "r"]).gap.mean().unstack().round(3)
    # coverage and p-median on one national instance
    inst = L.location_instance(seed=0)
    cover = []
    for T in (90, 120, 180, 240):
        o, c, status = L.solve_set_covering(inst, T)
        og, cg = L.greedy_set_covering(inst, T)
        cover.append({"max_transit_min": T, "exact_hubs": int(o.sum()), "exact_fixed_cost": c, "status": status,
                      "greedy_hubs": int(og.sum()), "greedy_fixed_cost": cg, "greedy_gap_pct": 100 * (cg - c) / c if np.isfinite(c) else np.nan})
    pmed = []
    for p in range(1, 9):
        s = L.solve_pmedian(inst, p)
        _, tb = L.teitz_bart(inst, p, seed=p)
        w = float((inst.demand * inst.dist_km[s.assign, np.arange(inst.m)]).sum())
        pmed.append({"p": p, "avg_km_per_litre": w / inst.demand.sum(), "teitz_bart_gap_pct": 100 * (tb - w) / w,
                     "max_transit_min": float(inst.time_min[s.assign, np.arange(inst.m)].max())})
    pd.DataFrame(cover).to_csv(os.path.join(out, "set_covering.csv"), index=False)
    pd.DataFrame(pmed).to_csv(os.path.join(out, "pmedian.csv"), index=False)
    return {"instances": int(len(ref)), "all_milp_optimal": bool(proven),
            "milp_runtime_sgm_s": float(shifted_geometric_mean(opt.runtime_s.values)),
            "milp_runtime_max_s": float(opt.runtime_s.max()),
            "summary": summ.round(3).reset_index().to_dict("records"), "pairwise": tests,
            "mean_gap_by_capacity_ratio": by_ratio.to_dict(), "set_covering": cover, "pmedian": pmed,
            "invalid_solutions": int((df.get("valid", pd.Series(dtype=bool)) == False).sum())}  # noqa: E712


# ============================================================ 2. multi-echelon


def run_echelon(out, quick):
    rows = []
    net = generate_network(seed=7, n_regions=2 if quick else 4)
    sl = {"V": 0.99, "E": 0.975, "N": 0.95}
    for central_lt in ([30] if quick else [7, 30, 60]):
        lead = dict(me.DEFAULT_LEAD, central=central_lt)
        for p in net.products:
            stages, _, series = me.stages_from_network(net, p.gtin, service_level=sl, lead=lead)
            for res in (me.optimize_gsm(stages), me.decoupled(stages), me.leaves_only(stages)):
                sim = me.simulate_gsm(stages, res, series, start=182, days=183)
                rows.append({"central_lead_days": central_lt, "product": p.name, "ven": p.ven, "policy": res.policy,
                             "ss_cost_per_day": res.cost_per_day, "root_S": res.service[0],
                             "regional_S_mean": float(np.mean(res.service[1:1 + len(stages[0].children)])),
                             "stages_with_stock": int(sum(1 for t in res.tau if t > 0)),
                             "sim_fill_rate": sim.fill_rate, "sim_holding_per_day": sim.avg_on_hand_cost,
                             "late_upstream_share": sim.late_shipment_share, "target": sl[p.ven]})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "multiechelon.csv"), index=False)
    agg = df.groupby(["central_lead_days", "policy"]).agg(ss_cost_per_day=("ss_cost_per_day", "sum"),
                                                          sim_holding_per_day=("sim_holding_per_day", "sum"),
                                                          mean_fill=("sim_fill_rate", "mean"),
                                                          min_fill=("sim_fill_rate", "min"),
                                                          late_upstream=("late_upstream_share", "mean")).round(4)
    opt = df[df.policy == "GSM optimal"]
    differs = int((opt.root_S > 0).sum() + (opt.regional_S_mean > 0).sum())
    return {"by_policy": {f"L0={k[0]} | {k[1]}": v for k, v in agg.to_dict("index").items()},
            "products_where_optimum_differs_from_decoupled": differs}


# ============================================================ 3. IRP


def _irp_job(args):
    n, T, seed, budget, hseeds, milp_limit = args
    inst = irp.generate_irp(n, T, seed)
    rows = []
    b = irp.replenish_when_needed(inst)
    rows.append(dict(algorithm="RWN", seed=0, cost=b.cost, routing=b.routing_cost, holding=b.holding_cost,
                     runtime_s=b.runtime_s, valid=not irp.validate(inst, b) and b.status == "feasible", bound=np.nan, status=b.status))
    best = None
    for s in range(hseeds):
        a = irp.alns(inst, seed=s, time_limit=budget)
        rows.append(dict(algorithm="ALNS matheuristic", seed=s, cost=a.cost, routing=a.routing_cost, holding=a.holding_cost,
                         runtime_s=a.runtime_s, valid=not irp.validate(inst, a), bound=np.nan, status=a.status))
        if best is None or a.cost < best.cost:
            best = a
    m = irp.solve_milp(inst, time_limit=milp_limit, warm=best)
    rows.append(dict(algorithm="MILP (HiGHS)", seed=0, cost=m.cost, routing=m.routing_cost, holding=m.holding_cost,
                     runtime_s=m.runtime_s, valid=np.isfinite(m.cost) and not irp.validate(inst, m), bound=m.lower_bound,
                     status=m.status))
    for r in rows:
        r.update(instance=inst.name, n=n, T=T, K=inst.K)
    return rows


def run_irp(out, quick, workers):
    if quick:
        grid = [(5, 3, 1, 3, 1, 60), (12, 4, 1, 3, 1, 30)]
    else:
        grid = [(n, T, s, 10, 3, 600) for n in (5, 8, 10) for T in (3, 5) for s in (1, 2)]
        grid += [(n, 6, s, 30, 3, 600) for n in (15, 25, 40) for s in (1, 2)]
    rows = []
    with ProcessPoolExecutor(workers) as ex:
        for rr in ex.map(_irp_job, grid):
            rows += rr
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "irp_runs.csv"), index=False)
    best = df[df.valid == True].groupby("instance").cost.min()  # noqa: E712
    milp = df[df.algorithm == "MILP (HiGHS)"].set_index("instance")
    fin = np.isfinite(milp.cost) & np.isfinite(milp.bound)
    proven = milp[fin & ((milp.cost - milp.bound).abs() <= 1e-4 * milp.cost.clip(lower=1))].index
    df["gap_to_best_pct"] = 100 * (df.cost - df.instance.map(best)) / df.instance.map(best)
    df["gap_to_bound_pct"] = 100 * (df.cost - df.instance.map(milp.bound)) / df.cost
    df["size"] = np.where(df.instance.isin(proven), "proven optimal", "open")
    per = df.groupby(["size", "algorithm", "instance"]).agg(gap=("gap_to_best_pct", "mean"), bgap=("gap_to_bound_pct", "mean"),
                                                           t=("runtime_s", "mean"), valid=("valid", "all")).reset_index()
    summ = per.groupby(["size", "algorithm"]).agg(instances=("instance", "nunique"), mean_gap_to_best_pct=("gap", "mean"),
                                                  max_gap_to_best_pct=("gap", "max"), mean_gap_to_milp_bound_pct=("bgap", "mean"),
                                                  all_valid=("valid", "all"), mean_runtime_s=("t", "mean")).round(3)
    piv = per.pivot(index="instance", columns="algorithm", values="gap")
    vmi_saving = 100 * (1 - df[df.algorithm == "ALNS matheuristic"].groupby("instance").cost.mean()
                        / df[df.algorithm == "RWN"].groupby("instance").cost.mean())
    test = stats.wilcoxon(piv["ALNS matheuristic"], piv["RWN"])
    # network instance (Casablanca regional warehouse)
    net = generate_network(seed=7, n_regions=4, hospitals_per_region=6, pharmacies_per_region=8)
    ninst = irp.irp_from_network(net, 1, T=6)
    nb, na = irp.replenish_when_needed(ninst), irp.alns(ninst, time_limit=10 if quick else 30)
    network = {"instance": ninst.name, "customers": ninst.n, "RWN_cost": nb.cost, "ALNS_cost": na.cost,
               "saving_pct": 100 * (1 - na.cost / nb.cost), "RWN_routes": sum(len(r) for r in nb.routes),
               "ALNS_routes": sum(len(r) for r in na.routes), "valid": not irp.validate(ninst, na)}
    return {"summary": {f"{k[0]} | {k[1]}": v for k, v in summ.to_dict("index").items()},
            "proven_optimal_instances": int(len(proven)), "instances": int(df.instance.nunique()),
            "alns_saving_vs_rwn_pct": {"mean": float(vmi_saving.mean()), "min": float(vmi_saving.min()), "max": float(vmi_saving.max())},
            "wilcoxon_alns_vs_rwn_p": float(test.pvalue), "network": network}


# ============================================================ 4. stochastic


def run_stochastic(out, quick):
    inst = st.preposition_instance(seed=0)
    N, N_test = (60, 500) if quick else (300, 5000)
    sc = st.sample(inst, N, seed=1)
    test = st.sample(inst, N_test, seed=2)
    t0 = time.perf_counter()
    x_rp, rp = st.solve(inst, sc, "expect")
    t_rp = time.perf_counter() - t0
    x_ev, _ = st.solve(inst, st.mean_scenario(inst, sc), "expect")
    eev = st.evaluate(inst, x_ev, sc).expected
    ws = st.wait_and_see(inst, sc)
    rows = []
    variants = {"EV (mean scenario)": None, "RP risk-neutral": ("expect", 0.0)}
    for lam in (0.25, 0.5, 0.75, 1.0):
        variants[f"mean-CVaR95 lambda={lam}"] = ("cvar", lam)
    variants["min-max (robust)"] = ("minmax", 0.0)
    for name, spec in variants.items():
        x = x_ev if spec is None else st.solve(inst, sc, spec[0], lam=spec[1], alpha=0.95)[0]
        e = st.evaluate(inst, x, test)
        rows.append({"policy": name, "units_prepositioned": float(x.sum()), "oos_expected": e.expected, "oos_ci95": e.ci95,
                     "oos_cvar95": e.cvar95, "oos_worst": e.worst, "fill_rate": e.fill_rate, "expected_unmet": e.expected_unmet})
    pd.DataFrame(rows).to_csv(os.path.join(out, "stochastic.csv"), index=False)
    bounds = st.saa_bounds(inst, N=50 if quick else 100, M=5 if quick else 10, N_eval=500 if quick else 4000)
    return {"instance": inst.name, "regions": inst.R, "sites": inst.H, "N": N, "N_test": N_test,
            "RP": rp, "EEV": eev, "WS": ws, "VSS": eev - rp, "VSS_pct_of_RP": 100 * (eev - rp) / rp,
            "EVPI": rp - ws, "EVPI_pct_of_RP": 100 * (rp - ws) / rp, "rp_solve_s": t_rp,
            "policies": rows, "saa_bounds": bounds}


# ============================================================ 5. Pareto


def _pareto_job(args):
    seed, budget, nseeds, pts, milp_limit = args
    inst = L.location_instance(seed=seed, hospitals_per_region=2, pharmacies_per_region=2, capacity_ratio=3.0)
    t0 = time.perf_counter()
    exact, unproven = mo.epsilon_constraint(inst, points=pts, time_limit=milp_limit)
    t_exact = time.perf_counter() - t0
    ideal, nadir = np.min(exact, axis=0), np.max(exact, axis=0)
    en = mo.normalise(exact, ideal, nadir)
    rows = [{"instance": inst.name, "method": "epsilon-constraint (MILP)", "seed": 0, "points": len(exact),
             "hv": mo.hypervolume_2d(en), "igd": 0.0, "eps": 0.0, "runtime_s": t_exact, "unproven_milps": unproven}]
    fronts = {"exact": exact}
    for s in range(nseeds):
        t1 = time.perf_counter()
        ap, gens = mo.nsga2(inst, seed=s, time_limit=budget)
        an = mo.normalise(ap, ideal, nadir)
        rows.append({"instance": inst.name, "method": "NSGA-II", "seed": s, "points": len(ap), "hv": mo.hypervolume_2d(an),
                     "igd": mo.igd(an, en), "eps": mo.additive_epsilon(an, en), "runtime_s": time.perf_counter() - t1,
                     "generations": gens})
        fronts[f"nsga2_s{s}"] = ap
    return rows, inst.name, fronts


def run_pareto(out, quick, workers):
    grid = [(s, 5 if quick else 60, 1 if quick else 5, 4 if quick else 10, 20 if quick else 60) for s in ([2] if quick else [2, 4])]
    rows, fronts = [], {}
    with ProcessPoolExecutor(min(workers, len(grid))) as ex:
        for rr, name, fr in ex.map(_pareto_job, grid):
            rows += rr
            fronts[name] = {k: [list(p) for p in v] for k, v in fr.items()}
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "pareto.csv"), index=False)
    with open(os.path.join(out, "pareto_fronts.json"), "w") as f:
        json.dump(fronts, f, indent=1)
    _pareto_figure(fronts, out)
    agg = df.groupby("method")[["points", "hv", "igd", "eps", "runtime_s"]].mean().round(4)
    return {"by_method": agg.to_dict("index"), "fronts": {k: v["exact"] for k, v in fronts.items()}}


def _pareto_figure(fronts, out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, len(fronts), figsize=(5.2 * len(fronts), 3.8), squeeze=False)
    for ax, (name, fr) in zip(axes[0], fronts.items()):
        e = np.array(fr["exact"])
        ax.plot(e[:, 0] / 1e6, e[:, 1] / 1e3, "o-", color="#1f4e79", label="exact (epsilon-constraint)")
        a = np.array(fr.get("nsga2_s0", []))
        if len(a):
            ax.plot(a[:, 0] / 1e6, a[:, 1] / 1e3, "s", mfc="none", color="#c55a11", label="NSGA-II (seed 0)")
        ax.set_xlabel("annual cost (M MAD)")
        ax.set_ylabel("t CO2 / year")
        ax.set_title(name, fontsize=9)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "pareto.png"), dpi=160)
    plt.close(fig)


# ============================================================ 6. packing


def run_packing(out, quick):
    rng = np.random.default_rng(2026)
    rows = []
    reps = 20 if quick else 100
    for transit in (6, 20, 40, 80):
        ok = pk.eligible(pk.DEFAULT_BOXES, transit)
        for r in range(reps):
            items = pk.order_cartons(rng, int(rng.integers(2, 14)))
            f0 = pk.ffd(items, pk.DEFAULT_BOXES, ok, downsize=False)
            f1 = pk.ffd(items, pk.DEFAULT_BOXES, ok)
            t0 = time.perf_counter()
            m = pk.solve_milp(items, pk.DEFAULT_BOXES, ok, ub=f1)
            for p in (f0, f1, m):
                assert not pk.validate(items, pk.DEFAULT_BOXES, ok, p)
            rows.append({"transit_h": transit, "rep": r, "cartons": len(items), "litres": float(items.sum()),
                         "eligible_types": len(ok), "FFD": f0.cost, "FFD+downsize": f1.cost, "MILP": m.cost,
                         "milp_status": m.status, "milp_s": time.perf_counter() - t0,
                         "lower_bound": pk.continuous_bound(items, pk.DEFAULT_BOXES, ok)})
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(out, "packing.csv"), index=False)
    res = {}
    for meth in ("FFD", "FFD+downsize"):
        gap = 100 * (df[meth] - df.MILP) / df.MILP
        res[meth] = {"mean_gap_pct": float(gap.mean()), "max_gap_pct": float(gap.max()), "optimal_share": float((gap < 1e-9).mean())}
    res["MILP"] = {"all_optimal": bool((df.milp_status == "Optimal").all()), "mean_s": float(df.milp_s.mean()),
                   "max_s": float(df.milp_s.max()), "mean_gap_to_continuous_bound_pct": float((100 * (df.MILP - df.lower_bound) / df.MILP).mean())}
    res["cost_by_transit"] = df.groupby("transit_h").MILP.mean().round(2).to_dict()
    res["orders"] = len(df)
    return res


# ============================================================ main


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="../results/phase4")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", default="")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    only = set(a.only.split(",")) if a.only else {"location", "echelon", "irp", "stochastic", "pareto", "packing"}
    path = os.path.join(a.out, "report.json")
    report = json.load(open(path)) if (a.only and os.path.exists(path)) else {}
    report.update({"environment": environment(), "quick": a.quick, "workers": a.workers})
    for name, fn in (("location", lambda: run_location(a.out, a.quick, a.workers)),
                     ("echelon", lambda: run_echelon(a.out, a.quick)),
                     ("irp", lambda: run_irp(a.out, a.quick, a.workers)),
                     ("stochastic", lambda: run_stochastic(a.out, a.quick)),
                     ("pareto", lambda: run_pareto(a.out, a.quick, a.workers)),
                     ("packing", lambda: run_packing(a.out, a.quick))):
        if name in only:
            t0 = time.perf_counter()
            report[name] = fn()
            report[name]["study_runtime_s"] = time.perf_counter() - t0
            print(f"[{name}] done in {report[name]['study_runtime_s']:.0f}s", flush=True)
            with open(path, "w") as f:
                json.dump(report, f, indent=2, default=float)
    print(json.dumps({k: v for k, v in report.items() if k != "environment"}, indent=1, default=float)[:8000])


if __name__ == "__main__":
    main()
