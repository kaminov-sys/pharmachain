"""Construction heuristics and the shared insertion machinery.

- `best_insertion`: cheapest feasible position for one customer across routes, including a
  vehicle upgrade (ambient -> refrigerated) when a cold-chain customer is inserted.
- `insertion_heuristic`: Solomon-style sequential insertion (most urgent / cold first).
- `savings`: heterogeneous Clarke-Wright (merge if some available vehicle type can serve it).
- `nearest_neighbor`: route-by-route nearest feasible customer.
"""

from __future__ import annotations

import math

import numpy as np

from .evaluate import Evaluator, Solution


def _types_in_use(routes) -> dict[int, int]:
    used: dict[int, int] = {}
    for vt, seq in routes:
        if seq:
            used[vt] = used.get(vt, 0) + 1
    return used


def best_new_route(ev: Evaluator, cust: int, routes) -> tuple[float, int]:
    """Cheapest vehicle type for a new single-customer route, preferring types still available."""
    used = _types_in_use(routes)
    best = (math.inf, -1)
    fallback = (math.inf, -1)
    for vt, V in enumerate(ev.vehicles):
        r = ev.route(vt, (cust,))
        if not r.feasible:
            continue
        if used.get(vt, 0) < V.count:
            best = min(best, (r.cost, vt))
        fallback = min(fallback, (r.penalized, vt))
    if best[1] >= 0:
        return best
    if fallback[1] >= 0:
        return fallback[0] + 5000.0, fallback[1]
    # nothing is feasible alone (e.g. window unreachable): cheapest penalized
    vals = [(ev.route(vt, (cust,)).penalized, vt) for vt in range(len(ev.vehicles))]
    return min(vals)


def best_insertion(ev: Evaluator, routes, cust: int, feasible_only: bool = True, only: int | None = None):
    """Return (delta penalized cost, route index, position, vehicle type) of the cheapest insertion
    into an existing route, or None if no (feasible) position exists."""
    used = _types_in_use(routes)
    best = None
    for k, (vt, seq) in enumerate(routes):
        if only is not None and k != only:
            continue
        old = ev.route(vt, tuple(seq))
        type_options = [vt]
        if ev.cold[cust] > 0 and not ev.vehicles[vt].refrigerated:
            # upgrade the route to a refrigerated vehicle if one is still free
            type_options = [t for t, V in enumerate(ev.vehicles) if V.refrigerated and used.get(t, 0) < V.count]
        for t in type_options:
            for p in range(len(seq) + 1):
                new_seq = tuple(seq[:p]) + (cust,) + tuple(seq[p:])
                r = ev.route(t, new_seq)
                if feasible_only and not r.feasible:
                    continue
                delta = r.penalized - old.penalized
                if best is None or delta < best[0]:
                    best = (delta, k, p, t)
    return best


def insert_all(ev: Evaluator, routes, customers, rng=None, regret: int = 1):
    """Insert customers one by one. regret=1: greedy (cheapest first in given order);
    regret>=2: regret-k (insert the customer whose best and k-th best options differ most)."""
    routes = [[vt, seq[:]] for vt, seq in routes]
    pending = list(customers)
    while pending:
        if regret <= 1:
            cust = pending.pop(0)
            ins = best_insertion(ev, routes, cust)
            new_cost, new_vt = best_new_route(ev, cust, routes)
            if ins is None or new_cost < ins[0]:
                routes.append([new_vt, [cust]])
            else:
                _, k, p, t = ins
                routes[k][0] = t
                routes[k][1].insert(p, cust)
            continue
        # regret-k
        best_choice, best_regret = None, -math.inf
        for cust in pending:
            options = []
            for k in range(len(routes)):
                ins = best_insertion(ev, routes, cust, only=k)
                if ins is not None:
                    options.append(ins)
            new_cost, new_vt = best_new_route(ev, cust, routes)
            options.append((new_cost, -1, 0, new_vt))
            options.sort(key=lambda o: o[0])
            kth = options[min(regret, len(options)) - 1][0]
            reg = kth - options[0][0]
            if reg > best_regret or (reg == best_regret and best_choice and options[0][0] < best_choice[1][0]):
                best_regret, best_choice = reg, (cust, options[0])
        cust, (delta, k, p, t) = best_choice
        pending.remove(cust)
        if k < 0:
            routes.append([t, [cust]])
        else:
            routes[k][0] = t
            routes[k][1].insert(p, cust)
    return routes


def insertion_heuristic(ev: Evaluator, order: str = "urgency", rng: np.random.Generator | None = None) -> Solution:
    """Sequential insertion. 'urgency': cold-chain first, then earliest deadline; 'random' for restarts."""
    custs = list(range(1, ev.n + 1))
    if order == "random":
        rng = rng or np.random.default_rng(0)
        custs = rng.permutation(custs).tolist()
    else:
        custs.sort(key=lambda i: (0 if ev.cold[i] > 0 else 1, ev.b[i], -ev.D[0][i]))
    return Solution(ev, insert_all(ev, [], custs))


def savings(ev: Evaluator) -> Solution:
    """Heterogeneous Clarke-Wright: merge route ends while a vehicle type can feasibly serve the merge."""
    n = ev.n
    D = ev.D
    route_of = {i: i for i in range(1, n + 1)}
    routes: dict[int, list] = {}
    for i in range(1, n + 1):
        _, vt = best_new_route(ev, i, [])
        routes[i] = [vt, [i]]
    pairs = sorted(
        ((D[0][i] + D[0][j] - D[i][j], i, j) for i in range(1, n + 1) for j in range(i + 1, n + 1)),
        reverse=True,
    )
    for sav, i, j in pairs:
        if sav <= 0:
            break
        ri, rj = route_of[i], route_of[j]
        if ri == rj:
            continue
        a, b = routes[ri][1], routes[rj][1]
        cands = []
        if a[-1] == i and b[0] == j:
            cands.append(a + b)
        if b[-1] == j and a[0] == i:
            cands.append(b + a)
        if a[0] == i and b[0] == j:
            cands.append(a[::-1] + b)
        if a[-1] == i and b[-1] == j:
            cands.append(a + b[::-1])
        best = None
        old = ev.route(routes[ri][0], tuple(a)).cost + ev.route(routes[rj][0], tuple(b)).cost
        for merged in cands:
            for vt in range(len(ev.vehicles)):
                r = ev.route(vt, tuple(merged))
                if r.feasible and (best is None or r.cost < best[0]):
                    best = (r.cost, vt, merged)
        if best is None or best[0] >= old:
            continue
        routes[ri] = [best[1], best[2]]
        del routes[rj]
        for v in best[2]:
            route_of[v] = ri
    return Solution(ev, list(routes.values()))


def nearest_neighbor(ev: Evaluator) -> Solution:
    """Build routes one at a time, always visiting the nearest customer that keeps the route feasible."""
    left = set(range(1, ev.n + 1))
    routes = []
    while left:
        seed = min(left, key=lambda i: (0 if ev.cold[i] > 0 else 1, ev.b[i]))
        _, vt = best_new_route(ev, seed, routes)
        seq = [seed]
        left.remove(seed)
        while True:
            last = seq[-1]
            cand = sorted(left, key=lambda j: ev.D[last][j])
            nxt = next((j for j in cand if ev.route(vt, tuple(seq + [j])).feasible), None)
            if nxt is None:
                break
            seq.append(nxt)
            left.remove(nxt)
        routes.append([vt, seq])
    return Solution(ev, routes)
