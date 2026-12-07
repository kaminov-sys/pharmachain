import numpy as np
import pytest

from pharmaopt import chain
from pharmaopt.inventory import PolicyParams, to_chain_policy
from pharmaopt.transshipment import SiteStock, plan_transshipment


def test_keccak_matches_ethereum():
    # keccak256("") as used by Solidity / cast keccak
    assert chain.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"


def test_plan_hash_is_canonical():
    a = {"type": "routing", "routes": [1, 2.0000001], "meta": {"b": 1, "a": 2}}
    b = {"meta": {"a": 2, "b": 1}, "routes": [1, 2.0], "type": "routing"}
    assert chain.plan_hash(a) == chain.plan_hash(b)
    assert chain.plan_hash(a).startswith("0x") and len(chain.plan_hash(a)) == 66


def test_cast_commands():
    p = to_chain_policy(PolicyParams("sS", s=50.2, S=200.1, Q=150, safety_stock=12.3, lead_time_days=4.5),
                        chain.model_hash("sS", {"z": 1.64}))
    cmd = chain.cast_set_policy(3400000000024, p, "0xLogistics")
    assert "setPolicy(uint64,(uint8,uint64,uint64,uint64,uint32,uint32,uint64,bytes32))" in cmd
    assert "(2,51,201,150,0,5,13,0x" in cmd


def test_transshipment_reduces_waste():
    stocks = [
        SiteStock(site=0, on_hand=300, days_to_expiry=30, daily_rate=2),  # 240 units will expire
        SiteStock(site=1, on_hand=20, days_to_expiry=200, daily_rate=8),  # can absorb ~220 in 30 days
        SiteStock(site=2, on_hand=0, days_to_expiry=0, daily_rate=1),
    ]
    dist = np.array([[0, 40, 300], [40, 0, 280], [300, 280, 0]], dtype=float)
    plan = plan_transshipment(stocks, dist, unit_value=180.0)
    assert plan.status == "Optimal"
    assert plan.waste_before == pytest.approx(240)
    assert plan.waste_after < plan.waste_before
    assert any(i == 0 and j == 1 for i, j, _ in plan.moves)
