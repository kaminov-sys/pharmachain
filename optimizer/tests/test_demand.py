import numpy as np
import pytest

from pharmaopt import demand as dm
from pharmaopt.network import generate_network


def test_patterns():
    rng = np.random.default_rng(0)
    smooth = rng.poisson(20, 300).astype(float)
    lumpy = (rng.random(300) < 0.1) * rng.gamma(0.5, 60, 300)
    assert dm.demand_pattern(smooth)[0] == "smooth"
    assert dm.demand_pattern(lumpy)[0] == "lumpy"


def test_croston_estimates_rate_of_intermittent_demand():
    rng = np.random.default_rng(3)
    y = (rng.random(2000) < 0.25) * rng.poisson(8, 2000)
    true_rate = 0.25 * 8
    assert dm.croston(y, variant="sba").rate == pytest.approx(true_rate, rel=0.35)
    assert dm.tsb(y).rate == pytest.approx(true_rate, rel=0.35)


def test_select_forecast_uses_pattern_appropriate_methods():
    rng = np.random.default_rng(4)
    y = (rng.random(365) < 0.2) * rng.poisson(5, 365)
    fc, info = dm.select_forecast(y.astype(float))
    assert info["pattern"] in ("intermittent", "lumpy")
    assert fc.method in ("SBA", "Croston", "TSB", "SES")


def test_abc_and_service_levels():
    classes = dm.abc_classes({"a": 800, "b": 150, "c": 50})
    assert classes == {"a": "A", "b": "B", "c": "C"}
    assert dm.target_service_level("V", "C") == pytest.approx(0.99)
    assert dm.target_service_level("N", "A") < dm.target_service_level("E", "A")


def test_network_is_reproducible():
    a = generate_network(seed=5, n_regions=2)
    b = generate_network(seed=5, n_regions=2)
    assert len(a.sites) == len(b.sites) == 1 + 2 + 2 * (4 + 6)
    k = next(iter(a.demand))
    assert np.array_equal(a.demand[k], b.demand[k])
    # road distances are symmetric and positive off-diagonal
    assert np.allclose(a.dist_km, a.dist_km.T)
    assert (a.dist_km[np.triu_indices(len(a.sites), 1)] > 0).all()
