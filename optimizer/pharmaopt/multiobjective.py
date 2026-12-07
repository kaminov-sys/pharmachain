"""Bi-objective cold-hub network design: annual cost vs CO2 (ARCHITECTURE.md §6.3).

More hubs mean fewer refrigerated truck-km (less transport cost and CO2) but more cold rooms
(fixed cost and electricity emissions). The two objectives weigh hubs against kilometres at
different rates, so decision makers face a real trade-off.

* Exact front: epsilon-constraint on CO2 with the CFLP-SS MILP (HiGHS), each point made
  lexicographically efficient (min cost for the epsilon, then min CO2 at that cost).
* Heuristic front: NSGA-II (Deb et al. 2002) on the binary open-hub vector, decoded by the
  cost-minimising single-source assignment (transport CO2 is proportional to transport km, so the
  same assignment is efficient for both objectives), polished by shift/swap.
* Quality indicators: hypervolume (exact 2-D), IGD and additive epsilon indicator against the exact
  front, all on objectives normalised by the exact front's ideal and nadir points.
"""

from __future__ import annotations

import time

import numpy as np

from . import location as L


def _lex_point(inst: L.LocationInstance, cap: float | None, time_limit: float,
               weight: float) -> tuple[float, float, bool] | None:
    """min cost + weight * CO2 s.t. CO2 <= cap. A small weight (augmented epsilon-constraint, Mavrotas
    2009) makes the point efficient instead of weakly efficient with a single MILP."""
    s = L.solve_cflp_milp(inst, time_limit=time_limit, co2_cap=cap, co2_weight=weight)
    if not np.isfinite(s.cost):
        return None
    return s.cost, L.emissions(inst, s.open, s.assign), s.status == "Optimal"


def epsilon_constraint(inst: L.LocationInstance, points: int = 10, time_limit: float = 60.0) -> tuple[list, int]:
    """Pareto points (cost, kg CO2) from an evenly spaced epsilon grid on CO2.
    Returns (front, number of MILPs not proven optimal within the time limit)."""
    # weight: one kg of CO2 is worth far less than the cost resolution we care about (0.01 % of cost)
    approx_cost = float(inst.fixed.mean() * 5 + inst.cost.min(axis=0).sum())
    approx_co2 = float(inst.hub_emissions().mean() * 5 + inst.co2.min(axis=0).sum())
    weight = 1e-4 * approx_cost / max(approx_co2, 1.0)
    unproven = 0
    a = _lex_point(inst, None, time_limit, weight)
    s = L.solve_cflp_milp(inst, time_limit=time_limit, objective="co2")
    co2_min = L.emissions(inst, s.open, s.assign)
    b = _lex_point(inst, co2_min * (1 + 1e-6) + 1e-6, time_limit, weight)
    pts = [p for p in (a, b) if p is not None]
    for eps in np.linspace(co2_min, a[1], points)[1:-1]:
        p = _lex_point(inst, float(eps), time_limit, weight)
        if p is not None:
            pts.append(p)
    unproven = sum(1 for p in pts if not p[2]) + (s.status != "Optimal")
    return nondominated([(c, e) for c, e, _ in pts]), unproven


def nondominated(points) -> list[tuple[float, float]]:
    pts = sorted(set((round(a, 6), round(b, 6)) for a, b in points))
    out, best2 = [], np.inf
    for a, b in pts:
        if b < best2 - 1e-9:
            out.append((a, b))
            best2 = b
    return out


# ============================================================ NSGA-II


def _decode(inst: L.LocationInstance, ev: L._OpenSetEvaluator, genome: np.ndarray) -> tuple[float, float, np.ndarray]:
    open_ = genome.astype(bool)
    if inst.capacity[open_].sum() < inst.demand.sum():
        return np.inf, np.inf, open_
    if not np.isfinite(ev(open_)):
        return np.inf, np.inf, open_
    a = ev.assignments[np.packbits(open_).tobytes()]
    a = L.improve_assignment(inst, open_, a, max_passes=3)
    o = np.zeros(inst.n, dtype=bool)
    o[np.unique(a)] = True
    cost, _ = L.evaluate(inst, o, a)
    return cost, L.emissions(inst, o, a), o


def _fronts(F: np.ndarray) -> list[list[int]]:
    n = len(F)
    dom = [[] for _ in range(n)]
    cnt = np.zeros(n, dtype=int)
    for p in range(n):
        for q in range(n):
            if p == q:
                continue
            if (F[p] <= F[q]).all() and (F[p] < F[q]).any():
                dom[p].append(q)
            elif (F[q] <= F[p]).all() and (F[q] < F[p]).any():
                cnt[p] += 1
    fronts = [[p for p in range(n) if cnt[p] == 0]]
    while fronts[-1]:
        nxt = []
        for p in fronts[-1]:
            for q in dom[p]:
                cnt[q] -= 1
                if cnt[q] == 0:
                    nxt.append(q)
        fronts.append(nxt)
    return fronts[:-1]


def _crowding(F: np.ndarray, idx: list[int]) -> dict[int, float]:
    d = {i: 0.0 for i in idx}
    if len(idx) <= 2:
        return {i: np.inf for i in idx}
    for k in range(F.shape[1]):
        srt = sorted(idx, key=lambda i: F[i, k])
        d[srt[0]] = d[srt[-1]] = np.inf
        span = F[srt[-1], k] - F[srt[0], k] or 1.0
        for a, b, c in zip(srt, srt[1:], srt[2:]):
            d[b] += (F[c, k] - F[a, k]) / span
    return d


def nsga2(inst: L.LocationInstance, seed: int = 0, time_limit: float = 30.0, pop: int = 60,
          p_mut: float | None = None) -> tuple[list[tuple[float, float]], int]:
    """Returns (non-dominated (cost, CO2) points found, generations)."""
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    n = inst.n
    p_mut = p_mut or 1.0 / n
    ev = L._OpenSetEvaluator(inst)
    # initial population: random densities so both ends of the front are represented
    P = (rng.random((pop, n)) < rng.uniform(0.15, 0.8, (pop, 1))).astype(np.int8)
    archive: list[tuple[float, float]] = []

    def evaluate_pop(G):
        out = np.zeros((len(G), 2))
        for k, g in enumerate(G):
            c, e, o = _decode(inst, ev, g)
            out[k] = (c, e) if np.isfinite(c) else (1e18, 1e18)  # infeasible genomes rank last
            if np.isfinite(c):
                archive.append((c, e))
                G[k] = o.astype(np.int8)  # Lamarckian: write back closed empty hubs
        return out

    F = evaluate_pop(P)
    gen = 0
    while time.perf_counter() - t0 < time_limit:
        gen += 1
        fr = _fronts(F)
        rank = np.empty(pop, dtype=int)
        crowd = np.empty(pop)
        for r, f in enumerate(fr):
            cd = _crowding(F, f)
            for i in f:
                rank[i], crowd[i] = r, cd[i]

        def tour():
            a, b = rng.integers(pop, size=2)
            if rank[a] != rank[b]:
                return a if rank[a] < rank[b] else b
            return a if crowd[a] > crowd[b] else b

        kids = np.empty_like(P)
        for k in range(0, pop, 2):
            p1, p2 = P[tour()], P[tour()]
            mask = rng.random(n) < 0.5
            c1, c2 = np.where(mask, p1, p2), np.where(mask, p2, p1)
            for c in (c1, c2):
                flip = rng.random(n) < p_mut
                c[flip] = 1 - c[flip]
            kids[k] = c1
            if k + 1 < pop:
                kids[k + 1] = c2
        FK = evaluate_pop(kids)
        allG = np.vstack([P, kids])
        allF = np.vstack([F, FK])
        newi: list[int] = []
        for f in _fronts(allF):
            if len(newi) + len(f) <= pop:
                newi += f
            else:
                cd = _crowding(allF, f)
                newi += sorted(f, key=lambda i: -cd[i])[:pop - len(newi)]
                break
        P, F = allG[newi], allF[newi]
    return nondominated(archive), gen


# ============================================================ indicators


def normalise(front, ideal, nadir) -> np.ndarray:
    F = np.asarray(front, dtype=float)
    span = np.maximum(np.asarray(nadir) - np.asarray(ideal), 1e-12)
    return (F - np.asarray(ideal)) / span


def hypervolume_2d(front_n: np.ndarray, ref=(1.1, 1.1)) -> float:
    """Exact 2-D hypervolume (minimisation) of a normalised front w.r.t. ref."""
    pts = sorted((a, b) for a, b in front_n if a <= ref[0] and b <= ref[1])
    hv, prev_b = 0.0, ref[1]
    for a, b in pts:
        if b < prev_b:
            hv += (ref[0] - a) * (prev_b - b)
            prev_b = b
    return hv


def igd(approx_n: np.ndarray, ref_n: np.ndarray) -> float:
    """Inverted generational distance: mean distance from each reference point to the approximation."""
    d = np.sqrt(((ref_n[:, None, :] - approx_n[None, :, :]) ** 2).sum(axis=2))
    return float(d.min(axis=1).mean())


def additive_epsilon(approx_n: np.ndarray, ref_n: np.ndarray) -> float:
    """Smallest eps such that every reference point is weakly dominated by some approx point shifted by eps."""
    return float(np.max(np.min(np.max(approx_n[None, :, :] - ref_n[:, None, :], axis=2), axis=1)))
