"""Dynamic (uncapacitated, single-item) lot sizing with time-varying demand.

Exact: Wagner-Whitin dynamic program. Heuristics: Silver-Meal, Least Unit Cost (LUC),
Part-Period Balancing (PPB), Periodic Order Quantity (POQ) and Lot-for-Lot (L4L).
A plan is a list q[t] of quantities received at the start of period t. Holding cost is charged
on end-of-period inventory.
"""

from __future__ import annotations

import math

import numpy as np


def plan_cost(demand, plan, setup: float, holding: float) -> float:
    """Setup cost per positive order + holding on end-of-period inventory; requires no shortage."""
    inv, cost = 0.0, 0.0
    for d, q in zip(demand, plan):
        if q > 0:
            cost += setup
        inv += q - d
        if inv < -1e-9:
            raise ValueError("plan causes a shortage")
        cost += holding * inv
    return cost


def _plan_from_cuts(demand, starts: list[int]) -> list[float]:
    """Order in each start period the demand up to the next start."""
    n = len(demand)
    plan = [0.0] * n
    bounds = starts + [n]
    for a, b in zip(bounds[:-1], bounds[1:]):
        plan[a] = float(sum(demand[a:b]))
    return plan


def wagner_whitin(demand, setup: float, holding: float) -> tuple[list[float], float]:
    """Optimal plan by the Wagner-Whitin DP: F(t) = min_j F(j) + S + holding of d[j..t-1] stored from j."""
    d = [float(x) for x in demand]
    n = len(d)
    F = [0.0] + [math.inf] * n
    prev = [0] * (n + 1)
    for t in range(1, n + 1):
        for j in range(t):  # last order placed in period j covers periods j..t-1
            h = sum(holding * (k - j) * d[k] for k in range(j, t))
            c = F[j] + (setup if any(x > 0 for x in d[j:t]) else 0.0) + h
            if c < F[t] - 1e-12:
                F[t], prev[t] = c, j
    starts, t = [], n
    while t > 0:
        j = prev[t]
        if any(x > 0 for x in d[j:t]):
            starts.append(j)
        t = j
    starts.reverse()
    plan = _plan_from_cuts(d, starts) if starts else [0.0] * n
    return plan, plan_cost(d, plan, setup, holding)


def _greedy(demand, setup: float, holding: float, stop) -> list[float]:
    d = [float(x) for x in demand]
    n = len(d)
    starts, t = [], 0
    while t < n:
        if d[t] == 0:
            t += 1
            continue
        starts.append(t)
        k = t + 1
        while k < n and not stop(d, t, k, setup, holding):
            k += 1
        t = k
    return _plan_from_cuts(d, starts) if starts else [0.0] * n


def silver_meal(demand, setup: float, holding: float) -> tuple[list[float], float]:
    """Extend the lot while the average cost per period decreases."""

    def avg(d, t, k, S, h):  # cost per period of covering t..k-1
        return (S + sum(h * (i - t) * d[i] for i in range(t, k))) / (k - t)

    def stop(d, t, k, S, h):
        return avg(d, t, k + 1, S, h) > avg(d, t, k, S, h)

    plan = _greedy(demand, setup, holding, stop)
    return plan, plan_cost(demand, plan, setup, holding)


def least_unit_cost(demand, setup: float, holding: float) -> tuple[list[float], float]:
    """Extend the lot while the cost per unit decreases."""

    def unit(d, t, k, S, h):
        units = sum(d[t:k])
        return (S + sum(h * (i - t) * d[i] for i in range(t, k))) / units if units > 0 else math.inf

    def stop(d, t, k, S, h):
        return unit(d, t, k + 1, S, h) > unit(d, t, k, S, h)

    plan = _greedy(demand, setup, holding, stop)
    return plan, plan_cost(demand, plan, setup, holding)


def part_period_balancing(demand, setup: float, holding: float) -> tuple[list[float], float]:
    """Extend the lot while accumulated holding cost stays below the setup cost (EPP = S/h)."""

    def stop(d, t, k, S, h):
        return sum(h * (i - t) * d[i] for i in range(t, k + 1)) > S

    plan = _greedy(demand, setup, holding, stop)
    return plan, plan_cost(demand, plan, setup, holding)


def periodic_order_quantity(demand, setup: float, holding: float) -> tuple[list[float], float]:
    """Order every T periods, T = round(EOQ / mean demand)."""
    d = np.asarray(demand, dtype=float)
    mean = d.mean() if len(d) else 0.0
    if mean <= 0:
        return [0.0] * len(d), 0.0
    T = max(1, int(round(math.sqrt(2 * setup / (holding * mean)))))
    starts = [t for t in range(0, len(d), T) if d[t:t + T].sum() > 0]
    plan = _plan_from_cuts(list(d), starts)
    return plan, plan_cost(list(d), plan, setup, holding)


def lot_for_lot(demand, setup: float, holding: float) -> tuple[list[float], float]:
    plan = [float(x) for x in demand]
    return plan, plan_cost(demand, plan, setup, holding)


ALL_METHODS = {
    "Wagner-Whitin": wagner_whitin,
    "Silver-Meal": silver_meal,
    "Least Unit Cost": least_unit_cost,
    "Part-Period Balancing": part_period_balancing,
    "POQ": periodic_order_quantity,
    "Lot-for-Lot": lot_for_lot,
}
