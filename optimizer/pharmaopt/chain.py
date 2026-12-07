"""Bridge between optimizer outputs and the PharmaChain contracts.

- Plans (routes, replenishment orders, transshipments) are serialised as canonical JSON and
  hashed with keccak256 (Ethereum's hash), giving the `planHash` passed to
  PharmaLogistics.commitPlan; shipments then reference that hash. Anyone holding the JSON can
  recompute the hash and audit plan vs. execution.
- Inventory policies are mapped to the on-chain InventoryPolicy struct (setPolicy), together with
  a modelHash identifying the model and parameters that produced them.
- `cast` command lines are produced for Foundry, so plans can be committed from a script.
"""

from __future__ import annotations

import json
import time

from Crypto.Hash import keccak

PLAN_TYPES = {"replenishment": 1, "routing": 2, "transshipment": 3, "allocation": 4}


def keccak256(data: bytes) -> bytes:
    h = keccak.new(digest_bits=256)
    h.update(data)
    return h.digest()


def canonical_json(obj) -> bytes:
    """Deterministic JSON: sorted keys, no whitespace, floats rounded to 6 decimals."""

    def norm(o):
        if isinstance(o, float):
            return round(o, 6)
        if isinstance(o, dict):
            return {str(k): norm(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [norm(v) for v in o]
        if hasattr(o, "item"):  # numpy scalars
            return norm(o.item())
        return o

    return json.dumps(norm(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def plan_hash(plan: dict) -> str:
    return "0x" + keccak256(canonical_json(plan)).hex()


def routing_plan(inst, solution, valid_hours: float = 24.0, meta: dict | None = None) -> dict:
    """Serialisable routing plan from a routing.Solution (stops identified by instance labels)."""
    now = int(time.time())
    routes = []
    for vt, seq in solution.routes:
        ev = solution.ev.route(vt, tuple(seq))
        routes.append({
            "vehicle": inst.vehicles[vt].name,
            "refrigerated": inst.vehicles[vt].refrigerated,
            "departure_min": ev.departure,
            "stops": [{"node": int(c), "label": inst.labels[c] if inst.labels else str(c),
                       "litres": float(inst.demand[c]), "cold_litres": float(inst.cold[c])} for c in seq],
            "distance_km": ev.dist,
            "cost_mad": ev.cost,
        })
    return {
        "type": "routing",
        "instance": inst.name,
        "objective_mad": solution.cost,
        "routes": routes,
        "valid_from": now,
        "valid_to": now + int(valid_hours * 3600),
        "meta": meta or {},
    }


def model_hash(model_name: str, params: dict) -> bytes:
    return keccak256(canonical_json({"model": model_name, "params": params}))


def cast_commit_plan(plan: dict, logistics_address: str, uri: str, rpc_env: str = "$RPC_URL",
                     account: str = "planner") -> str:
    """Foundry command that commits the plan hash on-chain (sent by a PLANNER account)."""
    return (
        f"cast send {logistics_address} "
        f"\"commitPlan(bytes32,uint8,uint64,uint64,string)\" {plan_hash(plan)} {PLAN_TYPES[plan['type']]} "
        f"{plan['valid_from']} {plan['valid_to']} \"{uri}\" --rpc-url {rpc_env} --account {account}"
    )


def cast_set_policy(gtin: int, chain_policy: dict, logistics_address: str, rpc_env: str = "$RPC_URL",
                    account: str = "holder") -> str:
    """Foundry command for PharmaLogistics.setPolicy(gtin, InventoryPolicy)."""
    p = chain_policy
    tup = (f"({p['policyType']},{p['reorderPoint']},{p['orderUpTo']},{p['orderQuantity']},"
           f"{p['reviewPeriodDays']},{p['leadTimeDays']},{p['safetyStock']},{p['modelHash']})")
    return (
        f"cast send {logistics_address} "
        f"\"setPolicy(uint64,(uint8,uint64,uint64,uint64,uint32,uint32,uint64,bytes32))\" {gtin} \"{tup}\" "
        f"--rpc-url {rpc_env} --account {account}"
    )
