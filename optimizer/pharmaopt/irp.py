"""Inventory Routing Problem (IRP): when to deliver, how much, and on which route — together
(ARCHITECTURE.md §6.4). Vendor-managed replenishment of hospitals / pharmacies by a regional warehouse.

Model (Archetti, Bertazzi, Laporte & Speranza 2007, maximum-level policy, multi-vehicle):
    customers i = 1..n consume r_it litres on day t (forecast), hold I_it with 0 <= I_it,
    maximum level U_i (I_{i,t-1} + q_it <= U_i: delivered goods must fit), holding cost h_i,
    K vehicles of capacity Q per day, routing cost per km + fixed cost per route.
    No stock-outs. No terminal-inventory condition (reported instead).

Methods
-------
* MILP (HiGHS): two-index arc variables per day + single-commodity load flow (capacity and subtour
  elimination), visits deliver at least 1 litre.
* RWN baseline (what hospitals do today, retailer-managed): each customer is replenished up to U_i
  on the day it would otherwise run out; deliveries routed daily by Clarke-Wright + 2-opt.
* ALNS matheuristic (vendor-managed): the search moves *visit days*; for a visit schedule the
  holding-optimal quantities are computed per customer (just-in-time cover until the next visit),
  days are routed by savings + 2-opt (cached), and the best schedule is polished by an LP that
  re-optimises all quantities on the fixed routes.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np
import pulp

P_STOCKOUT = 1000.0  # MAD per litre short (search penalty only)
P_FLEET = 5000.0  # MAD per route beyond K (search penalty only)
MIN_DROP = 1.0  # litres: a stop delivers at least this much (same rule in every method and the validator)


@dataclass
class IRPInstance:
    name: str
    coords: np.ndarray  # (n+1, 2), node 0 = depot
    dist: np.ndarray  # (n+1, n+1) km
    rate: np.ndarray  # (n+1, T) litres consumed per day (row 0 unused)
    U: np.ndarray  # (n+1,) maximum level
    I0: np.ndarray  # (n+1,) initial inventory
    h: np.ndarray  # (n+1,) MAD per litre per day
    Q: float
    K: int
    cost_km: float = 4.0
    fixed_route: float = 350.0
    labels: list[str] = field(default_factory=list)

    @property
    def n(self) -> int:
        return len(self.U) - 1

    @property
    def T(self) -> int:
        return self.rate.shape[1]


@dataclass
class IRPSolution:
    q: np.ndarray  # (n+1, T) delivered litres
    routes: list[list[list[int]]]  # routes[t] = list of routes (customer sequences)
    cost: float
    routing_cost: float
    holding_cost: float
    method: str = ""
    runtime_s: float = 0.0
    lower_bound: float = float("nan")
    status: str = ""
    history: list[tuple[float, float]] = field(default_factory=list)


# ============================================================ instances


def generate_irp(n: int, T: int, seed: int, cap_days: tuple[float, float] = (3.0, 7.0), Q: float = 1500.0,
                 fleet_slack: float = 1.6) -> IRPInstance:
    """Seeded synthetic instance on a 120 x 120 km region (same geometry as the routing study).
    Consumption 20-120 L/day per site with +-20 % daily variation; storage room for 3-7 days."""
    rng = np.random.default_rng(50_000 + seed)
    pts = rng.uniform(0, 120, size=(n, 2))
    coords = np.vstack([[60.0, 60.0], pts])
    diff = coords[:, None, :] - coords[None, :, :]
    dist = np.sqrt((diff**2).sum(axis=2)) * 1.3
    r = rng.uniform(20, 120, n)
    rate = np.zeros((n + 1, T))
    rate[1:] = (r[:, None] * rng.uniform(0.8, 1.2, (n, T))).round(1)
    U = np.concatenate([[0.0], (r * rng.uniform(*cap_days, n)).round()])
    U[1:] = np.maximum(U[1:], rate[1:].max(axis=1) * 1.5)
    I0 = np.concatenate([[0.0], (U[1:] * rng.uniform(0.2, 0.9, n)).round()])
    h = np.concatenate([[0.0], rng.uniform(0.05, 0.6, n).round(3)])  # MAD / L / day (medicine value x 20 %/yr)
    K = max(1, int(math.ceil(fleet_slack * rate[1:].sum(axis=0).max() / Q)) + 1)
    return IRPInstance(f"irp-n{n}-T{T}-s{seed}", coords, dist, rate, U, I0, h, Q, K,
                       labels=["depot"] + [f"c{i}" for i in range(1, n + 1)])


def irp_from_network(net, regional_site: int, T: int = 6, cap_days: float = 5.0, Q: float = 1500.0, K: int = 4,
                     start_day: int = 0) -> IRPInstance:
    """Regional warehouse and its hospitals/pharmacies; litres/day from the network demand series."""
    custs = [s.idx for s in net.sites if s.region == regional_site]
    vol = {p.gtin: p.unit_volume_l for p in net.products}
    value = {p.gtin: p.unit_cost / p.unit_volume_l * p.holding_rate / 365.0 for p in net.products}
    nodes = [regional_site] + custs
    rate = np.zeros((len(nodes), T))
    h = np.zeros(len(nodes))
    for k, j in enumerate(custs, start=1):
        keys = [(jj, g) for (jj, g) in net.demand if jj == j]
        daily = sum(net.demand[key] * vol[key[1]] for key in keys)
        mean = float(daily.mean())
        rate[k] = np.maximum(0.1, np.convolve(daily, np.ones(7) / 7, mode="same")[start_day:start_day + T]).round(2)
        litres = np.array([net.demand[key].mean() * vol[key[1]] for key in keys])
        h[k] = float((litres * np.array([value[key[1]] for key in keys])).sum() / max(litres.sum(), 1e-9))
        del mean
    U = np.concatenate([[0.0], rate[1:].mean(axis=1) * cap_days])
    I0 = U * 0.5
    idx = np.array(nodes)
    return IRPInstance(f"irp-{net.sites[regional_site].city}", np.array([[net.sites[i].lon, net.sites[i].lat] for i in nodes]),
                       net.dist_km[np.ix_(idx, idx)], rate, U, I0, h, Q, K,
                       labels=[net.sites[i].name for i in nodes])


# ============================================================ validation (independent)


def validate(inst: IRPInstance, sol: IRPSolution, tol: float = 1e-6) -> list[str]:
    errs = []
    n, T = inst.n, inst.T
    routing = 0.0
    for t in range(T):
        if len(sol.routes[t]) > inst.K:
            errs.append(f"day {t}: {len(sol.routes[t])} routes > K={inst.K}")
        seen = []
        for r in sol.routes[t]:
            load = sum(sol.q[i, t] for i in r)
            if load > inst.Q + tol:
                errs.append(f"day {t}: route over capacity ({load:.1f})")
            path = [0] + list(r) + [0]
            routing += inst.cost_km * sum(inst.dist[a, b] for a, b in zip(path, path[1:])) + inst.fixed_route
            seen += list(r)
        if len(seen) != len(set(seen)):
            errs.append(f"day {t}: customer visited twice")
        for i in range(1, n + 1):
            if sol.q[i, t] > tol and i not in seen:
                errs.append(f"day {t}: delivery to {i} without a visit")
        for i in seen:
            if sol.q[i, t] < MIN_DROP - 1e-6:
                errs.append(f"day {t}: stop at {i} delivers less than {MIN_DROP} L")
    holding = 0.0
    for i in range(1, n + 1):
        I = inst.I0[i]
        for t in range(T):
            if sol.q[i, t] < -tol:
                errs.append("negative delivery")
            if I + sol.q[i, t] > inst.U[i] + 1e-4:
                errs.append(f"customer {i} day {t}: above maximum level")
            I = I + sol.q[i, t] - inst.rate[i, t]
            if I < -1e-4:
                errs.append(f"customer {i} day {t}: stock-out")
            holding += inst.h[i] * max(I, 0.0)
    if abs(routing + holding - sol.cost) > 1e-4 * max(1.0, sol.cost):
        errs.append(f"cost mismatch: recomputed {routing + holding:.2f} vs {sol.cost:.2f}")
    return errs


# ============================================================ daily routing (savings + 2-opt)


def _route_len(D, r) -> float:
    if not r:
        return 0.0
    s = D[0][r[0]] + D[r[-1]][0]
    for a, b in zip(r, r[1:]):
        s += D[a][b]
    return s


def _two_opt(D, r: list[int]) -> list[int]:
    """2-opt on one route. Valid for asymmetric matrices (real road networks): a reversal reverses the
    direction of the inner arcs, so each move is accepted only if the true route length decreases,
    which also guarantees termination."""
    if len(r) < 3:
        return r
    path = [0] + r + [0]

    def length(p):
        return sum(D[a][b] for a, b in zip(p, p[1:]))

    cur = length(path)
    improved = True
    while improved:
        improved = False
        for i in range(1, len(path) - 2):
            for j in range(i + 1, len(path) - 1):
                a, b, c, d = path[i - 1], path[i], path[j], path[j + 1]
                if D[a][c] + D[b][d] < D[a][b] + D[c][d] - 1e-9:  # cheap screen (exact when D is symmetric)
                    cand = path[:i] + path[i:j + 1][::-1] + path[j + 1:]
                    lc = length(cand)
                    if lc < cur - 1e-9:
                        path, cur, improved = cand, lc, True
    return path[1:-1]


def savings_routes(D, customers: list[int], load: dict[int, float], Q: float) -> list[list[int]]:
    """Clarke-Wright parallel savings with capacity, then 2-opt on every route."""
    routes = {i: [i] for i in customers}
    rload = {i: load[i] for i in customers}
    where = {i: i for i in customers}
    sav = sorted(((D[0][i] + D[0][j] - D[i][j], i, j) for a, i in enumerate(customers) for j in customers[a + 1:]),
                 reverse=True)
    for s, i, j in sav:
        if s <= 0:
            break
        ri, rj = where[i], where[j]
        if ri == rj or rload[ri] + rload[rj] > Q + 1e-9:
            continue
        A, B = routes[ri], routes[rj]
        if A[-1] == i and B[0] == j:
            new = A + B
        elif A[0] == i and B[-1] == j:
            new = B + A
        elif A[-1] == i and B[-1] == j:
            new = A + B[::-1]
        elif A[0] == i and B[0] == j:
            new = A[::-1] + B
        else:
            continue
        routes[ri] = new
        rload[ri] += rload[rj]
        del routes[rj], rload[rj]
        for c in B:
            where[c] = ri
    return [_two_opt(D, r) for r in routes.values()]


class DayRouter:
    """Cached daily routing: key = visited customers with their loads."""

    def __init__(self, inst: IRPInstance):
        self.inst = inst
        self.D = inst.dist.tolist()
        self.cache: dict[tuple, tuple[float, list[list[int]]]] = {}

    def __call__(self, day_loads: dict[int, float]) -> tuple[float, list[list[int]]]:
        key = tuple(sorted((i, round(q, 3)) for i, q in day_loads.items()))
        hit = self.cache.get(key)
        if hit is None:
            custs = [i for i, _ in key]
            routes = savings_routes(self.D, custs, dict(day_loads), self.inst.Q) if custs else []
            cost = sum(self.inst.cost_km * _route_len(self.D, r) + self.inst.fixed_route for r in routes)
            hit = (cost, routes)
            if len(self.cache) > 200_000:
                self.cache.clear()
            self.cache[key] = hit
        return hit


# ============================================================ quantities for a visit schedule


def jit_customer(inst: IRPInstance, i: int, days: list[int]) -> tuple[np.ndarray, float, float]:
    """Holding-optimal deliveries for customer i visited on `days`: each visit brings just enough to
    last until the next visit (capped by the maximum level and the vehicle capacity).
    Returns (q over T, holding cost, litres short)."""
    T = inst.T
    q = np.zeros(T)
    I = float(inst.I0[i])
    hold = short = 0.0
    vis = sorted(set(days))
    nxt_of = {d: (vis[k + 1] if k + 1 < len(vis) else T) for k, d in enumerate(vis)}
    r = inst.rate[i]
    for t in range(T):
        if t in nxt_of:
            need = float(r[t:nxt_of[t]].sum()) - I
            if 0.0 < need < MIN_DROP:
                need = MIN_DROP
            qq = min(max(need, 0.0), inst.U[i] - I, inst.Q)
            q[t] = qq if qq >= MIN_DROP - 1e-9 else 0.0  # a visit that cannot drop MIN_DROP is skipped
            I += q[t]
        I -= r[t]
        if I < -1e-9:
            short += -I
            I = 0.0
        hold += inst.h[i] * I
    return q, hold, short


@dataclass
class _State:
    visits: list[set[int]]  # visits[i] = set of days (index 0 unused)
    q: np.ndarray
    hold: np.ndarray  # per customer
    short: np.ndarray
    day_cost: list[float]
    day_routes: list[list[list[int]]]

    def total(self, K: int) -> float:
        over = sum(max(0, len(r) - K) for r in self.day_routes)
        return float(sum(self.day_cost) + self.hold.sum() + P_STOCKOUT * self.short.sum() + P_FLEET * over)

    def true_cost(self) -> float:
        return float(sum(self.day_cost) + self.hold.sum())

    def feasible(self, K: int) -> bool:
        return self.short.sum() < 1e-6 and all(len(r) <= K for r in self.day_routes)


def _build_state(inst: IRPInstance, router: DayRouter, visits: list[set[int]]) -> _State:
    n, T = inst.n, inst.T
    q = np.zeros((n + 1, T))
    hold = np.zeros(n + 1)
    short = np.zeros(n + 1)
    for i in range(1, n + 1):
        q[i], hold[i], short[i] = jit_customer(inst, i, sorted(visits[i]))
    day_cost, day_routes = [], []
    for t in range(T):
        loads = {i: q[i, t] for i in range(1, n + 1) if q[i, t] > 1e-9}
        c, r = router(loads)
        day_cost.append(c)
        day_routes.append(r)
    return _State([set(v) for v in visits], q, hold, short, day_cost, day_routes)


def _update_customer(inst, router, st: _State, i: int, days: set[int]) -> _State:
    """New state after changing customer i's visit days (only affected days are re-routed)."""
    visits = [set(v) for v in st.visits]
    visits[i] = set(days)
    q = st.q.copy()
    hold, short = st.hold.copy(), st.short.copy()
    q[i], hold[i], short[i] = jit_customer(inst, i, sorted(days))
    day_cost, day_routes = list(st.day_cost), list(st.day_routes)
    for t in range(inst.T):
        if abs(q[i, t] - st.q[i, t]) > 1e-9:
            loads = {j: q[j, t] for j in range(1, inst.n + 1) if q[j, t] > 1e-9}
            day_cost[t], day_routes[t] = router(loads)
    return _State(visits, q, hold, short, day_cost, day_routes)


def _to_solution(inst: IRPInstance, st: _State, method: str, t0: float, history=None) -> IRPSolution:
    routing = float(sum(st.day_cost))
    holding = float(st.hold.sum())
    return IRPSolution(st.q.copy(), [list(map(list, r)) for r in st.day_routes], routing + holding, routing, holding,
                       method, time.perf_counter() - t0, history=history or [])


# ============================================================ baseline: replenish when needed (OU)


def replenish_when_needed(inst: IRPInstance) -> IRPSolution:
    """Retailer-managed baseline: order up to U_i on the day the site would otherwise stock out."""
    t0 = time.perf_counter()
    router = DayRouter(inst)
    n, T = inst.n, inst.T
    q = np.zeros((n + 1, T))
    for i in range(1, n + 1):
        I = float(inst.I0[i])
        for t in range(T):
            if I < inst.rate[i, t] - 1e-9:
                q[i, t] = min(inst.U[i] - I, inst.Q)
                I += q[i, t]
            I -= inst.rate[i, t]
    return _polish_routes_only(inst, router, q, "RWN (order-up-to, retailer-managed)", t0)


def _polish_routes_only(inst, router, q, method, t0) -> IRPSolution:
    routes, routing = [], 0.0
    for t in range(inst.T):
        loads = {i: q[i, t] for i in range(1, inst.n + 1) if q[i, t] > 1e-9}
        c, r = router(loads)
        routes.append(r)
        routing += c
    holding = 0.0
    for i in range(1, inst.n + 1):
        I = inst.I0[i]
        for t in range(inst.T):
            I = I + q[i, t] - inst.rate[i, t]
            holding += inst.h[i] * max(I, 0.0)
    feasible = all(len(r) <= inst.K for r in routes)
    return IRPSolution(q, routes, routing + holding, routing, holding, method, time.perf_counter() - t0,
                       status="feasible" if feasible else "fleet exceeded")


# ============================================================ LP polish of quantities on fixed routes


def lp_polish(inst: IRPInstance, sol: IRPSolution) -> IRPSolution:
    """Fix the routes; re-optimise every delivery quantity by LP (min holding, ML policy, route
    capacity, no stock-out). Visits that end up delivering nothing are removed and the day re-optimised
    by 2-opt. Never worse than the input."""
    n, T = inst.n, inst.T
    prob = pulp.LpProblem("irp_qty", pulp.LpMinimize)
    visit = {(i, t) for t in range(T) for r in sol.routes[t] for i in r}
    q = {(i, t): pulp.LpVariable(f"q{i}_{t}", 0) for (i, t) in visit}
    I = {(i, t): pulp.LpVariable(f"I{i}_{t}", 0) for i in range(1, n + 1) for t in range(T)}
    prob += pulp.lpSum(float(inst.h[i]) * I[i, t] for i in range(1, n + 1) for t in range(T))
    for i in range(1, n + 1):
        for t in range(T):
            prev = float(inst.I0[i]) if t == 0 else I[i, t - 1]
            qq = q.get((i, t), 0)
            prob += I[i, t] == prev + qq - float(inst.rate[i, t])
            if (i, t) in q:
                prob += prev + qq <= float(inst.U[i])
                prob += q[i, t] >= MIN_DROP
    for t in range(T):
        for r in sol.routes[t]:
            prob += pulp.lpSum(q[i, t] for i in r) <= inst.Q
    prob.solve(pulp.HiGHS(msg=False))
    if pulp.LpStatus[prob.status] != "Optimal":
        return sol
    qa = np.zeros((n + 1, T))
    for (i, t), v in q.items():
        qa[i, t] = max(0.0, v.value() or 0.0)
    qa[qa < MIN_DROP - 1e-6] = 0.0
    D = inst.dist.tolist()
    routes = []
    routing = 0.0
    for t in range(T):
        rr = [_two_opt(D, [i for i in r if qa[i, t] > 0]) for r in sol.routes[t]]
        rr = [r for r in rr if r]
        routes.append(rr)
        routing += sum(inst.cost_km * _route_len(D, r) + inst.fixed_route for r in rr)
    holding = 0.0
    for i in range(1, n + 1):
        lev = inst.I0[i]
        for t in range(T):
            lev = lev + qa[i, t] - inst.rate[i, t]
            holding += inst.h[i] * max(lev, 0.0)
    new = IRPSolution(qa, routes, routing + holding, routing, holding, sol.method, sol.runtime_s, sol.lower_bound,
                      sol.status, sol.history)
    return new if new.cost <= sol.cost + 1e-6 else sol


# ============================================================ ALNS matheuristic


def _insertion_detour(D, routes: list[list[int]], i: int, fixed_route: float, cost_km: float) -> float:
    best = cost_km * (D[0][i] + D[i][0]) + fixed_route
    for r in routes:
        path = [0] + r + [0]
        for a, b in zip(path, path[1:]):
            d = cost_km * (D[a][i] + D[i][b] - D[a][b])
            if d < best:
                best = d
    return best


def _repair_customer(inst, st: _State, i: int, rng, D, greedy: bool) -> set[int]:
    """Add visits to customer i until it no longer runs out, choosing for each stock-out the day
    (between the previous visit and the stock-out day) with the lowest detour + holding increase."""
    days = set(st.visits[i])
    for _ in range(inst.T):
        q, hold, short = jit_customer(inst, i, sorted(days))
        if short < 1e-9:
            break
        # first day with a stock-out under the current schedule
        I, t_out = float(inst.I0[i]), inst.T - 1
        for t in range(inst.T):
            I += q[t] - inst.rate[i, t]
            if I < -1e-9:
                t_out = t
                break
        prev = max([d for d in days if d <= t_out], default=-1)
        cands = [t for t in range(prev + 1, t_out + 1) if t not in days] or [t for t in range(t_out + 1) if t not in days]
        if not cands:
            break
        if greedy:
            best, bt = math.inf, cands[-1]
            for t in cands:
                _, hh, ss = jit_customer(inst, i, sorted(days | {t}))
                c = _insertion_detour(D, st.day_routes[t], i, inst.fixed_route, inst.cost_km) + hh + P_STOCKOUT * ss
                if c < best:
                    best, bt = c, t
        else:
            bt = int(rng.choice(cands))
        days.add(bt)
    return days


def alns(inst: IRPInstance, seed: int = 0, time_limit: float = 20.0, max_iters: int | None = None,
         polish: bool = True) -> IRPSolution:
    """ALNS over visit schedules (destroy = remove visits, repair = cheapest feasible re-insertion),
    simulated-annealing acceptance, adaptive operator weights (Ropke & Pisinger 2006)."""
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    router = DayRouter(inst)
    D = router.D
    n, T = inst.n, inst.T

    # start from the replenish-when-needed schedule (as visit days), repaired by the greedy rule
    base = replenish_when_needed(inst)
    visits = [set()] + [set(np.flatnonzero(base.q[i] > 1e-9).tolist()) for i in range(1, n + 1)]
    cur = _build_state(inst, router, visits)
    for i in range(1, n + 1):
        if cur.short[i] > 1e-9:
            cur = _update_customer(inst, router, cur, i, _repair_customer(inst, cur, i, rng, D, True))
    best = cur
    history = [(time.perf_counter() - t0, best.true_cost())]

    destroy_ops = ["random", "worst", "related", "day", "shift"]
    repair_ops = ["greedy", "random"]
    wd = np.ones(len(destroy_ops))
    wr = np.ones(len(repair_ops))
    sd = np.zeros(len(destroy_ops))
    sr = np.zeros(len(repair_ops))
    nd = np.zeros(len(destroy_ops))
    nr = np.zeros(len(repair_ops))
    temp0 = 0.02 * cur.total(inst.K)
    it = 0
    all_visits = lambda s: [(i, t) for i in range(1, n + 1) for t in s.visits[i]]  # noqa: E731

    while (time.perf_counter() - t0) < time_limit and (max_iters is None or it < max_iters):
        it += 1
        frac = 1.0 - min(1.0, (time.perf_counter() - t0) / time_limit)
        temp = max(1e-3, temp0 * frac)
        di = int(rng.choice(len(destroy_ops), p=wd / wd.sum()))
        ri = int(rng.choice(len(repair_ops), p=wr / wr.sum()))
        vs = all_visits(cur)
        if not vs:
            break
        k = int(rng.integers(1, max(2, min(len(vs), 2 + n // 4)) + 1))
        touched: dict[int, set[int]] = {}
        op = destroy_ops[di]
        if op == "random":
            for idx in rng.choice(len(vs), min(k, len(vs)), replace=False):
                i, t = vs[idx]
                touched.setdefault(i, set(cur.visits[i])).discard(t)
        elif op == "worst":
            gains = []
            for i, t in vs:
                rr = next((r for r in cur.day_routes[t] if i in r), None)
                if rr is None:
                    gains.append((0.0, i, t))
                    continue
                pos = rr.index(i)
                a = rr[pos - 1] if pos > 0 else 0
                b = rr[pos + 1] if pos + 1 < len(rr) else 0
                gains.append((D[a][i] + D[i][b] - D[a][b] + rng.random() * 5.0, i, t))
            gains.sort(reverse=True)
            for _, i, t in gains[:k]:
                touched.setdefault(i, set(cur.visits[i])).discard(t)
        elif op == "related":
            i0, _ = vs[int(rng.integers(len(vs)))]
            near = np.argsort(inst.dist[i0, 1:])[:k] + 1
            t = int(rng.integers(T))
            for i in near:
                touched.setdefault(int(i), set(cur.visits[int(i)])).discard(t)
        elif op == "day":
            t = int(rng.integers(T))
            day_vs = [i for i in range(1, n + 1) if t in cur.visits[i]]
            for i in rng.permutation(day_vs)[:k]:
                touched.setdefault(int(i), set(cur.visits[int(i)])).discard(t)
        else:  # shift one visit of k customers by +-1 day
            for idx in rng.choice(len(vs), min(k, len(vs)), replace=False):
                i, t = vs[idx]
                nt = int(np.clip(t + rng.choice([-1, 1]), 0, T - 1))
                s = touched.setdefault(i, set(cur.visits[i]))
                s.discard(t)
                s.add(nt)
        cand = cur
        for i, days in touched.items():
            cand = _update_customer(inst, router, cand, i, days)
        for i in touched:
            if cand.short[i] > 1e-9:
                cand = _update_customer(inst, router, cand, i,
                                        _repair_customer(inst, cand, i, rng, D, repair_ops[ri] == "greedy"))
        c_new, c_cur = cand.total(inst.K), cur.total(inst.K)
        score = 0.0
        if c_new < best.total(inst.K) - 1e-9 and cand.feasible(inst.K):
            best, cur, score = cand, cand, 33.0
            history.append((time.perf_counter() - t0, best.true_cost()))
        elif c_new < c_cur - 1e-9:
            cur, score = cand, 9.0
        elif rng.random() < math.exp(-(c_new - c_cur) / temp):
            cur, score = cand, 3.0
        sd[di] += score
        sr[ri] += score
        nd[di] += 1
        nr[ri] += 1
        if it % 50 == 0:  # segment end: update weights
            wd = 0.8 * wd + 0.2 * np.where(nd > 0, sd / np.maximum(nd, 1), 0) + 1e-3
            wr = 0.8 * wr + 0.2 * np.where(nr > 0, sr / np.maximum(nr, 1), 0) + 1e-3
            sd[:] = sr[:] = nd[:] = nr[:] = 0
    sol = _to_solution(inst, best, "ALNS matheuristic", t0, history)
    sol.status = f"{it} iterations" + ("" if best.feasible(inst.K) else ", infeasible")
    if polish:
        sol = lp_polish(inst, sol)
        sol.runtime_s = time.perf_counter() - t0
        sol.history = history + [(sol.runtime_s, sol.cost)]
    return sol


# ============================================================ exact MILP


def solve_milp(inst: IRPInstance, time_limit: float = 300.0, msg: bool = False,
               warm: IRPSolution | None = None) -> IRPSolution:
    t0 = time.perf_counter()
    n, T, Q = inst.n, inst.T, inst.Q
    N = range(n + 1)
    C = range(1, n + 1)
    days = range(T)
    prob = pulp.LpProblem("irp", pulp.LpMinimize)
    x = {(i, j, t): pulp.LpVariable(f"x{i}_{j}_{t}", cat="Binary") for i in N for j in N if i != j for t in days}
    f = {(i, j, t): pulp.LpVariable(f"f{i}_{j}_{t}", 0, Q) for i in N for j in C if i != j for t in days}
    y = {(i, t): pulp.LpVariable(f"y{i}_{t}", cat="Binary") for i in C for t in days}
    q = {(i, t): pulp.LpVariable(f"q{i}_{t}", 0) for i in C for t in days}
    I = {(i, t): pulp.LpVariable(f"I{i}_{t}", 0) for i in C for t in days}
    prob += (pulp.lpSum(inst.cost_km * float(inst.dist[i, j]) * v for (i, j, t), v in x.items())
             + pulp.lpSum(inst.fixed_route * x[0, j, t] for j in C for t in days)
             + pulp.lpSum(float(inst.h[i]) * I[i, t] for i in C for t in days))
    for t in days:
        prob += pulp.lpSum(x[0, j, t] for j in C) <= inst.K
        prob += pulp.lpSum(x[0, j, t] for j in C) == pulp.lpSum(x[j, 0, t] for j in C)
        for i in C:
            prob += pulp.lpSum(x[i, j, t] for j in N if j != i) == y[i, t]
            prob += pulp.lpSum(x[j, i, t] for j in N if j != i) == y[i, t]
            # load flow: what arrives at i minus what leaves = delivered at i
            prob += (pulp.lpSum(f[j, i, t] for j in N if j != i)
                     - pulp.lpSum(f[i, j, t] for j in C if j != i)) == q[i, t]
            prev = float(inst.I0[i]) if t == 0 else I[i, t - 1]
            prob += I[i, t] == prev + q[i, t] - float(inst.rate[i, t])
            prob += prev + q[i, t] <= float(inst.U[i])
            prob += q[i, t] <= min(float(inst.U[i]), Q) * y[i, t]
            prob += q[i, t] >= MIN_DROP * y[i, t]  # a stop delivers something (also kills zero-flow subtours)
        for (i, j, tt), v in f.items():
            if tt == t:
                prob += v <= Q * x[i, j, t]
    # symmetric-cost valid inequality: a customer whose stock lasts the horizon is never forced, but a
    # customer that runs out before day t must be visited at least once by then
    for i in C:
        cum = 0.0
        for t in days:
            cum += float(inst.rate[i, t])
            if cum > inst.I0[i] + 1e-9:
                prob += pulp.lpSum(y[i, s] for s in range(t + 1)) >= 1
                break
    if warm is not None:
        _warm_start(inst, warm, x, f, y, q, I)
    prob.solve(pulp.HiGHS(msg=msg, timeLimit=time_limit, warmStart=warm is not None))
    status = pulp.LpStatus[prob.status]
    qa = np.zeros((n + 1, T))
    for (i, t), v in q.items():
        qa[i, t] = max(0.0, v.value() or 0.0)
    routes = []
    for t in days:
        succ = {i: j for (i, j, tt), v in x.items() if tt == t and i != 0 and (v.value() or 0) > 0.5}
        starts = [j for (i, j, tt), v in x.items() if tt == t and i == 0 and (v.value() or 0) > 0.5]
        rr = []
        for s in starts:
            r, v, guard = [], s, 0
            while v != 0 and guard <= n:
                r.append(v)
                v = succ.get(v, 0)
                guard += 1
            rr.append(r)
        routes.append(rr)
    D = inst.dist.tolist()
    routing = sum(inst.cost_km * _route_len(D, r) + inst.fixed_route for rr in routes for r in rr)
    holding = 0.0
    for i in C:
        lev = inst.I0[i]
        for t in days:
            lev = lev + qa[i, t] - inst.rate[i, t]
            holding += inst.h[i] * max(lev, 0.0)
    lb = float("nan")
    try:
        lb = float(prob.solverModel.getInfo().mip_dual_bound)
    except Exception:  # noqa: BLE001
        pass
    sol = IRPSolution(qa, routes, routing + holding, routing, holding, "MILP", time.perf_counter() - t0, lb, status)
    if validate(inst, sol, tol=1e-4):  # time limit without an integer-feasible incumbent
        sol.cost = sol.routing_cost = sol.holding_cost = float("inf")
        sol.status = "no feasible solution"
    elif status == "Optimal" and not np.isfinite(lb):
        sol.lower_bound = sol.cost
    return sol


def _warm_start(inst, sol: IRPSolution, x, f, y, q, I):
    for v in list(x.values()) + list(y.values()):
        v.setInitialValue(0)
    for t, rr in enumerate(sol.routes):
        for r in rr:
            path = [0] + r + [0]
            load = sum(sol.q[i, t] for i in r)
            for a, b in zip(path, path[1:]):
                x[a, b, t].setInitialValue(1)
                if b != 0:
                    f[a, b, t].setInitialValue(load)
                    load -= sol.q[b, t]
            for i in r:
                y[i, t].setInitialValue(1)
    for (i, t), v in q.items():
        v.setInitialValue(float(sol.q[i, t]))
    for i in range(1, inst.n + 1):
        lev = inst.I0[i]
        for t in range(inst.T):
            lev = lev + sol.q[i, t] - inst.rate[i, t]
            I[i, t].setInitialValue(max(0.0, float(lev)))
