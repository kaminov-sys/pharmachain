"""Lateral transshipment of near-expiry stock (the report's "inter-hospital exchange", made systematic).

For one product, each site i holds a lot expiring in r_i days and is expected to consume
rate_i * r_i units before it expires. Surplus that will expire unused can be moved to sites that
would consume it in time. MILP (HiGHS):

    min  sum_ij (c_unit_ij x_ij + f_ij z_ij)  +  waste_cost * sum_i w_i
    s.t. sum_j x_ij + w_i = surplus_i            (surplus is moved or wasted)
         sum_i x_ij <= capacity_j                (receiver can still consume it before expiry)
         x_ij <= surplus_i z_ij,  x_ij >= min_qty z_ij   (fixed cost + minimum shipment)
         x, w >= 0, z binary

Movement is only allowed between sites licensed for the product's storage class (checked on-chain
again at delivery).
"""

from __future__ import annotations

from dataclasses import dataclass

import pulp


@dataclass(frozen=True)
class SiteStock:
    site: int  # network site index
    on_hand: float  # units of the near-expiry lot
    days_to_expiry: float
    daily_rate: float  # forecast consumption
    other_stock: float = 0.0  # fresher stock of the same product the site will use after this lot


@dataclass
class TransshipmentPlan:
    moves: list[tuple[int, int, float]]  # (from site, to site, units)
    waste_before: float
    waste_after: float
    transport_cost: float
    objective: float
    status: str


def surplus_and_capacity(s: SiteStock, horizon_days: float) -> tuple[float, float]:
    """Units of this lot that will expire unused, and spare consumption capacity before `horizon_days`."""
    usable = s.daily_rate * s.days_to_expiry
    surplus = max(0.0, s.on_hand - usable)
    capacity = max(0.0, s.daily_rate * horizon_days - s.on_hand - s.other_stock)
    return surplus, capacity


def plan_transshipment(
    stocks: list[SiteStock],
    dist_km,  # matrix indexed by site
    unit_value: float,
    cost_per_unit_km: float = 0.002,
    fixed_cost_per_move: float = 150.0,
    min_qty: float = 10.0,
    allowed=None,  # optional set of allowed (i, j) pairs
    time_limit: float = 30.0,
) -> TransshipmentPlan:
    """Optimal moves for one product's near-expiry lots. Receivers must be able to use the units
    before the lot's own expiry (their capacity is computed on the sender's remaining shelf life)."""
    data = {s.site: s for s in stocks}
    surplus = {s.site: surplus_and_capacity(s, s.days_to_expiry)[0] for s in stocks}
    senders = [i for i in data if surplus[i] > 1e-9]
    receivers = list(data)
    waste_before = sum(surplus.values())
    if not senders:
        return TransshipmentPlan([], 0.0, 0.0, 0.0, 0.0, "Nothing to move")

    pairs = [(i, j) for i in senders for j in receivers if i != j and (allowed is None or (i, j) in allowed)]
    m = pulp.LpProblem("transshipment", pulp.LpMinimize)
    x = {p: pulp.LpVariable(f"x_{p[0]}_{p[1]}", lowBound=0) for p in pairs}
    z = {p: pulp.LpVariable(f"z_{p[0]}_{p[1]}", cat="Binary") for p in pairs}
    w = {i: pulp.LpVariable(f"w_{i}", lowBound=0) for i in senders}
    m += (
        pulp.lpSum((cost_per_unit_km * float(dist_km[i][j])) * x[i, j] + fixed_cost_per_move * z[i, j] for i, j in pairs)
        + unit_value * pulp.lpSum(w.values())
    )
    for i in senders:
        m += pulp.lpSum(x[i, j] for (ii, j) in pairs if ii == i) + w[i] == surplus[i]
    for j in receivers:
        incoming = [(i, jj) for (i, jj) in pairs if jj == j]
        if not incoming:
            continue
        # a receiver can absorb units it will consume within the *earliest* sender expiry it receives from;
        # conservatively use the minimum remaining shelf life among its potential senders
        horizon = min(data[i].days_to_expiry for i, _ in incoming)
        _, capacity = surplus_and_capacity(data[j], horizon)
        if j in senders:  # a site with its own surplus cannot absorb more of the same product
            capacity = 0.0
        m += pulp.lpSum(x[p] for p in incoming) <= capacity
    for p in pairs:
        m += x[p] <= surplus[p[0]] * z[p]
        m += x[p] >= min_qty * z[p]
    m.solve(pulp.HiGHS(msg=False, timeLimit=time_limit))
    status = pulp.LpStatus[m.status]
    moves = [(i, j, float(x[i, j].value())) for (i, j) in pairs if (x[i, j].value() or 0) > 1e-6]
    waste_after = float(sum((w[i].value() or 0.0) for i in senders))
    transport = float(sum(cost_per_unit_km * float(dist_km[i][j]) * q + fixed_cost_per_move for i, j, q in moves))
    return TransshipmentPlan(moves, waste_before, waste_after, transport, float(pulp.value(m.objective)), status)
