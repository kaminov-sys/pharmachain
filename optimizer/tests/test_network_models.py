"""Tests for the phase-4 models: location, multi-echelon, IRP, stochastic, multi-objective, packing."""

import itertools

import numpy as np
import pytest

from pharmaopt import irp, location as L, multiechelon as me, multiobjective as mo, packing as pk, stochastic as st
from pharmaopt.network import generate_network


# ------------------------------------------------------------------ facility location


@pytest.fixture(scope="module")
def small_loc():
    return L.location_instance(seed=3, n_regions=6, hospitals_per_region=2, pharmacies_per_region=2,
                               hospital_candidates_per_region=0, capacity_ratio=2.5)


def _brute_force_cflp(inst):
    """Enumerate open sets; exact GAP for each by enumeration (tiny instances only)."""
    best = np.inf
    for mask in itertools.product([0, 1], repeat=inst.n):
        o = np.array(mask, bool)
        if not o.any() or inst.capacity[o].sum() < inst.demand.sum():
            continue
        _, _, c = L.solve_gap(inst, o)
        best = min(best, c)
    return best


def test_milp_matches_brute_force_and_validates(small_loc):
    m = L.solve_cflp_milp(small_loc, time_limit=60)
    assert m.status == "Optimal" and L.validate(small_loc, m) == []
    assert m.cost == pytest.approx(_brute_force_cflp(small_loc), rel=1e-6)


def test_bounds_and_heuristics_bracket_optimum(small_loc):
    opt = L.solve_cflp_milp(small_loc, time_limit=60).cost
    lp = L.solve_cflp_lp(small_loc)
    lag = L.lagrangian(small_loc, time_limit=5)
    assert lp <= opt + 1e-6
    assert lag.lower_bound <= opt + 1e-6  # valid Lagrangian bound (rounded-down knapsack weights)
    for sol in (lag, L.greedy_drop(small_loc), L.vns(small_loc, time_limit=3)):
        assert L.validate(small_loc, sol) == []
        assert sol.cost >= opt - 1e-6


def test_knapsack_dp_exact():
    rng = np.random.default_rng(0)
    for _ in range(20):
        v, w = rng.uniform(1, 10, 8), rng.integers(0, 6, 8)
        cap = int(rng.integers(3, 15))
        val, chosen = L._knapsack_max(v, w, cap)
        best = max(sum(v[i] for i in range(8) if m >> i & 1) for m in range(256)
                   if sum(w[i] for i in range(8) if m >> i & 1) <= cap)
        assert val == pytest.approx(best) and w[chosen].sum() <= cap


def test_set_covering(small_loc):
    o, c, status = L.solve_set_covering(small_loc, 240)
    assert status == "Optimal"
    assert (small_loc.time_min[o] <= 240).any(axis=0).all()
    og, cg = L.greedy_set_covering(small_loc, 240)
    assert cg >= c - 1e-6


def test_pmedian_heuristic_not_better_than_exact(small_loc):
    s = L.solve_pmedian(small_loc, 2)
    _, tb = L.teitz_bart(small_loc, 2)
    assert tb >= s.lower_bound - 1e-6


# ------------------------------------------------------------------ multi-echelon


def test_gsm_dp_matches_enumeration():
    stages = [me.Stage("c", -1, 10, 0.8, 0, 40.0, 2.0), me.Stage("r1", 0, 2, 0.9, 0, 25.0, 2.0),
              me.Stage("r2", 0, 3, 0.9, 0, 30.0, 2.0), me.Stage("h1", 1, 1, 1.0, 0, 15.0, 2.0, 0),
              me.Stage("h2", 1, 1, 1.0, 0, 18.0, 2.0, 0), me.Stage("h3", 2, 1, 1.0, 0, 30.0, 2.0, 0)]
    opt = me.optimize_gsm(stages)
    best = np.inf
    for s0 in range(11):
        for s1 in range(s0 + 3):
            for s2 in range(s0 + 4):
                try:
                    best = min(best, me._evaluate(stages, [s0, s1, s2, 0, 0, 0], 0, "x").cost_per_day)
                except ValueError:
                    pass
    assert opt.cost_per_day == pytest.approx(best)
    assert opt.cost_per_day <= me.decoupled(stages).cost_per_day + 1e-9
    assert opt.cost_per_day <= me.leaves_only(stages).cost_per_day + 1e-9


def test_gsm_simulation_runs_on_network():
    net = generate_network(seed=7, n_regions=2, hospitals_per_region=2, pharmacies_per_region=2)
    stages, _, series = me.stages_from_network(net, net.products[3].gtin)
    res = me.optimize_gsm(stages)
    sim = me.simulate_gsm(stages, res, series, start=182, days=100)
    assert 0.5 < sim.fill_rate <= 1.0 and sim.avg_on_hand_cost > 0


# ------------------------------------------------------------------ IRP


def test_irp_alns_reaches_milp_optimum_and_validates():
    inst = irp.generate_irp(6, 3, seed=1)
    a = irp.alns(inst, seed=0, time_limit=3)
    m = irp.solve_milp(inst, time_limit=120, warm=a)
    b = irp.replenish_when_needed(inst)
    for s in (a, m, b):
        assert irp.validate(inst, s) == []
    assert m.status == "Optimal"
    assert a.cost >= m.cost - 1e-4
    assert a.cost == pytest.approx(m.cost, rel=1e-3)
    assert b.cost >= m.cost - 1e-4


def test_jit_quantities_cover_until_next_visit():
    inst = irp.generate_irp(3, 6, seed=2)
    i = 1
    q, hold, short = irp.jit_customer(inst, i, list(range(6)))
    assert short == 0 and hold >= 0
    lev = inst.I0[i]
    for t in range(6):
        assert lev + q[t] <= inst.U[i] + 1e-9
        lev += q[t] - inst.rate[i, t]
        assert lev >= -1e-9


def test_savings_respects_capacity():
    inst = irp.generate_irp(12, 2, seed=3)
    load = {i: 400.0 for i in range(1, 13)}
    routes = irp.savings_routes(inst.dist.tolist(), list(range(1, 13)), load, 1500.0)
    assert sorted(i for r in routes for i in r) == list(range(1, 13))
    assert all(sum(load[i] for i in r) <= 1500 for r in routes)


# ------------------------------------------------------------------ stochastic


@pytest.fixture(scope="module")
def prep():
    return st.preposition_instance(seed=0)


def test_stochastic_identities(prep):
    sc = st.sample(prep, 40, seed=1)
    x_rp, rp = st.solve(prep, sc, "expect")
    ws = st.wait_and_see(prep, sc)
    x_ev, _ = st.solve(prep, st.mean_scenario(prep, sc), "expect")
    eev = st.evaluate(prep, x_ev, sc).expected
    assert ws <= rp + 1e-6 <= eev + 1e-6  # WS <= RP <= EEV  (EVPI >= 0, VSS >= 0)
    assert st.evaluate(prep, x_rp, sc).expected == pytest.approx(rp, rel=1e-6)


def test_risk_measures_ordering(prep):
    sc = st.sample(prep, 40, seed=2)
    _, rn = st.solve(prep, sc, "expect")
    _, cv = st.solve(prep, sc, "cvar", lam=1.0, alpha=0.9)
    _, mm = st.solve(prep, sc, "minmax")
    assert rn <= cv + 1e-6 <= mm + 1e-6  # E <= CVaR <= max


# ------------------------------------------------------------------ multi-objective


def test_indicators():
    ref = np.array([[0.0, 1.0], [0.5, 0.5], [1.0, 0.0]])
    assert mo.hypervolume_2d(ref, ref=(1.0, 1.0)) == pytest.approx(0.25)
    assert mo.igd(ref, ref) == 0.0 and mo.additive_epsilon(ref, ref) == 0.0
    assert mo.nondominated([(1, 3), (2, 2), (2, 4), (3, 1)]) == [(1, 3), (2, 2), (3, 1)]


def test_nsga2_points_are_feasible_costs(small_loc):
    pts, gens = mo.nsga2(small_loc, time_limit=2, pop=20)
    assert gens >= 1 and pts
    opt = L.solve_cflp_milp(small_loc, time_limit=60).cost
    assert min(c for c, _ in pts) >= opt - 1e-6


# ------------------------------------------------------------------ packing


def test_packing_milp_optimal_and_valid():
    rng = np.random.default_rng(4)
    for transit in (6, 30, 60):
        ok = pk.eligible(pk.DEFAULT_BOXES, transit)
        items = pk.order_cartons(rng, 5)
        f = pk.ffd(items, pk.DEFAULT_BOXES, ok)
        m = pk.solve_milp(items, pk.DEFAULT_BOXES, ok, ub=f)
        assert pk.validate(items, pk.DEFAULT_BOXES, ok, f) == []
        assert pk.validate(items, pk.DEFAULT_BOXES, ok, m) == []
        assert pk.continuous_bound(items, pk.DEFAULT_BOXES, ok) <= m.cost <= f.cost


def test_l2_bound():
    items = np.array([6.0, 6.0, 6.0, 4.0, 4.0, 4.0])
    assert pk.l2_bound(items, 10.0) == 3
    assert pk.l2_bound(np.array([7.0, 7.0, 7.0]), 10.0) == 3
