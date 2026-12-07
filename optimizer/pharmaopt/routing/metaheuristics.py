"""Metaheuristics for the HF-VRPTW-CC.

Single-solution: Simulated Annealing (SA), Tabu Search (TS), Variable Neighbourhood Search (VNS),
Iterated Local Search (ILS), Adaptive Large Neighbourhood Search (ALNS).
Population-based: memetic Genetic Algorithm (GA + local search), MAX-MIN Ant System (ACO).

Every method takes the same budget (wall-clock seconds and/or iterations), a seed, and returns a
RunResult with the best solution found (preferring feasible ones) and the convergence history.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

from .construct import best_new_route, insert_all, insertion_heuristic
from .evaluate import Evaluator, Solution
from .localsearch import local_search, neighbor_lists


@dataclass
class RunResult:
    algorithm: str
    solution: Solution
    runtime: float
    iterations: int
    history: list[tuple[float, float]] = field(default_factory=list)  # (seconds, best cost)


class _Tracker:
    """Keeps the best solution (feasible beats infeasible, then lower cost) and the history."""

    def __init__(self, t0: float):
        self.t0 = t0
        self.best: Solution | None = None
        self.history: list[tuple[float, float]] = []

    @staticmethod
    def key(s: Solution) -> tuple[int, float]:
        return (0 if s.feasible else 1, s.cost if s.feasible else s.penalized)

    def offer(self, s: Solution) -> bool:
        if self.best is None or self.key(s) < self.key(self.best):
            self.best = s.copy()
            self.history.append((time.perf_counter() - self.t0, s.cost if s.feasible else math.inf))
            return True
        return False


class _AdaptivePenalty:
    """Adaptive violation weight (Cordeau, Laporte & Mercier 2001): search score = cost + lam * violation.
    lam grows while the current solution is infeasible and shrinks while it is feasible, letting the
    search cross infeasible space; only feasible solutions are recorded as best."""

    def __init__(self, lam: float = 1.0, period: int = 50):
        self.lam, self.period, self.feasible, self.count = lam, period, 0, 0

    def score(self, s: Solution) -> float:
        return s.cost + self.lam * (s.penalized - s.cost)

    def update(self, current_feasible: bool):
        self.count += 1
        self.feasible += int(current_feasible)
        if self.count >= self.period:
            ratio = self.feasible / self.count
            self.lam = min(5.0, self.lam * 1.5) if ratio < 0.5 else max(0.01, self.lam / 1.5)
            self.count = self.feasible = 0


def _routes_copy(routes):
    return [[vt, seq[:]] for vt, seq in routes]


def _random_move(routes, nb, rng: np.random.Generator, n_types: int = 2):
    """One random granular move (relocate / swap / 2-opt* / 2-opt) on a copy of the routes."""
    routes = _routes_copy(routes)
    where = {c: (k, p) for k, (_, seq) in enumerate(routes) for p, c in enumerate(seq)}
    n = len(where)
    i = int(rng.integers(1, n + 1))
    j = nb[i][int(rng.integers(0, len(nb[i])))]
    k1, p1 = where[i]
    k2, p2 = where[j]
    op = int(rng.integers(0, 5))
    if op == 4:  # change the vehicle type of i's route
        routes[k1][0] = int(rng.integers(0, n_types))
        return [r for r in routes if r[1]]
    if op == 0:  # relocate i next to j
        routes[k1][1].pop(p1)
        q = routes[k2][1].index(j) + int(rng.integers(0, 2))
        routes[k2][1].insert(q, i)
    elif op == 1:  # swap
        routes[k1][1][p1], routes[k2][1][p2] = j, i
    elif op == 2 and k1 != k2:  # 2-opt*
        s1, s2 = routes[k1][1], routes[k2][1]
        routes[k1][1], routes[k2][1] = s1[:p1 + 1] + s2[p2 + 1:], s2[:p2 + 1] + s1[p1 + 1:]
    else:  # 2-opt within route (or relocate fallback across routes)
        if k1 == k2:
            a, b = sorted((p1, p2))
            seq = routes[k1][1]
            routes[k1][1] = seq[:a + 1] + seq[a + 1:b + 1][::-1] + seq[b + 1:]
        else:
            routes[k1][1].pop(p1)
            routes[k2][1].insert(p2, i)
    return [r for r in routes if r[1]]


def _done(t0: float, time_limit: float | None, it: int, max_iters: int | None) -> bool:
    return (time_limit is not None and time.perf_counter() - t0 >= time_limit) or (
        max_iters is not None and it >= max_iters
    )


def _initial(ev: Evaluator) -> Solution:
    return insertion_heuristic(ev)


# ====================================================================== SA


def simulated_annealing(ev: Evaluator, seed: int = 0, time_limit: float | None = 10.0, max_iters: int | None = None,
                        init: Solution | None = None, final_ls: bool = True) -> RunResult:
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    nb = neighbor_lists(ev)
    cur = init.copy() if init else _initial(ev)
    cur = local_search(cur, nb)
    tr = _Tracker(t0)
    tr.offer(cur)
    T0 = 0.01 * max(cur.penalized, 1.0) / math.log(2)  # accept a 1% worsening with probability 0.5
    pen = _AdaptivePenalty()
    Tend = 1e-3 * T0
    horizon = max_iters or 200_000
    it = 0
    while not _done(t0, time_limit, it, max_iters):
        frac = it / horizon if max_iters else (time.perf_counter() - t0) / time_limit
        T = T0 * (Tend / T0) ** min(1.0, frac)
        cand = Solution(ev, _random_move(cur.routes, nb, rng, len(ev.vehicles)))
        d = pen.score(cand) - pen.score(cur)
        if d < 0 or rng.random() < math.exp(-d / max(T, 1e-12)):
            cur = cand
            tr.offer(cur)
        pen.update(cur.feasible)
        it += 1
        if tr.history and it % 2000 == 0 and time.perf_counter() - t0 - tr.history[-1][0] > 0.25 * (time_limit or 1):
            cur = local_search(tr.best, nb)  # restart from the best known after stagnation
    if final_ls:
        tr.offer(local_search(tr.best, nb))
    return RunResult("SA", tr.best, time.perf_counter() - t0, it, tr.history)


# ====================================================================== Tabu search


def _granular_moves(routes, nb):
    """All granular relocate (next to a neighbour, both sides) and swap (with a neighbour) moves.
    Yields (moved customers, list of (route index, new sequence)) without copying unaffected routes."""
    where = {c: (k, p) for k, (_, seq) in enumerate(routes) for p, c in enumerate(seq)}
    for i, (k1, p1) in where.items():
        for j in nb[i]:
            k2, p2 = where[j]
            # relocate i before/after j
            for after in (0, 1):
                if k1 == k2:
                    s = routes[k1][1][:]
                    s.pop(p1)
                    s.insert(s.index(j) + after, i)
                    if s != routes[k1][1]:
                        yield (i,), [(k1, s)]
                else:
                    s1 = routes[k1][1][:]
                    s1.pop(p1)
                    s2 = routes[k2][1][:]
                    s2.insert(p2 + after, i)
                    yield (i,), [(k1, s1), (k2, s2)]
            # 2-opt*: exchange the tails after i and after j
            if k1 != k2:
                s1, s2 = routes[k1][1], routes[k2][1]
                yield (i, j), [(k1, s1[:p1 + 1] + s2[p2 + 1:]), (k2, s2[:p2 + 1] + s1[p1 + 1:])]
            # swap i and j
            if j > i:
                if k1 == k2:
                    s = routes[k1][1][:]
                    s[p1], s[p2] = s[p2], s[p1]
                    yield (i, j), [(k1, s)]
                else:
                    s1, s2 = routes[k1][1][:], routes[k2][1][:]
                    s1[p1], s2[p2] = j, i
                    yield (i, j), [(k1, s1), (k2, s2)]


def tabu_search(ev: Evaluator, seed: int = 0, time_limit: float | None = 10.0, max_iters: int | None = None,
                init: Solution | None = None) -> RunResult:
    """Granular tabu search (Toth & Vigo 2003 style): every iteration evaluates the full granular
    relocate/swap neighbourhood and applies the best admissible move, even if worsening. Moved
    customers are tabu for a random tenure; aspiration admits tabu moves that give a new best.
    Periodic VND intensification on the current solution."""
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    nb = neighbor_lists(ev)
    cur = init.copy() if init else local_search(_initial(ev), nb)
    tr = _Tracker(t0)
    tr.offer(cur)
    tabu_until: dict[int, int] = {}
    pen = _AdaptivePenalty(period=10)

    def sc(r):
        return r.cost + pen.lam * r.violation

    it = 0
    while not _done(t0, time_limit, it, max_iters):
        base = {k: sc(ev.route(vt, tuple(seq))) for k, (vt, seq) in enumerate(cur.routes)}
        best = None
        for moved, changes in _granular_moves(cur.routes, nb):
            evs = [(k, ev.route(cur.routes[k][0], tuple(s))) for k, s in changes]
            delta = sum(sc(r) - base[k] for k, r in evs)
            is_tabu = any(tabu_until.get(c, -1) > it for c in moved)
            if is_tabu:
                # aspiration: allowed only if it yields a feasible solution better than the best known
                if not all(r.feasible for _, r in evs) or not tr.best.feasible:
                    continue
                new_cost = cur.cost + sum(r.cost - ev.route(cur.routes[k][0], tuple(cur.routes[k][1])).cost for k, r in evs)
                if new_cost >= tr.best.cost - 1e-9:
                    continue
            delta += 1e-9 * rng.random()  # random tie-breaking
            if best is None or delta < best[0]:
                best = (delta, moved, changes)
        for k, (vt, seq) in enumerate(cur.routes):  # fleet-mix moves
            for t in range(len(ev.vehicles)):
                if t == vt:
                    continue
                r = ev.route(t, tuple(seq))
                delta = sc(r) - base[k]
                if best is None or delta < best[0]:
                    best = (delta, tuple(seq[:1]), [(k, seq, t)])
        if best is not None:
            _, moved, changes = best
            routes = [[vt, seq[:]] for vt, seq in cur.routes]
            for ch in changes:
                if len(ch) == 3:
                    routes[ch[0]][0] = ch[2]
                else:
                    routes[ch[0]][1] = ch[1]
            cur = Solution(ev, routes)
            tenure = int(rng.integers(max(5, ev.n // 4), max(10, ev.n // 2) + 5))
            for c in moved:
                tabu_until[c] = it + tenure
            tr.offer(cur)
        pen.update(cur.feasible)
        if it % 25 == 24:  # intensification
            cand = local_search(cur, nb, max_moves=200)
            tr.offer(cand)
        if it % 100 == 99 and tr.history and time.perf_counter() - t0 - tr.history[-1][0] > 0.25 * (time_limit or 1):
            cur = tr.best.copy()  # restart from the best known after stagnation
        it += 1
    return RunResult("Tabu", tr.best, time.perf_counter() - t0, it, tr.history)


# ====================================================================== VNS and ILS


def _shake(routes, k: int, rng: np.random.Generator, n_types: int = 1):
    """k random relocations to random positions; a relocation may open a new route with a random
    vehicle type (so the fleet mix itself is perturbed)."""
    routes = _routes_copy(routes)
    for _ in range(k):
        r1 = int(rng.integers(0, len(routes)))
        if not routes[r1][1]:
            continue
        c = routes[r1][1].pop(int(rng.integers(0, len(routes[r1][1]))))
        r2 = int(rng.integers(0, len(routes) + 1))
        if r2 == len(routes):
            routes.append([int(rng.integers(0, n_types)), [c]])
        else:
            routes[r2][1].insert(int(rng.integers(0, len(routes[r2][1]) + 1)), c)
    return [r for r in routes if r[1]]


def vns(ev: Evaluator, seed: int = 0, time_limit: float | None = 10.0, max_iters: int | None = None,
        init: Solution | None = None, k_max: int = 6) -> RunResult:
    """General VNS: shaking in N_k (k random relocations) + VND descent; restart k at 1 on improvement."""
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    nb = neighbor_lists(ev)
    cur = local_search(init.copy() if init else _initial(ev), nb)
    tr = _Tracker(t0)
    tr.offer(cur)
    it, k = 0, 1
    while not _done(t0, time_limit, it, max_iters):
        cand = local_search(Solution(ev, _shake(cur.routes, k, rng, len(ev.vehicles))), nb)
        if cand.penalized < cur.penalized - 1e-9:
            cur, k = cand, 1
            tr.offer(cur)
        else:
            k = k + 1 if k < k_max else 1
        it += 1
    return RunResult("VNS", tr.best, time.perf_counter() - t0, it, tr.history)


def _ruin_recreate(ev: Evaluator, routes, frac: float, rng: np.random.Generator):
    custs = [c for _, seq in routes for c in seq]
    m = max(2, int(frac * len(custs)))
    removed = set(rng.choice(custs, size=min(m, len(custs)), replace=False).tolist())
    kept = [[vt, [c for c in seq if c not in removed]] for vt, seq in routes]
    kept = [r for r in kept if r[1]]
    return insert_all(ev, kept, rng.permutation(sorted(removed)).tolist())


def ils(ev: Evaluator, seed: int = 0, time_limit: float | None = 10.0, max_iters: int | None = None,
        init: Solution | None = None, threshold: float = 0.01) -> RunResult:
    """Iterated local search: ruin-and-recreate perturbation (10-20%), descent, threshold acceptance."""
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    nb = neighbor_lists(ev)
    cur = local_search(init.copy() if init else _initial(ev), nb)
    tr = _Tracker(t0)
    tr.offer(cur)
    it = 0
    while not _done(t0, time_limit, it, max_iters):
        frac = float(rng.uniform(0.1, 0.2))
        cand = local_search(Solution(ev, _ruin_recreate(ev, cur.routes, frac, rng)), nb)
        if cand.penalized < cur.penalized * (1 + threshold):
            cur = cand
            tr.offer(cur)
        it += 1
    return RunResult("ILS", tr.best, time.perf_counter() - t0, it, tr.history)


# ====================================================================== ALNS


def _destroy_random(ev, routes, m, rng):
    custs = [c for _, seq in routes for c in seq]
    return set(rng.choice(custs, size=min(m, len(custs)), replace=False).tolist())


def _destroy_worst(ev, routes, m, rng):
    """Remove customers with the largest cost saving when removed (randomized, p=3)."""
    savings = []
    for vt, seq in routes:
        base = ev.route(vt, tuple(seq)).penalized
        for p, c in enumerate(seq):
            savings.append((base - ev.route(vt, tuple(seq[:p] + seq[p + 1:])).penalized, c))
    savings.sort(reverse=True)
    removed = set()
    while len(removed) < min(m, len(savings)):
        idx = int(len(savings) * rng.random() ** 3)
        removed.add(savings[idx][1])
    return removed


def _destroy_related(ev, routes, m, rng):
    """Shaw removal: distance + time-window + cold-chain similarity to a random seed."""
    custs = [c for _, seq in routes for c in seq]
    seed = custs[int(rng.integers(0, len(custs)))]
    dmax = max(max(row) for row in ev.D) or 1.0
    twmax = max(ev.b) or 1.0

    def rel(j):
        return ev.D[seed][j] / dmax + abs(ev.a[seed] - ev.a[j]) / twmax + (0.0 if (ev.cold[seed] > 0) == (ev.cold[j] > 0) else 0.5)

    order = sorted(custs, key=rel)
    return set(order[:min(m, len(order))])


def _destroy_route(ev, routes, m, rng):
    """Remove the whole smallest route (helps reduce the fleet)."""
    smallest = min(routes, key=lambda r: len(r[1]))
    return set(smallest[1])


def alns(ev: Evaluator, seed: int = 0, time_limit: float | None = 10.0, max_iters: int | None = None,
         init: Solution | None = None, segment: int = 50) -> RunResult:
    """ALNS (Ropke & Pisinger 2006): 4 destroy x 2 repair operators, adaptive weights per segment,
    simulated-annealing acceptance, local search on new global bests."""
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    nb = neighbor_lists(ev)
    destroys = [_destroy_random, _destroy_worst, _destroy_related, _destroy_route]
    repairs = [1, 2]  # greedy, regret-2
    wd, wr = np.ones(len(destroys)), np.ones(len(repairs))
    sd, sr = np.zeros(len(destroys)), np.zeros(len(repairs))
    nd, nr = np.zeros(len(destroys)), np.zeros(len(repairs))
    cur = local_search(init.copy() if init else _initial(ev), nb)
    tr = _Tracker(t0)
    tr.offer(cur)
    T = 0.03 * cur.penalized / math.log(2)
    it = 0
    while not _done(t0, time_limit, it, max_iters):
        di = int(rng.choice(len(destroys), p=wd / wd.sum()))
        ri = int(rng.choice(len(repairs), p=wr / wr.sum()))
        m = int(rng.integers(2, max(3, int(0.25 * ev.n)) + 1))
        removed = destroys[di](ev, cur.routes, m, rng)
        kept = [[vt, [c for c in seq if c not in removed]] for vt, seq in cur.routes]
        kept = [r for r in kept if r[1]]
        cand = Solution(ev, insert_all(ev, kept, rng.permutation(sorted(removed)).tolist(), regret=repairs[ri]))
        score = 0.0
        if _Tracker.key(cand) < _Tracker.key(tr.best):
            cand = local_search(cand, nb)
            tr.offer(cand)
            score = 33.0
        d = cand.penalized - cur.penalized
        if d < -1e-9:
            cur, score = cand, max(score, 9.0)
        elif rng.random() < math.exp(-d / max(T, 1e-12)):
            cur, score = cand, max(score, 3.0)
        sd[di] += score
        sr[ri] += score
        nd[di] += 1
        nr[ri] += 1
        T *= 0.9995
        it += 1
        if it % segment == 0:
            for w, s, n in ((wd, sd, nd), (wr, sr, nr)):
                mask = n > 0
                w[mask] = 0.8 * w[mask] + 0.2 * (s[mask] / n[mask] + 0.1)
                s[:] = 0
                n[:] = 0
    return RunResult("ALNS", tr.best, time.perf_counter() - t0, it, tr.history)


# ====================================================================== memetic GA


def _giant_tour(sol: Solution) -> list[int]:
    return [c for _, seq in sol.routes for c in seq]


def _order_crossover(p1: list[int], p2: list[int], rng: np.random.Generator) -> list[int]:
    n = len(p1)
    a, b = sorted(rng.choice(n, size=2, replace=False).tolist())
    child = [None] * n
    child[a:b + 1] = p1[a:b + 1]
    fill = [c for c in p2 if c not in set(p1[a:b + 1])]
    k = 0
    for i in range(n):
        if child[i] is None:
            child[i] = fill[k]
            k += 1
    return child


def genetic(ev: Evaluator, seed: int = 0, time_limit: float | None = 10.0, max_iters: int | None = None,
            pop_size: int = 16, ls_moves: int = 300) -> RunResult:
    """Steady-state memetic GA: giant-tour chromosomes, order crossover (OX), swap mutation,
    decoding by sequential cheapest insertion, light local search on offspring, binary tournaments,
    replace-worst with duplicate (cost) control."""
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    nb = neighbor_lists(ev)
    tr = _Tracker(t0)

    def decode(order):
        sol = Solution(ev, insert_all(ev, [], order))
        return local_search(sol, nb, max_moves=ls_moves)

    pop = [local_search(insertion_heuristic(ev), nb)]
    while len(pop) < pop_size and not _done(t0, time_limit, 0, None):
        pop.append(decode(rng.permutation(np.arange(1, ev.n + 1)).tolist()))
    for s in pop:
        tr.offer(s)
    it = 0
    while not _done(t0, time_limit, it, max_iters):
        def tournament():
            i, j = rng.choice(len(pop), size=2, replace=False)
            return pop[i] if pop[i].penalized < pop[j].penalized else pop[j]

        child_order = _order_crossover(_giant_tour(tournament()), _giant_tour(tournament()), rng)
        if rng.random() < 0.3:
            i, j = rng.choice(len(child_order), size=2, replace=False)
            child_order[i], child_order[j] = child_order[j], child_order[i]
        child = decode(child_order)
        tr.offer(child)
        worst = max(range(len(pop)), key=lambda k: pop[k].penalized)
        if child.penalized < pop[worst].penalized and all(abs(child.penalized - p.penalized) > 1e-6 for p in pop):
            pop[worst] = child
        it += 1
    return RunResult("GA", tr.best, time.perf_counter() - t0, it, tr.history)


# ====================================================================== ACO (MAX-MIN Ant System)


def aco(ev: Evaluator, seed: int = 0, time_limit: float | None = 10.0, max_iters: int | None = None,
        ants: int = 10, alpha: float = 1.0, beta: float = 3.0, rho: float = 0.1) -> RunResult:
    """MMAS: ants build routes customer by customer among feasible candidates with probability
    ~ tau^alpha * eta^beta (eta = 1 / (distance + waiting)); the iteration-best ant (after local
    search) deposits pheromone; trails are bounded in [tau_min, tau_max]."""
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    nb = neighbor_lists(ev)
    n = ev.n
    tr = _Tracker(t0)
    init = local_search(insertion_heuristic(ev), nb)
    tr.offer(init)
    tau_max = 1.0 / (rho * init.cost)
    tau_min = tau_max / (2.0 * n)
    tau = np.full((n + 1, n + 1), tau_max)
    D = np.asarray(ev.D)
    it = 0
    while not _done(t0, time_limit, it, max_iters):
        it_best = None
        for _ in range(ants):
            left = set(range(1, n + 1))
            routes = []
            while left:
                # choose a seed customer with pheromone from the depot
                cand = list(left)
                w = tau[0, cand] ** alpha * (1.0 / (D[0, cand] + 1.0)) ** beta
                first = cand[int(rng.choice(len(cand), p=w / w.sum()))]
                _, vt = best_new_route(ev, first, routes)
                seq = [first]
                left.remove(first)
                while True:
                    last = seq[-1]
                    feas = [j for j in left if ev.route(vt, tuple(seq + [j])).feasible]
                    if not feas:
                        break
                    eta = np.array([1.0 / (D[last, j] + max(0.0, ev.a[j] - ev.b[last]) * 0.1 + 1.0) for j in feas])
                    w = tau[last, feas] ** alpha * eta**beta
                    nxt = feas[int(rng.choice(len(feas), p=w / w.sum()))]
                    seq.append(nxt)
                    left.remove(nxt)
                routes.append([vt, seq])
            sol = Solution(ev, routes)
            if it_best is None or _Tracker.key(sol) < _Tracker.key(it_best):
                it_best = sol
        it_best = local_search(it_best, nb, max_moves=500)
        tr.offer(it_best)
        best = tr.best
        tau *= 1.0 - rho
        deposit = 1.0 / max(best.cost, 1.0)
        for _, seq in best.routes:
            path = [0] + seq + [0]
            for i, j in zip(path[:-1], path[1:]):
                tau[i, j] += deposit
        tau_max = 1.0 / (rho * max(best.cost, 1.0))
        tau_min = tau_max / (2.0 * n)
        np.clip(tau, tau_min, tau_max, out=tau)
        it += 1
    return RunResult("ACO", tr.best, time.perf_counter() - t0, it, tr.history)


ALGORITHMS = {
    "SA": simulated_annealing,
    "Tabu": tabu_search,
    "VNS": vns,
    "ILS": ils,
    "ALNS": alns,
    "GA": genetic,
    "ACO": aco,
}
