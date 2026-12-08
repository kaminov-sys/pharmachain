#!/usr/bin/env python3
"""Rewrite deployments/<chainId>.json from forge's broadcast record (what was actually mined).

DeployDemo.s.sol writes the deployment file during forge's simulation. When a broadcast is interrupted and then
resumed, forge simulates again from the deployer's *current* nonce, so the simulated contract addresses and the
deployment block no longer match the contracts that were mined. This script takes contract addresses from the
CREATE transactions of the broadcast and the deployment block from the first receipt. Actors and batch ids are
deterministic (mnemonic, GTIN + lot) and are kept as they are.

usage: python3 script/sync-deployment.py [chainId]   (default 11155111)
"""

import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
chain = sys.argv[1] if len(sys.argv) > 1 else "11155111"
run = json.loads((root / "broadcast" / "DeployDemo.s.sol" / chain / "run-latest.json").read_text())
dep_path = root / "deployments" / f"{chain}.json"
dep = json.loads(dep_path.read_text())

names = {"AccessManager": "accessManager", "PharmaRegistry": "registry", "PharmaBatch": "batch", "PharmaLogistics": "logistics"}
created = {}
for tx in run["transactions"]:
    if tx.get("transactionType") == "CREATE" and tx.get("contractName") in names:
        created[names[tx["contractName"]]] = tx["contractAddress"]
missing = set(names.values()) - set(created)
if missing:
    sys.exit(f"broadcast has no CREATE for {sorted(missing)}; is this the run that deployed the contracts?")

failed = [r for r in run["receipts"] if int(r["status"], 16) != 1]
if failed:
    sys.exit(f"{len(failed)} transaction(s) failed in the broadcast; not updating {dep_path.name}")

first_block = min(int(r["blockNumber"], 16) for r in run["receipts"])
old = dict(dep["contracts"])
from_checksum = {k: v for k, v in created.items()}
dep["contracts"] = from_checksum
dep["deployBlock"] = first_block
dep_path.write_text(json.dumps(dep, indent=2) + "\n")
for k in names.values():
    flag = "" if old.get(k, "").lower() == created[k].lower() else f"   (was {old.get(k)})"
    print(f"{k:14s} {created[k]}{flag}")
print(f"deployBlock    {first_block}")
