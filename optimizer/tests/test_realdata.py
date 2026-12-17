"""Checks on the real-data loaders (skipped when the raw files are absent)."""

import numpy as np
import pytest

from pharmaopt import realdata as R

needs_data = pytest.mark.skipif(not (R.DATA / "scms").exists(), reason="real datasets not downloaded")


@needs_data
def test_cnops_products_have_valid_gs1_codes_and_prices():
    ps = R.cnops_products()
    assert len(ps) == 12
    assert all(R.gtin_check_digit_ok(c[0]) for c in R.CNOPS_SELECTION)
    assert all(str(p.gtin).startswith("611") for p in ps)  # GS1 Morocco prefix
    assert all(p.unit_cost > 0 for p in ps)
    assert sum(p.cold for p in ps) == 4


@needs_data
def test_osm_places_are_in_region_and_deduplicated():
    h = R.osm_hospitals()
    assert len(h) >= 30
    assert all(32.5 < x.lat < 35.0 and -6.0 < x.lon < -3.5 for x in h)
    lat = np.array([x.lat for x in h]); lon = np.array([x.lon for x in h])
    d = R.haversine_km(lat[:, None], lon[:, None], lat[None, :], lon[None, :]) * 1000
    np.fill_diagonal(d, np.inf)
    assert d.min() >= 150


@needs_data
def test_osrm_matrices_are_cached_complete_and_road_longer_than_crow_flight():
    if not any((R.DATA / "osrm").glob("meknes_city_*.json")):
        pytest.skip("OSRM cache not built")
    net = R.meknes_network(n_pharmacies=30, seed=0)
    n = len(net.sites)
    assert net.dist_km.shape == (n, n) and not np.isnan(net.dist_km).any()
    assert np.allclose(np.diag(net.dist_km), 0)
    lat = np.array([s.lat for s in net.sites]); lon = np.array([s.lon for s in net.sites])
    hv = R.haversine_km(lat[:, None], lon[:, None], lat[None, :], lon[None, :])
    mask = hv > 1.0
    assert np.median(net.dist_km[mask] / hv[mask]) > 1.0


@needs_data
def test_scms_and_recall_summaries_are_plausible():
    s = R.scms_summary()
    assert s["shipments"] == 10324
    assert 30 < s["lead_time_median"] < 300
    assert 0 < s["late_share"] < 0.5
    r = R.recall_summary()
    assert r["records"] > 10000 and r["events"] > 1000
    assert abs(sum(r["class_shares"].values()) - 1) < 1e-6


def test_irp_two_opt_terminates_and_improves_on_asymmetric_matrix():
    from pharmaopt import irp

    rng = np.random.default_rng(3)
    D = rng.uniform(1, 20, size=(12, 12))  # one-way streets: D[i][j] != D[j][i]
    np.fill_diagonal(D, 0)
    r = list(range(1, 12))
    out = irp._two_opt(D.tolist(), r)
    length = lambda p: sum(D[a][b] for a, b in zip([0] + p + [0], p + [0]))  # noqa: E731
    assert sorted(out) == r
    assert length(out) <= length(r) + 1e-9
