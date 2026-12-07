import pytest

from pharmaopt.routing import (
    ALGORITHMS,
    CONSTRUCTORS,
    Evaluator,
    generate_instance,
    local_search,
    neighbor_lists,
    validate,
)
from pharmaopt.routing.exact import solve_milp


@pytest.fixture(scope="module")
def inst20():
    return generate_instance(20, seed=11)


def _check(inst, sol):
    ok, cost, errors = validate(inst, sol.as_lists())
    assert sol.feasible == ok, errors
    if ok:
        # the independent validator (bisection on departure) agrees with the evaluator (backward pass)
        assert cost == pytest.approx(sol.cost, rel=1e-6, abs=1e-3)
        for vt, seq in sol.routes:
            if not inst.vehicles[vt].refrigerated:
                assert all(inst.cold[c] == 0 for c in seq)
    return ok


@pytest.mark.parametrize("name", list(CONSTRUCTORS))
def test_constructors_cover_all_customers(inst20, name):
    ev = Evaluator(inst20)
    sol = CONSTRUCTORS[name](ev)
    assert sorted(sol.customers()) == list(range(1, inst20.n + 1))
    ok = _check(inst20, sol)  # evaluator and independent validator always agree
    if name == "Insertion":  # fleet-aware constructor: must be feasible
        assert ok


def test_local_search_never_worsens(inst20):
    ev = Evaluator(inst20)
    start = CONSTRUCTORS["Insertion"](ev)
    improved = local_search(start, neighbor_lists(ev))
    assert improved.penalized <= start.penalized + 1e-9
    assert _check(inst20, improved)


@pytest.mark.parametrize("name", list(ALGORITHMS))
def test_metaheuristics_feasible_and_improve_on_construction(inst20, name):
    ev = Evaluator(inst20)
    start = CONSTRUCTORS["Insertion"](ev)
    res = ALGORITHMS[name](ev, seed=1, time_limit=3.0)
    assert _check(inst20, res.solution)
    assert res.solution.cost <= start.cost + 1e-6
    assert res.history, "history must record improvements"


def test_milp_optimum_bounds_heuristics():
    inst = generate_instance(6, seed=3, tw_width=240)
    routes, obj, status, gap, runtime = solve_milp(inst, time_limit=60)
    assert status == "Optimal"
    ok, vcost, errors = validate(inst, routes)
    assert ok, errors
    assert vcost == pytest.approx(obj, rel=1e-5, abs=1e-2)
    ev = Evaluator(inst)
    for name in ("VNS", "ALNS"):
        res = ALGORITHMS[name](ev, seed=0, time_limit=2.0)
        assert res.solution.feasible
        assert res.solution.cost >= obj - 1e-3  # no heuristic beats the proven optimum
        assert res.solution.cost <= obj * 1.02  # and good ones reach it on tiny instances


def test_cold_customers_force_refrigerated_vehicles():
    inst = generate_instance(15, seed=21, cold_share=0.8)
    ev = Evaluator(inst)
    res = ALGORITHMS["ALNS"](ev, seed=2, time_limit=2.0)
    assert _check(inst, res.solution)
    assert any(inst.vehicles[vt].refrigerated for vt, _ in res.solution.routes)
