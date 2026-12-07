"""Exact three-index MILP for the HF-VRPTW-CC (small instances), solved with HiGHS via PuLP.

Vehicles of each type are expanded into individual vehicles k. Variables:
    x[i,j,k]  vehicle k travels i -> j          y[i,k]  customer i served by k
    t[i,k]    service start at i by k           dep[k]  departure time of k
    e[i,k]    exposure clock (t - dep) of cold customer i if served by k (linearised)
Objective: sum_k fixed_k * used_k + sum cost_km_k * d_ij x_ijk + w * sum cold_i * e_ik
Time propagation with per-arc big-M eliminates subtours; identical vehicles are ordered
(symmetry breaking). This matches the heuristic evaluator's objective exactly (latest feasible
departure, earliest service), so optimal values are directly comparable.
"""

from __future__ import annotations

import time

import pulp

from .model import VRPInstance


def solve_milp(inst: VRPInstance, time_limit: float = 60.0, msg: bool = False):
    """Returns (routes [(vehicle type, [customers])], objective, status string, MIP gap, runtime)."""
    n = inst.n
    N = range(1, n + 1)
    V = range(0, n + 1)
    veh = [(k, vt) for vt, VT in enumerate(inst.vehicles) for k in range(VT.count)]
    K = range(len(veh))
    vt_of = [vt for _, vt in veh]
    d, tt, a, b, s, q, cold = inst.dist, inst.time, inst.tw_a, inst.tw_b, inst.service, inst.demand, inst.cold
    horizon = float(b[0])

    m = pulp.LpProblem("hf_vrptw_cc", pulp.LpMinimize)
    x = {(i, j, k): pulp.LpVariable(f"x_{i}_{j}_{k}", cat="Binary") for i in V for j in V if i != j for k in K}
    y = {(i, k): pulp.LpVariable(f"y_{i}_{k}", cat="Binary") for i in N for k in K}
    t = {(i, k): pulp.LpVariable(f"t_{i}_{k}", lowBound=float(a[i]), upBound=float(b[i])) for i in N for k in K}
    dep = {k: pulp.LpVariable(f"dep_{k}", lowBound=float(a[0]), upBound=horizon) for k in K}
    e = {(i, k): pulp.LpVariable(f"e_{i}_{k}", lowBound=0) for i in N for k in K if cold[i] > 0}
    used = {k: pulp.lpSum(x[0, j, k] for j in N) for k in K}

    m += (
        pulp.lpSum(inst.vehicles[vt_of[k]].fixed_cost * used[k] for k in K)
        + pulp.lpSum(inst.vehicles[vt_of[k]].cost_per_km * float(d[i, j]) * x[i, j, k] for (i, j, k) in x)
        + pulp.lpSum(inst.exposure_cost * float(cold[i]) * e[i, k] for (i, k) in e)
    )
    for i in N:
        m += pulp.lpSum(y[i, k] for k in K) == 1
        for k in K:
            m += pulp.lpSum(x[i, j, k] for j in V if j != i) == y[i, k]
            m += pulp.lpSum(x[j, i, k] for j in V if j != i) == y[i, k]
            if cold[i] > 0 and not inst.vehicles[vt_of[k]].refrigerated:
                m += y[i, k] == 0
    for k in K:
        VT = inst.vehicles[vt_of[k]]
        m += used[k] <= 1
        m += pulp.lpSum(x[j, 0, k] for j in N) == used[k]
        m += pulp.lpSum(float(q[i]) * y[i, k] for i in N) <= VT.capacity_l
        for i in N:
            for j in N:
                if i == j:
                    continue
                M = max(0.0, float(b[i] + s[i] + tt[i, j] - a[j]))
                m += t[j, k] >= t[i, k] + float(s[i] + tt[i, j]) - M * (1 - x[i, j, k])
            M0 = max(0.0, horizon + float(tt[0, i]) - float(a[i]))
            m += t[i, k] >= dep[k] + float(tt[0, i]) - M0 * (1 - x[0, i, k])
            Mr = max(0.0, float(b[i] + s[i] + tt[i, 0] - b[0]))
            m += t[i, k] + float(s[i] + tt[i, 0]) <= float(b[0]) + Mr * (1 - x[i, 0, k])
            if cold[i] > 0 and (i, k) in e:
                m += e[i, k] >= t[i, k] - dep[k] - (horizon + float(b[i])) * (1 - y[i, k])
    # symmetry breaking among identical vehicles of the same type
    for k in K[:-1]:
        if vt_of[k] == vt_of[k + 1]:
            m += used[k] >= used[k + 1]

    t0 = time.perf_counter()
    m.solve(pulp.HiGHS(msg=msg, timeLimit=time_limit))
    runtime = time.perf_counter() - t0
    status = pulp.LpStatus[m.status]
    if pulp.value(m.objective) is None:
        return [], float("inf"), status, None, runtime

    routes = []
    for k in K:
        if pulp.value(used[k]) is None or pulp.value(used[k]) < 0.5:
            continue
        seq, cur = [], 0
        while True:
            nxt = next(j for j in V if j != cur and pulp.value(x[cur, j, k]) > 0.5)
            if nxt == 0:
                break
            seq.append(nxt)
            cur = nxt
        routes.append((vt_of[k], seq))
    obj = float(pulp.value(m.objective))
    gap = None
    try:
        gap = float(m.solverModel.getInfo().mip_gap)  # available with highspy
    except Exception:
        pass
    return routes, obj, status, gap, runtime
