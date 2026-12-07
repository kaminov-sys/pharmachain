"""Fast route evaluation shared by all heuristics (cached), plus the solution type.

Scheduling rule: a route departs at the *latest* departure time that keeps every time window
feasible (backward slack pass). Service then starts as early as possible. Because cold-chain
exposure only grows when departing earlier, this minimises exposure for the route and matches
what the exact MILP optimises. Infeasible routes depart at depot opening and accumulate lateness.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from .model import VRPInstance

# Penalties used to guide search through infeasible space (never part of reported costs).
P_OVERLOAD = 50.0  # per litre over capacity
P_LATE = 50.0  # per minute of lateness
P_COMPAT = 5000.0  # per cold customer in a non-refrigerated vehicle
P_FLEET = 5000.0  # per route beyond the available vehicles of a type


@dataclass(frozen=True)
class RouteEval:
    cost: float  # fixed + km + exposure (true objective contribution)
    dist: float
    load: float
    overload: float
    lateness: float
    compat: int
    exposure: float  # cold litre-minutes in transit
    departure: float
    end: float

    @property
    def violation(self) -> float:
        return P_OVERLOAD * self.overload + P_LATE * self.lateness + P_COMPAT * self.compat

    @property
    def penalized(self) -> float:
        return self.cost + self.violation

    @property
    def feasible(self) -> bool:
        return self.overload <= 1e-9 and self.lateness <= 1e-9 and self.compat == 0


EMPTY = RouteEval(0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0, 0.0, 0.0)


class Evaluator:
    """Holds instance data as Python lists (fast scalar access) and a route-evaluation cache."""

    def __init__(self, inst: VRPInstance, cache_size: int = 500_000):
        self.inst = inst
        self.n = inst.n
        self.D = inst.dist.tolist()
        self.T = inst.time.tolist()
        self.q = inst.demand.tolist()
        self.cold = inst.cold.tolist()
        self.a = inst.tw_a.tolist()
        self.b = inst.tw_b.tolist()
        self.s = inst.service.tolist()
        self.vehicles = inst.vehicles
        self.w = inst.exposure_cost
        self.route = lru_cache(maxsize=cache_size)(self._route)

    def _route(self, vt: int, seq: tuple[int, ...]) -> RouteEval:
        if not seq:
            return EMPTY
        V = self.vehicles[vt]
        D, T, a, b, s, cold = self.D, self.T, self.a, self.b, self.s, self.cold
        dist, load, prev = 0.0, 0.0, 0
        compat = 0
        for i in seq:
            dist += D[prev][i]
            load += self.q[i]
            if not V.refrigerated and cold[i] > 0:
                compat += 1
            prev = i
        dist += D[prev][0]

        # forward pass from depot opening: feasibility / lateness
        t, prev, late = a[0], 0, 0.0
        for i in seq:
            t = max(a[i], t + s[prev] + T[prev][i])
            if t > b[i]:
                late += t - b[i]
            prev = i
        end = t + s[prev] + T[prev][0]
        if end > b[0]:
            late += end - b[0]

        dep = a[0]
        if late <= 1e-9:
            # backward pass: latest service starts L_k, then latest feasible departure
            last = seq[-1]
            L = min(b[last], b[0] - s[last] - T[last][0])
            for k in range(len(seq) - 2, -1, -1):
                i, j = seq[k], seq[k + 1]
                L = min(b[i], L - s[i] - T[i][j])
            dep = max(a[0], L - T[0][seq[0]])

        exposure, t, prev = 0.0, dep, 0
        for i in seq:
            t = max(a[i], t + s[prev] + T[prev][i])
            if cold[i] > 0:
                exposure += cold[i] * (t - dep)
            prev = i
        end = t + s[prev] + T[prev][0]
        cost = V.fixed_cost + V.cost_per_km * dist + self.w * exposure
        return RouteEval(cost, dist, load, max(0.0, load - V.capacity_l), late, compat, exposure, dep, end)

    # ------------------------------------------------------------------ solution level

    def fleet_excess(self, routes) -> int:
        used = [0] * len(self.vehicles)
        for vt, seq in routes:
            if seq:
                used[vt] += 1
        return sum(max(0, u - v.count) for u, v in zip(used, self.vehicles))

    def evaluate(self, routes) -> tuple[float, float, bool]:
        """(true cost, penalized cost, feasible) of a list of (vehicle type, sequence)."""
        cost = pen = 0.0
        feasible = True
        for vt, seq in routes:
            if not seq:
                continue
            ev = self.route(vt, tuple(seq))
            cost += ev.cost
            pen += ev.penalized
            feasible &= ev.feasible
        excess = self.fleet_excess(routes)
        pen += P_FLEET * excess
        return cost, pen, feasible and excess == 0


class Solution:
    """A set of routes, each [vehicle type index, [customers...]]."""

    def __init__(self, ev: Evaluator, routes):
        self.ev = ev
        self.routes = [[vt, list(seq)] for vt, seq in routes if seq]
        self._refresh()

    def _refresh(self):
        self.routes = [r for r in self.routes if r[1]]
        self.cost, self.penalized, self.feasible = self.ev.evaluate(self.routes)

    def copy(self) -> "Solution":
        s = Solution.__new__(Solution)
        s.ev = self.ev
        s.routes = [[vt, seq[:]] for vt, seq in self.routes]
        s.cost, s.penalized, s.feasible = self.cost, self.penalized, self.feasible
        return s

    def customers(self) -> list[int]:
        return [c for _, seq in self.routes for c in seq]

    def as_lists(self) -> list[tuple[int, list[int]]]:
        return [(vt, seq[:]) for vt, seq in self.routes]

    def vehicles_used(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for vt, _ in self.routes:
            name = self.ev.vehicles[vt].name
            out[name] = out.get(name, 0) + 1
        return out
