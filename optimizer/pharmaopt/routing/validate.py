"""Independent solution validator (shares no code with the heuristics or the MILP).

Recomputes feasibility and the objective from the raw instance arrays. The latest feasible
departure is found by bisection (a different algorithm from the evaluator's backward pass), so a
match between the two is meaningful.
"""

from __future__ import annotations

import numpy as np

from .model import VRPInstance


def _schedule(inst: VRPInstance, seq: list[int], dep: float) -> tuple[list[float], float]:
    t, prev, starts = dep, 0, []
    for i in seq:
        t = max(float(inst.tw_a[i]), t + float(inst.service[prev]) + float(inst.time[prev, i]))
        starts.append(t)
        prev = i
    return starts, t + float(inst.service[prev]) + float(inst.time[prev, 0])


def _on_time(inst: VRPInstance, seq: list[int], dep: float) -> bool:
    starts, end = _schedule(inst, seq, dep)
    return all(s <= inst.tw_b[i] + 1e-6 for s, i in zip(starts, seq)) and end <= inst.tw_b[0] + 1e-6


def validate(inst: VRPInstance, routes: list[tuple[int, list[int]]]) -> tuple[bool, float, list[str]]:
    """Returns (feasible, recomputed objective, errors)."""
    errors: list[str] = []
    visited = sorted(c for _, seq in routes for c in seq)
    if visited != list(range(1, inst.n + 1)):
        errors.append("every customer must be visited exactly once")
    used = np.zeros(len(inst.vehicles), dtype=int)
    total = 0.0
    for k, (vt, seq) in enumerate(routes):
        if not seq:
            continue
        if 0 in seq:
            errors.append(f"route {k} contains the depot")
            continue
        V = inst.vehicles[vt]
        used[vt] += 1
        load = float(inst.demand[seq].sum())
        if load > V.capacity_l + 1e-6:
            errors.append(f"route {k}: load {load:.0f} L > capacity {V.capacity_l:.0f} L")
        if not V.refrigerated and any(inst.cold[i] > 0 for i in seq):
            errors.append(f"route {k}: cold-chain goods in a non-refrigerated vehicle")
        path = [0] + list(seq) + [0]
        dist = float(sum(inst.dist[i, j] for i, j in zip(path[:-1], path[1:])))
        lo = float(inst.tw_a[0])
        if not _on_time(inst, seq, lo):
            errors.append(f"route {k}: time window or depot closing time violated")
            dep = lo
        else:
            hi = float(inst.tw_b[0])
            for _ in range(80):  # bisection on the latest feasible departure (feasibility is monotone)
                mid = (lo + hi) / 2
                if _on_time(inst, seq, mid):
                    lo = mid
                else:
                    hi = mid
            dep = lo
        starts, _ = _schedule(inst, seq, dep)
        exposure = sum(float(inst.cold[i]) * (s - dep) for s, i in zip(starts, seq))
        total += V.fixed_cost + V.cost_per_km * dist + inst.exposure_cost * exposure
    for vt, V in enumerate(inst.vehicles):
        if used[vt] > V.count:
            errors.append(f"{used[vt]} routes use '{V.name}' but only {V.count} available")
    return (not errors), total, errors
