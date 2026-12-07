"""Multi-echelon safety-stock placement: guaranteed-service model (GSM) on the distribution tree
central store -> regional warehouses -> hospitals / pharmacies (ARCHITECTURE.md §6.3).

Each stage j has a processing/transport lead time L_j, an inbound service time SI_j (the outbound
service time quoted by its supplier) and chooses its own outbound service time S_j. Its net
replenishment time is tau_j = SI_j + L_j - S_j >= 0 and it holds safety stock z_j sigma_j sqrt(tau_j)
(Graves & Willems 2000; Simpson 1958). Stages that face patients must quote S_j = 0.

On a tree the optimal service times follow from an exact dynamic program:

    F_j(SI) = min_{0 <= S <= SI + L_j, S <= Smax_j}  h_j z_j sigma_j sqrt(SI + L_j - S) + sum_{c child} F_c(S)

The result is compared with the two policies used in practice — every stage decoupled (S_j = 0)
and stock only at the leaves (upstream pass-through) — and validated by a daily simulation that
implements the GSM operating rule (base-stock ordering, shipments due S_j days after the order,
backlogs propagate as late shipments).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from scipy.stats import norm


@dataclass
class Stage:
    name: str
    parent: int  # -1 for the root
    lead_time: int  # days (processing + transport into this stage)
    holding: float  # MAD per unit per day
    mu: float  # mean daily demand seen by the stage
    sigma: float  # sd of daily demand
    z: float  # safety factor
    max_service: int | None = None  # 0 for patient-facing stages
    children: list[int] = field(default_factory=list)


@dataclass
class GSMResult:
    service: list[int]  # outbound service time S_j
    inbound: list[int]  # SI_j
    tau: list[int]  # net replenishment time
    safety_stock: list[float]
    cost_per_day: float
    policy: str


def build_tree(stages: list[Stage]) -> list[Stage]:
    for s in stages:
        s.children = []
    for j, s in enumerate(stages):
        if s.parent >= 0:
            stages[s.parent].children.append(j)
    return stages


def _evaluate(stages: list[Stage], service: list[int], root_si: int, policy: str) -> GSMResult:
    n = len(stages)
    inbound = [0] * n
    order = _topological(stages)
    for j in order:
        p = stages[j].parent
        inbound[j] = root_si if p < 0 else service[p]
    tau = [inbound[j] + stages[j].lead_time - service[j] for j in range(n)]
    if min(tau) < 0:
        raise ValueError("negative net replenishment time")
    ss = [stages[j].z * stages[j].sigma * math.sqrt(tau[j]) for j in range(n)]
    cost = sum(stages[j].holding * ss[j] for j in range(n))
    return GSMResult(list(service), inbound, tau, ss, cost, policy)


def _topological(stages: list[Stage]) -> list[int]:
    roots = [j for j, s in enumerate(stages) if s.parent < 0]
    out, stack = [], list(roots)
    while stack:
        j = stack.pop()
        out.append(j)
        stack.extend(stages[j].children)
    return out


def optimize_gsm(stages: list[Stage], root_si: int = 0) -> GSMResult:
    """Exact DP over integer service times on a distribution tree."""
    build_tree(stages)
    roots = [j for j, s in enumerate(stages) if s.parent < 0]
    if len(roots) != 1:
        raise ValueError("expected a single root")
    horizon = root_si + sum(s.lead_time for s in stages)

    @lru_cache(maxsize=None)
    def F(j: int, si: int) -> tuple[float, tuple]:
        st = stages[j]
        hi = si + st.lead_time
        if st.max_service is not None:
            hi = min(hi, st.max_service)
        best = (math.inf, ())
        for s in range(0, max(hi, 0) + 1):
            c = st.holding * st.z * st.sigma * math.sqrt(si + st.lead_time - s)
            choice = [(j, s)]
            for ch in st.children:
                v, ch_choice = F(ch, s)
                c += v
                choice.extend(ch_choice)
                if c >= best[0]:
                    break
            if c < best[0]:
                best = (c, tuple(choice))
        return best

    _, choice = F(roots[0], root_si)
    service = [0] * len(stages)
    for j, s in choice:
        service[j] = s
    del horizon
    return _evaluate(stages, service, root_si, "GSM optimal")


def decoupled(stages: list[Stage], root_si: int = 0) -> GSMResult:
    """Every stage quotes S = 0 (each holds stock against its own lead time)."""
    build_tree(stages)
    return _evaluate(stages, [0] * len(stages), root_si, "Decoupled (S=0 everywhere)")


def leaves_only(stages: list[Stage], root_si: int = 0) -> GSMResult:
    """Upstream stages hold no safety stock (S = SI + L); patient-facing stages hold it all."""
    build_tree(stages)
    service = [0] * len(stages)
    for j in _topological(stages):
        st = stages[j]
        si = root_si if st.parent < 0 else service[st.parent]
        service[j] = 0 if not st.children else si + st.lead_time
        if st.max_service is not None:
            service[j] = min(service[j], st.max_service)
    return _evaluate(stages, service, root_si, "Leaves only (pass-through upstream)")


# ============================================================ from the network


DEFAULT_LEAD = {"central": 30, "regional": 3, "hospital": 1, "pharmacy": 1}
VALUE_ADDED = {"central": 0.85, "regional": 0.92, "hospital": 1.0, "pharmacy": 1.0}


def stages_from_network(net, gtin: int, train_days: int = 182, service_level: float | dict = 0.975,
                        lead: dict | None = None) -> tuple[list[Stage], list[int], dict[int, np.ndarray]]:
    """Tree for one product: central -> regionals -> leaves with demand. Internal stages see the sum
    of their subtree's demand. Returns (stages, network site index per stage, demand series per stage)."""
    lead = lead or DEFAULT_LEAD
    p = net.product(gtin)
    h_base = p.unit_cost * p.holding_rate / 365.0
    leaves = [s for s in net.sites if (s.idx, gtin) in net.demand]
    regions = sorted({s.region for s in leaves})
    sites = [net.sites[0]] + [net.sites[r] for r in regions] + leaves
    series: dict[int, np.ndarray] = {}
    stages: list[Stage] = []
    for k, s in enumerate(sites):
        if s.kind == "central":
            parent = -1
        elif s.kind == "regional":
            parent = 0
        else:
            parent = 1 + regions.index(s.region)
        stages.append(Stage(s.name, parent, lead[s.kind], h_base * VALUE_ADDED[s.kind], 0.0, 0.0, 0.0,
                            max_service=0 if s.kind in ("hospital", "pharmacy") else None))
        if s.kind in ("hospital", "pharmacy"):
            series[k] = net.demand[(s.idx, gtin)]
    build_tree(stages)
    for j in reversed(_topological(stages)):  # children before parents
        if stages[j].children:
            series[j] = np.sum([series[c] for c in stages[j].children], axis=0)
    sl = service_level if isinstance(service_level, float) else service_level[p.ven]
    z = float(norm.ppf(sl))
    for j, st in enumerate(stages):
        y = series[j][:train_days]
        st.mu, st.sigma, st.z = float(y.mean()), float(y.std(ddof=1)), z
    return stages, [s.idx for s in sites], series


# ============================================================ simulation


@dataclass
class SimStats:
    fill_rate: float  # leaf demand served from stock on the day (units)
    avg_on_hand_cost: float  # MAD / day (all stages)
    late_shipment_share: float  # internal shipments later than the quoted service time (units)
    leaf_backorder_days: int


def simulate_gsm(stages: list[Stage], res: GSMResult, series: dict[int, np.ndarray], start: int, days: int,
                 warmup: int = 60) -> SimStats:
    """Daily simulation of the GSM operating rule with integer demand.
    Base-stock B_j = mu_j tau_j + SS_j; every stage orders its daily demand from its parent; the
    parent ships each order S_parent days later, or as soon as stock allows (late shipment).
    Shipments take L_j days to reach stage j. The root's external supplier is always on time."""
    n = len(stages)
    order = _topological(stages)
    T = warmup + days
    on_hand = np.array([res.safety_stock[j] for j in range(n)], dtype=float)
    # backlog of demand each stage owes downstream: list of [due_day, child or -1, qty]
    owed: list[list[list]] = [[] for _ in range(n)]
    arrivals = np.zeros((n, T + 200))
    for j in range(n):  # steady-state pipeline and committed-but-unshipped orders
        st = stages[j]
        si = res.inbound[j]
        for d in range(si + st.lead_time):
            arrivals[j, d] += st.mu
        for d in range(res.service[j]):
            owed[j].append([d, None, st.mu])  # generic downstream commitment (consumes stock when due)
    served = demand_total = 0.0
    late_units = shipped_units = 0.0
    hold_cost = 0.0
    backorder_days = 0
    leaf_backlog = np.zeros(n)
    t_series = start - warmup
    for t in range(T):
        day = t_series + t
        on_hand += arrivals[:, t]
        # leaves serve patients first
        for j in range(n):
            if stages[j].children:
                continue
            d = float(series[j][day]) if 0 <= day < len(series[j]) else stages[j].mu
            need = d + leaf_backlog[j]
            give = min(on_hand[j], need)
            on_hand[j] -= give
            fresh_served = max(0.0, min(d, give - leaf_backlog[j])) if give > leaf_backlog[j] else 0.0
            leaf_backlog[j] = need - give
            if t >= warmup:
                served += fresh_served
                demand_total += d
                backorder_days += int(leaf_backlog[j] > 1e-9)
            owed_parent = stages[j].parent
            if owed_parent >= 0:  # base-stock: order exactly today's demand
                owed[owed_parent].append([t + res.service[owed_parent], j, d])
        # internal stages aggregate today's orders from their children (children first), pass them up
        for j in reversed(order):
            st = stages[j]
            if st.parent < 0:
                dem = sum(q for due, c, q in owed[j] if c is not None and due == t + res.service[j])
                arrivals[j, t + res.inbound[j] + st.lead_time] += dem
            elif st.children:
                dem = sum(q for due, c, q in owed[j] if c is not None and due == t + res.service[j])
                owed[st.parent].append([t + res.service[st.parent], j, dem])
        # ship what is due (FIFO by due date)
        for j in order:
            if not owed[j]:
                continue
            owed[j].sort(key=lambda r: r[0])
            keep = []
            for rec in owed[j]:
                due, child, q = rec
                if due > t:
                    keep.append(rec)
                    continue
                give = min(on_hand[j], q)
                on_hand[j] -= give
                if child is not None and give > 0:
                    arrivals[child, t + stages[child].lead_time] += give
                if t >= warmup and child is not None:
                    shipped_units += give
                    if due < t:
                        late_units += give
                if q - give > 1e-9:
                    rec[2] = q - give
                    keep.append(rec)
            owed[j] = keep
        if t >= warmup:
            hold_cost += float(sum(stages[j].holding * max(on_hand[j], 0.0) for j in range(n)))
    return SimStats(served / max(demand_total, 1e-9), hold_cost / days,
                    late_units / max(shipped_units, 1e-9), backorder_days)
