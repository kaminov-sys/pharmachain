"""Cold-box packing: which validated insulated shippers carry each cold-chain order
(ARCHITECTURE.md §6.4, bin packing).

Each customer's cold-chain order is a list of cartons (litres). Shipper types differ in inner
volume, cost and *validated hold time*; a type may only be used if its hold time covers the
customer's planned transit time (from the routing plan) plus a safety margin — the packing
counterpart of the on-chain time-out-of-refrigeration rule. Problem: variable-sized bin packing
with type eligibility (VSBPP), minimise shipper cost.

Methods: FFD with the cheapest-per-litre eligible type, FFD + downsizing (each filled box is
re-assigned to the cheapest eligible type it fits in), an exact MILP (HiGHS) for orders up to a
few dozen cartons, and lower bounds (continuous cost bound; Martello-Toth L2 for one box type).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pulp


@dataclass(frozen=True)
class BoxType:
    name: str
    volume_l: float
    cost: float
    hold_h: float  # validated hold time at +2..+8 C (summer profile)


DEFAULT_BOXES = [
    BoxType("EPS 8 L", 8.0, 35.0, 24.0),
    BoxType("EPS 20 L", 20.0, 60.0, 36.0),
    BoxType("VIP 16 L", 16.0, 95.0, 96.0),
    BoxType("VIP 32 L", 32.0, 160.0, 120.0),
]


@dataclass
class Packing:
    boxes: list[tuple[int, list[int]]]  # (box type index, item indices)
    cost: float
    method: str
    status: str = ""


def eligible(types: list[BoxType], transit_h: float, margin: float = 1.25) -> list[int]:
    return [k for k, b in enumerate(types) if b.hold_h >= transit_h * margin]


def validate(items: np.ndarray, types: list[BoxType], ok: list[int], p: Packing) -> list[str]:
    errs = []
    seen = sorted(i for _, its in p.boxes for i in its)
    if seen != list(range(len(items))):
        errs.append("every carton must be packed exactly once")
    cost = 0.0
    for k, its in p.boxes:
        if k not in ok:
            errs.append(f"type {types[k].name} not validated for this transit time")
        if sum(items[i] for i in its) > types[k].volume_l + 1e-9:
            errs.append(f"{types[k].name} over volume")
        cost += types[k].cost
    if abs(cost - p.cost) > 1e-6:
        errs.append("cost mismatch")
    return errs


def ffd(items: np.ndarray, types: list[BoxType], ok: list[int], downsize: bool = True) -> Packing:
    """First-fit decreasing into the eligible type with the lowest cost per litre (that fits the
    largest carton), then optionally downsize every box to its cheapest eligible fitting type."""
    if any(items[i] > max(types[k].volume_l for k in ok) for i in range(len(items))):
        raise ValueError("a carton does not fit any eligible shipper")
    big = max(items) if len(items) else 0.0
    base = min((k for k in ok if types[k].volume_l >= big), key=lambda k: types[k].cost / types[k].volume_l)
    cap = types[base].volume_l
    loads: list[float] = []
    content: list[list[int]] = []
    for i in sorted(range(len(items)), key=lambda i: -items[i]):
        for b, l in enumerate(loads):
            if l + items[i] <= cap + 1e-9:
                loads[b] += items[i]
                content[b].append(i)
                break
        else:
            loads.append(items[i])
            content.append([i])
    boxes = []
    for l, its in zip(loads, content):
        k = base
        if downsize:
            k = min((kk for kk in ok if types[kk].volume_l >= l - 1e-9), key=lambda kk: types[kk].cost)
        boxes.append((k, its))
    return Packing(boxes, float(sum(types[k].cost for k, _ in boxes)), "FFD+downsize" if downsize else "FFD")


def continuous_bound(items: np.ndarray, types: list[BoxType], ok: list[int]) -> float:
    """Total volume x cheapest cost per litre among eligible types (valid lower bound)."""
    return float(items.sum() * min(types[k].cost / types[k].volume_l for k in ok))


def l2_bound(items: np.ndarray, cap: float) -> int:
    """Martello-Toth L2 lower bound on the number of identical bins."""
    best = math.ceil(items.sum() / cap - 1e-9)
    for alpha in sorted(set([0.0] + [float(w) for w in items if w <= cap / 2])):
        j1 = items[items > cap - alpha]
        j2 = items[(items <= cap - alpha) & (items > cap / 2)]
        j3 = items[(items <= cap / 2) & (items >= alpha)]
        extra = math.ceil(max(0.0, j3.sum() - (len(j2) * cap - j2.sum())) / cap - 1e-9)
        best = max(best, len(j1) + len(j2) + extra)
    return int(best)


def solve_milp(items: np.ndarray, types: list[BoxType], ok: list[int], time_limit: float = 30.0,
               ub: Packing | None = None) -> Packing:
    """Assignment MILP: candidate boxes (type k, slot b), y_kb opens a box, x_ikb packs carton i.
    Slots per type bounded by the FFD solution; symmetry broken by y_kb >= y_k,b+1."""
    n = len(items)
    ub = ub or ffd(items, types, ok)
    slots = {k: max(1, min(n, math.ceil(ub.cost / types[k].cost))) for k in ok}
    prob = pulp.LpProblem("vsbpp", pulp.LpMinimize)
    y = {(k, b): pulp.LpVariable(f"y{k}_{b}", cat="Binary") for k in ok for b in range(slots[k])}
    x = {(i, k, b): pulp.LpVariable(f"x{i}_{k}_{b}", cat="Binary")
         for i in range(n) for k in ok for b in range(slots[k]) if items[i] <= types[k].volume_l}
    prob += pulp.lpSum(types[k].cost * v for (k, b), v in y.items())
    for i in range(n):
        prob += pulp.lpSum(v for (ii, k, b), v in x.items() if ii == i) == 1
    for (k, b), v in y.items():
        prob += pulp.lpSum(float(items[i]) * x[i, k, b] for i in range(n) if (i, k, b) in x) <= types[k].volume_l * v
        if b + 1 < slots[k]:
            prob += v >= y[k, b + 1]
    prob += pulp.lpSum(types[k].cost * v for (k, b), v in y.items()) <= ub.cost
    prob.solve(pulp.HiGHS(msg=False, timeLimit=time_limit))
    status = pulp.LpStatus[prob.status]
    boxes: dict[tuple[int, int], list[int]] = {}
    for (i, k, b), v in x.items():
        if (v.value() or 0) > 0.5:
            boxes.setdefault((k, b), []).append(i)
    if len(boxes) == 0 or sum(len(v) for v in boxes.values()) != n:
        return Packing(ub.boxes, ub.cost, "MILP (fallback to FFD)", status)
    out = [(k, its) for (k, _), its in boxes.items()]
    cost = float(sum(types[k].cost for k, _ in out))
    if cost > ub.cost + 1e-9:
        return Packing(ub.boxes, ub.cost, "MILP (fallback to FFD)", status)
    return Packing(out, cost, "MILP", status)


def order_cartons(rng: np.random.Generator, n_lines: int, case_units: int = 20) -> np.ndarray:
    """Synthetic cold order: lines of insulin pens / vaccine vials / epoetin syringes split into cases."""
    vols = {"insulin": 0.15, "vaccine": 0.05, "epoetin": 0.10}
    cartons = []
    for _ in range(n_lines):
        prod = rng.choice(list(vols))
        units = int(rng.integers(5, 120))
        while units > 0:
            u = min(units, case_units)
            cartons.append(round(u * vols[prod] * 1.3, 2))  # 30 % secondary packaging + coolant packs
            units -= u
    return np.array(cartons)
