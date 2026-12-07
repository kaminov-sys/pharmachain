"""Strategic network design: where to put cold-chain hubs (ARCHITECTURE.md §6.3).

Models
------
* CFLP-SS  capacitated facility location, single sourcing (each hospital / pharmacy is served by
           exactly one hub, because custody and cold-chain responsibility must be unambiguous).
* UFLP     uncapacitated facility location.
* p-median minimise demand-weighted distance with exactly p hubs.
* SCLP     set covering: fewest-cost hubs such that every customer is within T minutes (cold-chain
           transit budget, the strategic counterpart of the on-chain time-out-of-refrigeration rule).

Methods for CFLP-SS (compared in the study)
-------------------------------------------
* MILP (HiGHS) with the strong linking constraints x_ij <= y_i.
* Lagrangian relaxation of the assignment constraints (subgradient, Polyak step). Each facility
  subproblem is a 0-1 knapsack solved exactly by DP on *rounded-down* weights and a rounded-up
  capacity, which relaxes the subproblem further, so the bound stays valid. A Lagrangian
  heuristic (open the subproblem's facilities, regret assignment, local search) gives upper bounds.
* Greedy DROP and a VNS over the set of open facilities (regret assignment + shift/swap search).

Cost model (annual, MAD): fixed hub cost f_i (cold room, staff, qualification) plus a route-share
transport cost c_ij = freq_j * 2 * d_ij * cost_per_km / stops_per_route (continuous approximation
of the daily routes solved in routing/).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import pulp

from .network import generate_network

REEFER_KG_CO2_PER_KM = 0.9  # refrigerated light truck, diesel (incl. reefer unit)
GRID_KG_CO2_PER_KWH = 0.7  # Moroccan grid, coal-heavy mix (order of magnitude)
HUB_KWH_YEAR = {"central": 80_000.0, "regional": 60_000.0, "hospital": 30_000.0}  # cold rooms, GDP-qualified
COST_PER_KM = 6.0
STOPS_PER_ROUTE = 4.0


@dataclass
class LocationInstance:
    name: str
    facilities: list[int]  # network site indices of candidate hubs
    customers: list[int]  # network site indices of hospitals / pharmacies
    fixed: np.ndarray  # (n,) annual fixed cost
    capacity: np.ndarray  # (n,) litres / year
    demand: np.ndarray  # (m,) litres / year
    cost: np.ndarray  # (n, m) annual transport cost if j is served by i
    dist_km: np.ndarray  # (n, m)
    time_min: np.ndarray  # (n, m)
    co2: np.ndarray  # (n, m) kg CO2 / year if j is served by i
    labels: list[str] = field(default_factory=list)
    hub_co2: np.ndarray | None = None  # (n,) kg CO2 / year of operating hub i (cold-room electricity)

    def hub_emissions(self) -> np.ndarray:
        return np.zeros(self.n) if self.hub_co2 is None else self.hub_co2

    @property
    def n(self) -> int:
        return len(self.fixed)

    @property
    def m(self) -> int:
        return len(self.demand)


@dataclass
class LocationSolution:
    open: np.ndarray  # bool (n,)
    assign: np.ndarray  # int (m,) facility index of each customer, -1 if unassigned
    cost: float
    method: str = ""
    lower_bound: float = float("nan")
    runtime_s: float = 0.0
    status: str = ""
    history: list[tuple[float, float]] = field(default_factory=list)  # (time, best cost)


# ============================================================ instances


def location_instance(
    seed: int = 0,
    n_regions: int = 16,
    hospitals_per_region: int = 3,
    pharmacies_per_region: int = 3,
    hospital_candidates_per_region: int = 1,
    capacity_ratio: float = 3.0,
    fixed_base: float = 250_000.0,
) -> LocationInstance:
    """Candidate hubs = regional warehouse sites (one per city) + the largest hospitals; customers =
    all hospitals and community pharmacies of the national network. Demand = annual volume of all
    products (litres). capacity_ratio = total candidate capacity / total demand (Cornuejols et al.)."""
    rng = np.random.default_rng(10_000 + seed)
    net = generate_network(seed, n_regions=n_regions, hospitals_per_region=hospitals_per_region,
                           pharmacies_per_region=pharmacies_per_region, days=365)
    customers = [s.idx for s in net.sites if s.kind in ("hospital", "pharmacy")]
    vol = {p.gtin: p.unit_volume_l for p in net.products}
    demand = np.array([sum(net.demand[(j, g)].sum() * vol[g] for (jj, g) in net.demand if jj == j) for j in customers])
    facilities = [s.idx for s in net.sites if s.kind in ("central", "regional")]
    for r in range(n_regions):
        hosp = [s.idx for s in net.sites if s.kind == "hospital" and s.region == 1 + r]
        facilities += hosp[:hospital_candidates_per_region]
    n = len(facilities)
    freq = np.array([52.0 if net.sites[j].kind == "hospital" else 26.0 for j in customers])
    d = net.dist_km[np.ix_(facilities, customers)]
    t = net.time_min[np.ix_(facilities, customers)]
    trip_km = freq[None, :] * 2.0 * d / STOPS_PER_ROUTE
    cost = trip_km * COST_PER_KM
    co2 = trip_km * REEFER_KG_CO2_PER_KM
    kinds = [net.sites[i].kind for i in facilities]
    fixed = np.array([fixed_base * (0.4 if k == "central" else 1.0 if k == "regional" else 0.7) for k in kinds])
    fixed = fixed * rng.uniform(0.8, 1.2, n)
    w = rng.uniform(0.5, 1.5, n)
    w = np.where(np.array(kinds) == "hospital", 0.5 * w, w)
    capacity = w / w.sum() * capacity_ratio * demand.sum()
    capacity = np.maximum(capacity, demand.max() * 1.01)  # every customer fits somewhere alone
    hub_co2 = np.array([HUB_KWH_YEAR[k] * GRID_KG_CO2_PER_KWH for k in kinds]) * rng.uniform(0.8, 1.2, n)
    return LocationInstance(
        name=f"cflp-n{n}-m{len(customers)}-r{capacity_ratio:g}-s{seed}", facilities=facilities, customers=customers,
        fixed=fixed, capacity=capacity, demand=demand, cost=cost, dist_km=d, time_min=t, co2=co2,
        labels=[net.sites[i].name for i in facilities], hub_co2=hub_co2,
    )


# ============================================================ evaluation / validation


def emissions(inst: LocationInstance, open_: np.ndarray, assign: np.ndarray) -> float:
    """Annual kg CO2: transport (reefer km) + cold-room electricity of open hubs."""
    open_ = np.asarray(open_, dtype=bool)
    return float(inst.hub_emissions()[open_].sum() + inst.co2[assign, np.arange(inst.m)].sum())


def evaluate(inst: LocationInstance, open_: np.ndarray, assign: np.ndarray) -> tuple[float, bool]:
    """Total annual cost and feasibility (all assigned, to open facilities, within capacity)."""
    if (assign < 0).any():
        return float("inf"), False
    open_ = np.asarray(open_, dtype=bool)
    used = np.zeros(inst.n, dtype=bool)
    used[assign] = True
    load = np.bincount(assign, weights=inst.demand, minlength=inst.n)
    feasible = bool((~used | open_).all() and (load <= inst.capacity * (1 + 1e-9)).all())
    cost = float(inst.fixed[open_].sum() + inst.cost[assign, np.arange(inst.m)].sum())
    return cost, feasible


def validate(inst: LocationInstance, sol: LocationSolution, capacitated: bool = True) -> list[str]:
    """Independent check (shares no code with the solvers except the instance data)."""
    errs = []
    if len(sol.assign) != inst.m:
        return ["assignment length"]
    for j, i in enumerate(sol.assign):
        if i < 0 or i >= inst.n:
            errs.append(f"customer {j} unassigned")
        elif not sol.open[i]:
            errs.append(f"customer {j} assigned to closed facility {i}")
    if capacitated:
        for i in range(inst.n):
            load = sum(inst.demand[j] for j in range(inst.m) if sol.assign[j] == i)
            if load > inst.capacity[i] * (1 + 1e-9):
                errs.append(f"facility {i} over capacity")
    cost = sum(inst.fixed[i] for i in range(inst.n) if sol.open[i]) + sum(inst.cost[sol.assign[j], j] for j in range(inst.m))
    if abs(cost - sol.cost) > 1e-6 * max(1.0, abs(cost)):
        errs.append(f"cost mismatch {cost} vs {sol.cost}")
    return errs


# ============================================================ assignment subroutines


def regret_assign(inst: LocationInstance, open_: np.ndarray) -> np.ndarray:
    """Single-source assignment to open facilities by maximum regret (Martello-Toth style).
    Returns -1 for customers that no longer fit anywhere."""
    open_idx = np.flatnonzero(open_)
    m = inst.m
    assign = np.full(m, -1)
    if len(open_idx) == 0:
        return assign
    rem = inst.capacity[open_idx].astype(float).copy()
    C = inst.cost[open_idx]  # (k, m)
    dem = inst.demand
    todo = np.ones(m, dtype=bool)
    big = 1e18
    for _ in range(m):
        if not todo.any():
            break
        fits = dem[None, :] <= rem[:, None] + 1e-9
        cc = np.where(fits, C, big)
        cc[:, ~todo] = big
        if len(open_idx) > 1:
            part = np.partition(cc, 1, axis=0)
            best, second = part[0], part[1]
        else:
            best, second = cc[0], np.full(m, big)
        regret = np.where(todo, np.where(best >= big, np.inf, np.minimum(second, big) - best), -np.inf)
        j = int(np.argmax(regret))
        if not np.isfinite(regret[j]) and regret[j] < 0:
            break
        if best[j] >= big:  # a customer that fits nowhere: give up on it
            todo[j] = False
            continue
        k = int(np.argmin(cc[:, j]))
        assign[j] = open_idx[k]
        rem[k] -= dem[j]
        todo[j] = False
    return assign


def fast_assign(inst: LocationInstance, open_: np.ndarray) -> tuple[np.ndarray, float]:
    """Static-regret greedy (one pass): customers sorted by regret between their two cheapest open
    facilities, each assigned to its cheapest facility with room left. ~10x faster than
    regret_assign; used inside neighbourhood search. Returns (assignment, cost or inf)."""
    open_idx = np.flatnonzero(open_)
    if len(open_idx) == 0 or inst.capacity[open_idx].sum() < inst.demand.sum():
        return np.full(inst.m, -1), float("inf")
    C = inst.cost[open_idx]
    order_fac = np.argsort(C, axis=0)  # (k, m)
    if len(open_idx) > 1:
        srt = np.take_along_axis(C, order_fac[:2], axis=0)
        regret = srt[1] - srt[0]
    else:
        regret = np.zeros(inst.m)
    rem = inst.capacity[open_idx].tolist()
    dem = inst.demand.tolist()
    assign = np.full(inst.m, -1)
    of = order_fac.T.tolist()
    total = float(inst.fixed[open_idx].sum())
    for j in np.argsort(-regret).tolist():
        for k in of[j]:
            if dem[j] <= rem[k] + 1e-9:
                rem[k] -= dem[j]
                assign[j] = open_idx[k]
                total += C[k, j]
                break
        else:
            return assign, float("inf")
    # facilities left empty still pay their fixed cost here; callers close them when polishing
    return assign, total


def improve_assignment(inst: LocationInstance, open_: np.ndarray, assign: np.ndarray, max_passes: int = 20) -> np.ndarray:
    """Shift and swap local search on a single-source assignment (first improvement)."""
    assign = assign.copy()
    open_idx = np.flatnonzero(open_)
    load = np.bincount(assign[assign >= 0], weights=inst.demand[assign >= 0], minlength=inst.n)
    dem, C, cap = inst.demand, inst.cost, inst.capacity
    for _ in range(max_passes):
        improved = False
        for j in range(inst.m):  # shift
            a = assign[j]
            if a < 0:
                continue
            delta = C[open_idx, j] - C[a, j]
            ok = load[open_idx] + dem[j] <= cap[open_idx] + 1e-9
            delta = np.where(ok & (open_idx != a), delta, np.inf)
            k = int(np.argmin(delta))
            if delta[k] < -1e-9:
                b = open_idx[k]
                load[a] -= dem[j]
                load[b] += dem[j]
                assign[j] = b
                improved = True
        for j in range(inst.m):  # swap j with a customer of another facility
            a = assign[j]
            if a < 0:
                continue
            others = np.flatnonzero((assign >= 0) & (assign != a))
            if len(others) == 0:
                continue
            b = assign[others]
            delta = C[b, j] + C[a, others] - C[a, j] - C[b, others]
            ok = (load[b] - dem[others] + dem[j] <= cap[b] + 1e-9) & (load[a] - dem[j] + dem[others] <= cap[a] + 1e-9)
            delta = np.where(ok, delta, np.inf)
            k = int(np.argmin(delta))
            if delta[k] < -1e-9:
                o, bb = int(others[k]), int(b[k])
                load[a] += dem[o] - dem[j]
                load[bb] += dem[j] - dem[o]
                assign[j], assign[o] = bb, a
                improved = True
        if not improved:
            break
    return assign


def solve_gap(inst: LocationInstance, open_: np.ndarray, time_limit: float = 10.0,
              warm: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, float]:
    """Exact single-source assignment (generalized assignment problem) for a fixed open set, by
    MILP. This is the 'math' step of the matheuristics: the search decides *where* hubs are, the
    solver decides *who* each hub serves. Falls back to `warm` if the MILP finds nothing better."""
    open_idx = np.flatnonzero(open_)
    prob = pulp.LpProblem("gap", pulp.LpMinimize)
    x = {(i, j): pulp.LpVariable(f"x{i}_{j}", cat="Binary") for i in open_idx for j in range(inst.m)}
    prob += pulp.lpSum(float(inst.cost[i, j]) * v for (i, j), v in x.items())
    for j in range(inst.m):
        prob += pulp.lpSum(x[i, j] for i in open_idx) == 1
    for i in open_idx:
        prob += pulp.lpSum(float(inst.demand[j]) * x[i, j] for j in range(inst.m)) <= float(inst.capacity[i])
    prob.solve(pulp.HiGHS(msg=False, timeLimit=time_limit))
    assign = np.full(inst.m, -1)
    for (i, j), v in x.items():
        if (v.value() or 0) > 0.5:
            assign[j] = i
    best = (open_, warm, float("inf")) if warm is None else (open_, warm, evaluate(inst, open_, warm)[0])
    if (assign >= 0).all():
        o = np.zeros(inst.n, dtype=bool)
        o[np.unique(assign)] = True
        c, feas = evaluate(inst, o, assign)
        if feas and c < best[2]:
            return o, assign, c
    if warm is not None:
        o = np.zeros(inst.n, dtype=bool)
        o[np.unique(warm)] = True
        return o, warm, evaluate(inst, o, warm)[0]
    return best


def _solution_from_open(inst: LocationInstance, open_: np.ndarray, polish: bool = True) -> tuple[np.ndarray, np.ndarray, float]:
    open_ = np.asarray(open_, dtype=bool).copy()
    assign = regret_assign(inst, open_)
    if (assign < 0).any():
        return open_, assign, float("inf")
    if polish:
        assign = improve_assignment(inst, open_, assign)
    open_ = np.zeros(inst.n, dtype=bool)
    open_[np.unique(assign)] = True  # close empty facilities
    cost, feasible = evaluate(inst, open_, assign)
    return open_, assign, cost if feasible else float("inf")


# ============================================================ exact MILP


def solve_cflp_milp(inst: LocationInstance, time_limit: float = 120.0, capacitated: bool = True,
                    max_time_min: float | None = None, co2_cap: float | None = None,
                    objective: str = "cost", msg: bool = False, cost_cap: float | None = None,
                    co2_weight: float = 0.0) -> LocationSolution:
    """CFLP-SS (or UFLP when capacitated=False). Optional coverage limit (assign only within
    max_time_min) and CO2 cap (epsilon-constraint). objective = "cost" | "co2"."""
    t0 = time.perf_counter()
    n, m = inst.n, inst.m
    allowed = np.ones((n, m), dtype=bool) if max_time_min is None else inst.time_min <= max_time_min
    if not allowed.any(axis=0).all():
        return LocationSolution(np.zeros(n, bool), np.full(m, -1), float("inf"), "MILP", status="Infeasible")
    prob = pulp.LpProblem("cflp", pulp.LpMinimize)
    y = [pulp.LpVariable(f"y{i}", cat="Binary") for i in range(n)]
    pairs = [(i, j) for i in range(n) for j in range(m) if allowed[i, j]]
    x = {p: pulp.LpVariable(f"x{p[0]}_{p[1]}", cat="Binary") for p in pairs}
    by_j = {j: [] for j in range(m)}
    by_i = {i: [] for i in range(n)}
    for i, j in pairs:
        by_j[j].append(i)
        by_i[i].append(j)
    cost_expr = pulp.lpSum(float(inst.fixed[i]) * y[i] for i in range(n)) + pulp.lpSum(float(inst.cost[i, j]) * x[i, j] for i, j in pairs)
    hub = inst.hub_emissions()
    co2_expr = (pulp.lpSum(float(inst.co2[i, j]) * x[i, j] for i, j in pairs)
                + pulp.lpSum(float(hub[i]) * y[i] for i in range(n)))
    if objective == "cost":
        prob += cost_expr + co2_weight * co2_expr if co2_weight else cost_expr
    else:
        prob += co2_expr
    for j in range(m):
        prob += pulp.lpSum(x[i, j] for i in by_j[j]) == 1
    for i in range(n):
        if capacitated:
            prob += pulp.lpSum(float(inst.demand[j]) * x[i, j] for j in by_i[i]) <= float(inst.capacity[i]) * y[i]
    for i, j in pairs:
        prob += x[i, j] <= y[i]
    if co2_cap is not None:
        prob += co2_expr <= co2_cap
    if cost_cap is not None:
        prob += cost_expr <= cost_cap
    solver = pulp.HiGHS(msg=msg, timeLimit=time_limit)
    prob.solve(solver)
    status = pulp.LpStatus[prob.status]
    open_ = np.array([(v.value() or 0) > 0.5 for v in y])
    assign = np.full(m, -1)
    for (i, j), v in x.items():
        if (v.value() or 0) > 0.5:
            assign[j] = i
    cost, feasible = evaluate(inst, open_, assign) if (assign >= 0).all() else (float("inf"), False)
    lb = _highs_bound(prob)
    return LocationSolution(open_, assign, cost if feasible else float("inf"), "MILP", lower_bound=lb,
                            runtime_s=time.perf_counter() - t0, status=status)


def _highs_bound(prob) -> float:
    """Best bound reported by HiGHS through PuLP (if the solver model is retained)."""
    try:
        h = prob.solverModel
        return float(h.getInfo().mip_dual_bound)
    except Exception:  # noqa: BLE001 - PuLP/HiGHS versions differ; the bound is informative only
        return float("nan")


def solve_cflp_lp(inst: LocationInstance) -> float:
    """LP relaxation value of CFLP-SS with strong linking constraints."""
    n, m = inst.n, inst.m
    prob = pulp.LpProblem("cflp_lp", pulp.LpMinimize)
    y = [pulp.LpVariable(f"y{i}", 0, 1) for i in range(n)]
    x = {(i, j): pulp.LpVariable(f"x{i}_{j}", 0, 1) for i in range(n) for j in range(m)}
    prob += pulp.lpSum(float(inst.fixed[i]) * y[i] for i in range(n)) + pulp.lpSum(float(inst.cost[i, j]) * x[i, j] for i, j in x)
    for j in range(m):
        prob += pulp.lpSum(x[i, j] for i in range(n)) == 1
    for i in range(n):
        prob += pulp.lpSum(float(inst.demand[j]) * x[i, j] for j in range(m)) <= float(inst.capacity[i]) * y[i]
    for (i, j), v in x.items():
        prob += v <= y[i]
    prob.solve(pulp.HiGHS(msg=False))
    return float(pulp.value(prob.objective))


# ============================================================ Lagrangian relaxation


def _knapsack_max(values: np.ndarray, weights: np.ndarray, cap: int) -> tuple[float, np.ndarray]:
    """0-1 knapsack, integer weights, by DP over capacity. Returns (best value, chosen mask)."""
    k = len(values)
    if k == 0:
        return 0.0, np.zeros(0, dtype=bool)
    best = np.zeros(cap + 1)
    take = np.zeros((k, cap + 1), dtype=bool)
    for idx in range(k):
        w, v = int(weights[idx]), float(values[idx])
        if w == 0:
            best = best + v
            take[idx, :] = True
            continue
        if w > cap:
            continue
        cand = best[:-w] + v
        better = cand > best[w:]
        take[idx, w:] = better
        new = best.copy()
        new[w:] = np.where(better, cand, best[w:])
        best = new
    chosen = np.zeros(k, dtype=bool)
    c = int(np.argmax(best))
    val = float(best[c])
    for idx in range(k - 1, -1, -1):
        if take[idx, c]:
            chosen[idx] = True
            c -= int(weights[idx])
    return val, chosen


def lagrangian(inst: LocationInstance, time_limit: float = 30.0, max_iters: int = 3000, resolution: int = 1500,
               seed: int = 0, heuristic_every: int = 10, gap_polish: int = 3) -> LocationSolution:
    """Lagrangian relaxation of sum_i x_ij = 1 for CFLP-SS with a Lagrangian heuristic.

    L(u) = sum_j u_j + sum_i min(0, f_i - max_knapsack_i(u)),  knapsack_i over {j: u_j - c_ij > 0}.
    Weights are floor(d_j / unit) and capacity ceil(C_i / unit) -> a relaxation of each knapsack,
    so L(u) remains a valid lower bound."""
    t0 = time.perf_counter()
    n, m = inst.n, inst.m
    unit = float(inst.capacity.max()) / resolution
    W = np.floor(inst.demand / unit).astype(int)
    caps = np.ceil(inst.capacity / unit).astype(int)
    # initial multipliers: cheapest cost plus a capacity-proportional share of fixed cost
    share = inst.fixed[:, None] * inst.demand[None, :] / inst.capacity[:, None]
    u = (inst.cost + share).min(axis=0)
    best_lb, best = -np.inf, None
    ub = float("inf")
    open0 = np.ones(n, dtype=bool)
    o, a, c = _solution_from_open(inst, open0)
    if c < ub:
        ub, best = c, (o, a)
    theta, stall = 2.0, 0
    pool: dict[bytes, tuple] = {}
    history = [(time.perf_counter() - t0, ub)]
    it = 0
    while it < max_iters and time.perf_counter() - t0 < time_limit:
        it += 1
        x = np.zeros((n, m), dtype=bool)
        y = np.zeros(n, dtype=bool)
        L = float(u.sum())
        for i in range(n):
            prof = u - inst.cost[i]
            cand = np.flatnonzero(prof > 0)
            val, chosen = _knapsack_max(prof[cand], W[cand], int(caps[i]))
            if inst.fixed[i] - val < 0:
                y[i] = True
                x[i, cand[chosen]] = True
                L += inst.fixed[i] - val
        if L > best_lb + 1e-9:
            best_lb, stall = L, 0
        else:
            stall += 1
            if stall >= 20:
                theta, stall = theta / 2.0, 0
        if it % heuristic_every == 1 or it < 5:
            open_ = y.copy()
            if inst.capacity[open_].sum() < inst.demand.sum() * 1.05:  # add capacity cheaply
                for i in np.argsort(inst.fixed / inst.capacity):
                    if inst.capacity[open_].sum() >= inst.demand.sum() * 1.05:
                        break
                    open_[i] = True
            o, a, c = _solution_from_open(inst, open_)
            if np.isfinite(c):
                pool[np.packbits(o).tobytes()] = (c, o, a)
            if c < ub - 1e-9:
                ub, best = c, (o, a)
                history.append((time.perf_counter() - t0, ub))
        g = 1.0 - x.sum(axis=0)
        norm2 = float((g**2).sum())
        if norm2 == 0:  # subproblem solution is feasible for the original problem
            break
        if theta < 1e-4 or (ub - best_lb) / max(1.0, abs(ub)) < 1e-6:
            break
        step = theta * (ub - L) / norm2
        u = u + step * g
    if gap_polish:  # matheuristic step: exact assignment for the most promising hub sets
        for c, o, a in sorted(pool.values(), key=lambda t: t[0])[:gap_polish]:
            go, ga, gc = solve_gap(inst, o, warm=a)
            if gc < ub - 1e-9:
                ub, best = gc, (go, ga)
                history.append((time.perf_counter() - t0, ub))
    o, a = best
    cost, _ = evaluate(inst, o, a)
    return LocationSolution(o, a, cost, "Lagrangian", lower_bound=best_lb, runtime_s=time.perf_counter() - t0,
                            status=f"{it} iterations", history=history)


# ============================================================ constructive + VNS


class _OpenSetEvaluator:
    """Cached cost of an open-facility set (fast static-regret assignment, empty hubs closed)."""

    def __init__(self, inst: LocationInstance):
        self.inst = inst
        self.cache: dict[bytes, float] = {}
        self.assignments: dict[bytes, np.ndarray] = {}

    def promote(self, open_: np.ndarray, gap: bool) -> tuple[np.ndarray, np.ndarray, float]:
        """Turn a proxy-evaluated open set into a polished solution (shift/swap, optional exact GAP)."""
        self(open_)
        a = self.assignments.get(np.packbits(open_).tobytes())
        if a is None:
            return open_, np.full(self.inst.m, -1), float("inf")
        a = improve_assignment(self.inst, open_, a)
        o = np.zeros(self.inst.n, dtype=bool)
        o[np.unique(a)] = True
        if gap:
            return solve_gap(self.inst, o, warm=a)
        return o, a, evaluate(self.inst, o, a)[0]

    def __call__(self, open_: np.ndarray) -> float:
        key = np.packbits(open_).tobytes()
        c = self.cache.get(key)
        if c is None:
            assign, c = fast_assign(self.inst, open_)
            if not np.isfinite(c) and self.inst.capacity[open_].sum() >= self.inst.demand.sum():
                assign = regret_assign(self.inst, open_)  # slower but packs tight capacities better
                if (assign >= 0).all():
                    c = float(self.inst.fixed[open_].sum() + self.inst.cost[assign, np.arange(self.inst.m)].sum())
            if np.isfinite(c):
                self.assignments[key] = assign
                unused = open_.copy()
                unused[np.unique(assign)] = False
                c -= float(self.inst.fixed[unused].sum())
            self.cache[key] = c
        return c


def greedy_drop(inst: LocationInstance) -> LocationSolution:
    """Start with every candidate open; repeatedly close the facility whose closure saves most."""
    t0 = time.perf_counter()
    ev = _OpenSetEvaluator(inst)
    open_ = np.ones(inst.n, dtype=bool)
    best = ev(open_)
    while True:
        cand = None
        for i in np.flatnonzero(open_):
            trial = open_.copy()
            trial[i] = False
            tc = ev(trial)
            if tc < best - 1e-9 and (cand is None or tc < cand[1]):
                cand = (trial, tc)
        if cand is None:
            break
        open_, best = cand
    open_, a, best = _solution_from_open(inst, open_)
    return LocationSolution(open_, a, best, "Greedy-DROP", runtime_s=time.perf_counter() - t0,
                            history=[(time.perf_counter() - t0, best)])


def vns(inst: LocationInstance, seed: int = 0, time_limit: float = 30.0, k_max: int = 4,
        gap_polish: bool = True) -> LocationSolution:
    """Basic VNS over open-facility sets. Shaking = k random flip/swap moves; local search =
    first improvement over the flip and swap neighbourhoods in random order, evaluated with the
    fast static-regret assignment; improving solutions are re-assigned by regret + shift/swap."""
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    ev = _OpenSetEvaluator(inst)
    start = greedy_drop(inst)
    best = (start.open.copy(), start.assign.copy(), start.cost)

    history = [(time.perf_counter() - t0, start.cost)]

    def out_of_time():
        return time.perf_counter() - t0 >= time_limit

    def local_search(open_, cost):
        improved = True
        while improved and not out_of_time():
            improved = False
            opened, closed = np.flatnonzero(open_), np.flatnonzero(~open_)
            moves = [(int(i), -1) for i in range(inst.n)] + [(int(i), int(k)) for i in opened for k in closed]
            for idx in rng.permutation(len(moves)):
                i, k = moves[idx]
                trial = open_.copy()
                if k < 0:
                    trial[i] = ~trial[i]
                else:
                    trial[i], trial[k] = False, True
                tc = ev(trial)
                if tc < cost - 1e-9:
                    open_, cost, improved = trial, tc, True
                    break
                if out_of_time():
                    break
        return open_, cost

    # incumbent = start set polished by the exact assignment; the proxy only guides the local search,
    # acceptance uses the true (polished) cost
    o, a, c = ev.promote(start.open, gap_polish)
    if c < best[2]:
        best = (o, a, c)
        history.append((time.perf_counter() - t0, c))
    cur_open = best[0].copy()
    k = 1
    first = True
    while not out_of_time():
        trial = cur_open.copy()
        if not first:
            for _ in range(k):
                opened, closed = np.flatnonzero(trial), np.flatnonzero(~trial)
                if rng.random() < 0.5 and len(opened) and len(closed):
                    trial[rng.choice(opened)], trial[rng.choice(closed)] = False, True
                else:
                    i = rng.integers(inst.n)
                    trial[i] = ~trial[i]
        first = False
        tc = ev(trial)
        if not np.isfinite(tc):
            k = k % k_max + 1
            continue
        lo, _ = local_search(trial, tc)
        o, a, c = ev.promote(lo, gap_polish)
        if c < best[2] - 1e-9:
            best = (o, a, c)
            cur_open, k = o.copy(), 1
            history.append((time.perf_counter() - t0, c))
        else:
            k = k % k_max + 1
    o, a, c = best
    return LocationSolution(o, a, c, "VNS", runtime_s=time.perf_counter() - t0, history=history)


# ============================================================ p-median, UFLP, set covering


def solve_pmedian(inst: LocationInstance, p: int, time_limit: float = 60.0) -> LocationSolution:
    """p-median on demand-weighted distance (litres x km); fixed costs ignored, uncapacitated."""
    t0 = time.perf_counter()
    n, m = inst.n, inst.m
    w = inst.demand[None, :] * inst.dist_km
    prob = pulp.LpProblem("pmedian", pulp.LpMinimize)
    y = [pulp.LpVariable(f"y{i}", cat="Binary") for i in range(n)]
    x = {(i, j): pulp.LpVariable(f"x{i}_{j}", 0, 1) for i in range(n) for j in range(m)}  # integral given y
    prob += pulp.lpSum(float(w[i, j]) * v for (i, j), v in x.items())
    for j in range(m):
        prob += pulp.lpSum(x[i, j] for i in range(n)) == 1
    for (i, j), v in x.items():
        prob += v <= y[i]
    prob += pulp.lpSum(y) == p
    prob.solve(pulp.HiGHS(msg=False, timeLimit=time_limit))
    open_ = np.array([(v.value() or 0) > 0.5 for v in y])
    idx = np.flatnonzero(open_)
    assign = idx[np.argmin(inst.dist_km[idx], axis=0)]
    cost, _ = evaluate(inst, open_, assign)
    return LocationSolution(open_, assign, cost, f"p-median(p={p})", runtime_s=time.perf_counter() - t0,
                            status=pulp.LpStatus[prob.status], lower_bound=float((w[assign, np.arange(m)]).sum()))


def teitz_bart(inst: LocationInstance, p: int, seed: int = 0) -> tuple[np.ndarray, float]:
    """Vertex-substitution heuristic for p-median. Returns (open mask, weighted distance)."""
    rng = np.random.default_rng(seed)
    w = inst.demand[None, :] * inst.dist_km
    open_ = np.zeros(inst.n, dtype=bool)
    open_[rng.choice(inst.n, p, replace=False)] = True

    def val(o):
        return float(w[o].min(axis=0).sum())

    cur = val(open_)
    improved = True
    while improved:
        improved = False
        for i in np.flatnonzero(open_):
            for k in np.flatnonzero(~open_):
                t = open_.copy()
                t[i], t[k] = False, True
                v = val(t)
                if v < cur - 1e-9:
                    open_, cur, improved = t, v, True
                    break
            if improved:
                break
    return open_, cur


def solve_set_covering(inst: LocationInstance, max_time_min: float, time_limit: float = 60.0) -> tuple[np.ndarray, float, str]:
    """Minimum fixed-cost set of hubs such that every customer is within max_time_min."""
    cover = inst.time_min <= max_time_min
    if not cover.any(axis=0).all():
        return np.zeros(inst.n, bool), float("inf"), "Infeasible"
    prob = pulp.LpProblem("sclp", pulp.LpMinimize)
    y = [pulp.LpVariable(f"y{i}", cat="Binary") for i in range(inst.n)]
    prob += pulp.lpSum(float(inst.fixed[i]) * y[i] for i in range(inst.n))
    for j in range(inst.m):
        prob += pulp.lpSum(y[i] for i in np.flatnonzero(cover[:, j])) >= 1
    prob.solve(pulp.HiGHS(msg=False, timeLimit=time_limit))
    open_ = np.array([(v.value() or 0) > 0.5 for v in y])
    return open_, float(inst.fixed[open_].sum()), pulp.LpStatus[prob.status]


def greedy_set_covering(inst: LocationInstance, max_time_min: float) -> tuple[np.ndarray, float]:
    """Chvatal's greedy: pick the hub with the lowest cost per newly covered customer."""
    cover = inst.time_min <= max_time_min
    open_ = np.zeros(inst.n, dtype=bool)
    unc = np.ones(inst.m, dtype=bool)
    while unc.any():
        gain = (cover & unc[None, :]).sum(axis=1)
        ratio = np.where(gain > 0, inst.fixed / np.maximum(gain, 1), np.inf)
        i = int(np.argmin(ratio))
        if not np.isfinite(ratio[i]):
            return open_, float("inf")
        open_[i] = True
        unc &= ~cover[i]
    return open_, float(inst.fixed[open_].sum())
