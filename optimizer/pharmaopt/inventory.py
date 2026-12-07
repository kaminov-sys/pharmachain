"""Inventory models and policies.

Deterministic: EOQ (Wilson), EOQ with planned backorders, all-units quantity discounts, and a
shelf-life cap for perishable products. Stochastic: safety stock with demand *and* lead-time
variability, (s,Q), (s,S), (R,S) and newsvendor. A daily FEFO simulator with expiry evaluates any
policy on a demand history (holding, ordering, lost-sales and expiry costs, fill rate).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.stats import norm

# ---------------------------------------------------------------- deterministic EOQ family


def eoq(annual_demand: float, order_cost: float, holding_cost_unit_year: float) -> float:
    """Wilson economic order quantity sqrt(2DS/H)."""
    if annual_demand <= 0:
        return 0.0
    return math.sqrt(2.0 * annual_demand * order_cost / holding_cost_unit_year)


def eoq_total_cost(q: float, annual_demand: float, order_cost: float, holding_cost_unit_year: float) -> float:
    """Annual ordering + holding cost of ordering q units each time."""
    return annual_demand / q * order_cost + q / 2.0 * holding_cost_unit_year


def eoq_with_backorders(annual_demand: float, order_cost: float, holding: float, backorder: float) -> tuple[float, float]:
    """EOQ with planned shortages: returns (Q*, max backorder level B*)."""
    q = math.sqrt(2.0 * annual_demand * order_cost / holding * (holding + backorder) / backorder)
    return q, q * holding / (holding + backorder)


def eoq_quantity_discount(
    annual_demand: float, order_cost: float, holding_rate: float, breaks: list[tuple[float, float]]
) -> tuple[float, float, float]:
    """All-units discounts. breaks = [(min_quantity, unit_price), ...] sorted by quantity.
    Returns (Q, unit_price, total annual cost incl. purchase)."""
    best = (0.0, 0.0, float("inf"))
    for i, (qmin, price) in enumerate(breaks):
        qmax = breaks[i + 1][0] - 1e-9 if i + 1 < len(breaks) else float("inf")
        q = eoq(annual_demand, order_cost, holding_rate * price)
        q = min(max(q, qmin), qmax)
        cost = annual_demand * price + eoq_total_cost(q, annual_demand, order_cost, holding_rate * price)
        if cost < best[2]:
            best = (q, price, cost)
    return best


def perishable_cap(daily_demand: float, usable_days: float, margin_days: float = 30.0) -> float:
    """Largest order that can be consumed before expiry (with a safety margin)."""
    return max(1.0, daily_demand * max(1.0, usable_days - margin_days))


# ---------------------------------------------------------------- stochastic policies


def z_value(service_level: float) -> float:
    return float(norm.ppf(service_level))


def safety_stock(service_level: float, d_mean: float, d_sd: float, lt_mean: float, lt_sd: float) -> float:
    """z * sqrt(L * sigma_d^2 + d^2 * sigma_L^2): demand and lead-time variability."""
    return z_value(service_level) * math.sqrt(lt_mean * d_sd**2 + d_mean**2 * lt_sd**2)


@dataclass
class PolicyParams:
    kind: str  # "sQ" | "sS" | "RS" | "newsvendor" | "lotsizing"
    s: float = 0.0
    S: float = 0.0
    Q: float = 0.0
    R_days: int = 0
    safety_stock: float = 0.0
    lead_time_days: float = 0.0
    service_level: float = 0.0
    notes: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ItemContext:
    """Everything a policy design needs for one (site, product)."""

    d_mean: float  # daily demand
    d_sd: float
    lt_mean: float  # days
    lt_sd: float
    unit_cost: float
    order_cost: float
    holding_rate: float  # per year
    usable_days: float  # remaining shelf life at receipt
    service_level: float


def _q_star(c: ItemContext) -> float:
    q = eoq(c.d_mean * 365.0, c.order_cost, c.holding_rate * c.unit_cost)
    return max(1.0, min(q, perishable_cap(c.d_mean, c.usable_days)))


def design_sQ(c: ItemContext) -> PolicyParams:
    ss = safety_stock(c.service_level, c.d_mean, c.d_sd, c.lt_mean, c.lt_sd)
    q = _q_star(c)
    s = c.d_mean * c.lt_mean + ss
    return PolicyParams("sQ", s=s, Q=q, safety_stock=ss, lead_time_days=c.lt_mean, service_level=c.service_level)


def design_sS(c: ItemContext) -> PolicyParams:
    p = design_sQ(c)
    return PolicyParams("sS", s=p.s, S=p.s + p.Q, Q=p.Q, safety_stock=p.safety_stock,
                        lead_time_days=c.lt_mean, service_level=c.service_level)


def design_RS(c: ItemContext, review_days: int) -> PolicyParams:
    """Order-up-to level covering the protection interval R + L."""
    horizon = review_days + c.lt_mean
    ss = z_value(c.service_level) * math.sqrt(horizon * c.d_sd**2 + c.d_mean**2 * c.lt_sd**2)
    S = c.d_mean * horizon + ss
    S = min(S, c.d_mean * review_days + perishable_cap(c.d_mean, c.usable_days))
    return PolicyParams("RS", S=S, R_days=review_days, safety_stock=ss, lead_time_days=c.lt_mean,
                        service_level=c.service_level)


def newsvendor_normal(mu: float, sigma: float, underage: float, overage: float) -> tuple[float, float]:
    """Optimal single-period quantity for normal demand: returns (Q, critical ratio)."""
    cr = underage / (underage + overage)
    return max(0.0, mu + z_value(cr) * sigma), cr


def newsvendor_empirical(samples: np.ndarray, underage: float, overage: float) -> tuple[float, float]:
    cr = underage / (underage + overage)
    return float(np.quantile(np.asarray(samples, dtype=float), cr)), cr


# ---------------------------------------------------------------- simulation (FEFO, expiry, lost sales)


@dataclass
class SimResult:
    holding: float
    ordering: float
    shortage: float
    expired_units: float
    expired_cost: float
    fill_rate: float
    stockout_days: int
    orders: int

    @property
    def total(self) -> float:
        return self.holding + self.ordering + self.shortage + self.expired_cost


def simulate(
    policy: PolicyParams,
    demand: np.ndarray,
    c: ItemContext,
    shortage_cost_unit: float,
    seed: int = 0,
    initial_stock: float | None = None,
) -> SimResult:
    """Daily simulation: receipts -> expiry -> FEFO consumption (lost sales) -> review/order."""
    rng = np.random.default_rng(seed)
    demand = np.asarray(demand, dtype=float)
    days = len(demand)
    lots: list[list[float]] = []  # [qty, expiry_day], kept sorted by expiry (FEFO)
    pipeline: list[tuple[int, float]] = []  # (arrival_day, qty)
    start = policy.S if policy.kind in ("sS", "RS") else policy.s + policy.Q
    if initial_stock is not None:
        start = initial_stock
    if start > 0:
        lots.append([start, c.usable_days])
    hold = order_cost = short = exp_units = 0.0
    served = 0.0
    stockout_days = orders = 0
    h_daily = c.holding_rate * c.unit_cost / 365.0

    for t in range(days):
        arrived = [q for (d, q) in pipeline if d == t]
        pipeline = [(d, q) for (d, q) in pipeline if d != t]
        for q in arrived:
            lots.append([q, t + c.usable_days])
        lots.sort(key=lambda lot: lot[1])
        # expiry
        while lots and lots[0][1] <= t:
            exp_units += lots[0][0]
            lots.pop(0)
        # demand, FEFO
        need = demand[t]
        for lot in lots:
            take = min(lot[0], need)
            lot[0] -= take
            need -= take
            served += take
            if need <= 0:
                break
        lots = [lot for lot in lots if lot[0] > 1e-9]
        if need > 1e-9:
            short += need
            stockout_days += 1
        on_hand = sum(lot[0] for lot in lots)
        hold += on_hand * h_daily
        # review
        position = on_hand + sum(q for _, q in pipeline)
        qty = 0.0
        if policy.kind == "sQ" and position <= policy.s:
            qty = (math.floor((policy.s - position) / policy.Q) + 1) * policy.Q
        elif policy.kind == "sS" and position <= policy.s:
            qty = policy.S - position
        elif policy.kind == "RS" and policy.R_days > 0 and t % policy.R_days == 0:
            qty = max(0.0, policy.S - position)
        if qty > 0:
            lt = max(1, int(round(rng.normal(c.lt_mean, c.lt_sd))))
            pipeline.append((t + lt, math.ceil(qty)))
            order_cost += c.order_cost
            orders += 1

    total_demand = float(demand.sum())
    return SimResult(
        holding=hold,
        ordering=order_cost,
        shortage=short * shortage_cost_unit,
        expired_units=exp_units,
        expired_cost=exp_units * c.unit_cost,
        fill_rate=served / total_demand if total_demand > 0 else 1.0,
        stockout_days=stockout_days,
        orders=orders,
    )


def to_chain_policy(p: PolicyParams, model_hash: bytes = b"\x00" * 32) -> dict:
    """Map to the on-chain InventoryPolicy struct (PharmaTypes.sol), integers rounded up."""
    kind = {"sQ": 1, "sS": 2, "RS": 3, "newsvendor": 4, "lotsizing": 5}[p.kind]
    return {
        "policyType": kind,
        "reorderPoint": int(math.ceil(p.s)),
        "orderUpTo": int(math.ceil(p.S)),
        "orderQuantity": int(math.ceil(p.Q)),
        "reviewPeriodDays": int(p.R_days),
        "leadTimeDays": int(math.ceil(p.lead_time_days)),
        "safetyStock": int(math.ceil(p.safety_stock)),
        "modelHash": "0x" + model_hash.hex(),
    }
