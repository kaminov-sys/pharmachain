import itertools
import math

import numpy as np
import pytest

from pharmaopt import inventory as inv
from pharmaopt import lotsizing as ls


def test_eoq_closed_form():
    assert inv.eoq(1000, 100, 5) == pytest.approx(200.0)
    q = inv.eoq(1000, 100, 5)
    # EOQ balances ordering and holding cost
    assert 1000 / q * 100 == pytest.approx(q / 2 * 5)


def test_eoq_with_backorders_larger_lot():
    q, b = inv.eoq_with_backorders(1000, 100, 5, 20)
    assert q > inv.eoq(1000, 100, 5)
    assert 0 < b < q


def test_quantity_discount_picks_cheapest_tier():
    q, price, cost = inv.eoq_quantity_discount(5000, 49, 0.2, [(0, 5.0), (1000, 4.8), (2000, 4.75)])
    # textbook example (Heizer & Render): order 1000 at 4.80
    assert price == 4.8 and q == pytest.approx(1000)
    assert cost == pytest.approx(5000 * 4.8 + 5000 / 1000 * 49 + 1000 / 2 * 0.2 * 4.8)


def test_safety_stock_includes_lead_time_variability():
    base = inv.safety_stock(0.95, 10, 3, 5, 0)
    with_lt = inv.safety_stock(0.95, 10, 3, 5, 1)
    assert base == pytest.approx(1.6448536 * math.sqrt(5 * 9), rel=1e-6)
    assert with_lt > base


def test_newsvendor_critical_ratio():
    q, cr = inv.newsvendor_normal(100, 20, underage=3, overage=1)
    assert cr == pytest.approx(0.75)
    assert q == pytest.approx(100 + 0.6744898 * 20, rel=1e-6)


def _ctx(**kw):
    base = dict(d_mean=10, d_sd=3, lt_mean=5, lt_sd=1, unit_cost=30, order_cost=250,
                holding_rate=0.2, usable_days=600, service_level=0.95)
    base.update(kw)
    return inv.ItemContext(**base)


def test_policy_designs_are_consistent():
    c = _ctx()
    sq = inv.design_sQ(c)
    ss = inv.design_sS(c)
    rs = inv.design_RS(c, 7)
    assert sq.s == pytest.approx(10 * 5 + sq.safety_stock)
    assert ss.S == pytest.approx(ss.s + ss.Q)
    assert rs.S > 10 * (7 + 5)
    chain = inv.to_chain_policy(ss)
    assert chain["policyType"] == 2 and chain["orderUpTo"] >= chain["reorderPoint"]


def test_perishable_cap_limits_lot_size():
    c = _ctx(d_mean=1, d_sd=0.5, order_cost=5000, usable_days=60)
    assert inv.design_sQ(c).Q <= inv.perishable_cap(1, 60) + 1e-9


def test_simulation_service_and_expiry():
    rng = np.random.default_rng(1)
    demand = rng.poisson(10, 365).astype(float)
    good = inv.simulate(inv.design_sS(_ctx(service_level=0.99)), demand, _ctx(service_level=0.99), 50.0, seed=1)
    assert good.fill_rate > 0.95
    # very short shelf life with large lots -> expiry losses
    short = _ctx(usable_days=15)
    big_lot = inv.PolicyParams("sQ", s=60, Q=400)
    res = inv.simulate(big_lot, demand, short, 50.0, seed=1)
    assert res.expired_units > 0


def _brute_force_lot_sizing(d, S, h):
    n = len(d)
    best = math.inf
    for mask in itertools.product([0, 1], repeat=n - 1):
        starts = [0] + [t + 1 for t, m in enumerate(mask) if m]
        plan = [0.0] * n
        bounds = starts + [n]
        for a, b in zip(bounds[:-1], bounds[1:]):
            plan[a] = sum(d[a:b])
        best = min(best, ls.plan_cost(d, plan, S, h))
    return best


@pytest.mark.parametrize("seed", range(8))
def test_wagner_whitin_is_optimal_and_heuristics_not_better(seed):
    rng = np.random.default_rng(seed)
    d = rng.integers(1, 60, 8).astype(float).tolist()
    S, h = 100.0, 1.0
    _, ww = ls.wagner_whitin(d, S, h)
    assert ww == pytest.approx(_brute_force_lot_sizing(d, S, h))
    for name, fn in ls.ALL_METHODS.items():
        _, cost = fn(d, S, h)
        assert cost >= ww - 1e-9, name


def test_silver_meal_textbook():
    # Silver & Meal style example: lumping the first periods together
    plan, cost = ls.silver_meal([10, 10, 15, 20, 70, 180, 250, 270, 230, 40, 0, 10], 100, 1)
    assert sum(plan) == pytest.approx(1105)
    assert plan[0] > 10  # first order covers several periods
