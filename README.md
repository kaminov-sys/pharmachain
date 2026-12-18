# PharmaChain — Ethereum contracts (phases 1–2)

Ethereum/Solidity contracts for a pharmaceutical supply chain: licensed actors, a product catalog with
full storage profiles, and tokenized medicine batches whose every transfer passes a compliance engine.
Design: [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md).

## Contracts

| Contract | Purpose |
|---|---|
| OpenZeppelin `AccessManager` | Roles and per-function permissions (REGULATOR, REGISTRAR, MANUFACTURER, QUALITY, CUSTOMS, DISPENSER, DISPOSAL) |
| `src/PharmaRegistry.sol` | Actors (type, GLN, status, licence expiry, certified storage capabilities), onboarding requests, product catalog with storage profiles, service directory. Activating/suspending an actor grants/revokes its operational role automatically. |
| `src/PharmaBatch.sol` | ERC-1155 batch tokens (id = hash(GTIN, lot)); QC release, quarantine, customs, recall; compliance engine on every transfer (licences, state, recall, expiry, storage breach, receiver capabilities, customs, pluggable modules); storage-condition reports with time-out-of-range budget and dynamic expiry; serial Merkle root + one-time dispense bitmap with clone alerts; bulk dispensing; certified destruction; mass-balance counters. |
| `src/PharmaLogistics.sol` | Orders (non-transferable ERC-721 receipts), shipments: dispatch reserves units at the sender, the receiver accepts delivery with the carrier's EIP-712-signed transit evidence (NFC logger + indicators), custody moves through the compliance engine and transit conditions apply to the receiver; cold-chain evidence gaps become breaches; carrier capability checks; checkpoints; inventory policies ((s,Q), (s,S), (R,S), newsvendor, lot-sizing) with reorder signals from the inventory position (available + inbound); committed optimization plans (hash) referenced by shipments. |
| `src/PharmaTypes.sol` | Enums, structs, role ids, bit flags (capabilities, handling, indicators, rules). |
| `script/PharmaSetup.sol` | Deploy + wire roles (shared by tests and the deploy script). |
| `script/Deploy.s.sol` | Deployment script. |

## Build and test

Foundry is used (fast tests in Solidity, fuzzing, invariants, gas reports). On this Windows PC Smart App
Control blocks Foundry's unsigned Windows binaries, so Foundry runs inside **WSL (Ubuntu)**:

```bash
# once, inside Ubuntu (wsl -d Ubuntu)
curl -L https://foundry.paradigm.xyz | bash && source ~/.bashrc && foundryup

# every time
cd "/mnt/c/Pharma Dapp/pharmachain"
forge build
forge test -vv            # unit + fuzz + invariant tests
forge test --gas-report   # gas per function (for the paper)
```

## State transitions (who calls what, and what happens if nobody does)

| Transition | Caller (role) | Why they pay gas | If nobody calls |
|---|---|---|---|
| `requestRegistration` | any account | wants to join the network | stays unlicensed, cannot hold stock |
| `approveActor` / `registerActor` | regulator | public mandate | request stays pending |
| `setActorStatus` (suspend/revoke) | regulator | enforcement | actor keeps operating until licence expiry |
| `registerProduct` | manufacturer | wants to sell | product cannot be batched |
| `approveProduct` / `setProductStatus` | regulator | marketing authorization | product stays pending |
| `createBatch` | manufacturer | must mint to sell | no stock exists |
| `qcDecision` | QC lab (QUALITY) | release duty; batch cannot move before it | batch frozen in Created |
| `customsClear` | customs | import control | imported batch cannot circulate |
| `safeTransferFrom` | current holder | delivers an order | stock stays with holder |
| `recordCondition` | holder | proves good storage; required evidence | no evidence; auditors flag missing periods |
| `quarantine` / `clearConditionBreach` | QUALITY | investigation duty | quarantined/breached stock stays blocked (safe default) |
| `recall` | regulator | public health | batch keeps circulating (regulator's duty) |
| `dispense` / `dispenseBulk` | pharmacy / hospital pharmacy (DISPENSER) | serves patients | stock stays in pharmacy |
| `destroy` | disposal contractor | paid service, certificate | stock waits at disposal |
| `setRuleMask`, `addModule`, `removeModule` | regulator | policy changes | current rules stay |
| `placeOrder` / `cancelOrder` | buyer (any licensed actor) | needs stock | no order |
| `acceptOrder` / `rejectOrder` | seller | wants the sale | order stays placed |
| `dispatch` | sender | ships an order | units stay available at sender |
| `checkpoint` | carrier | proof of route (SLA, disputes) | only dispatch/delivery points known |
| `deliver` | receiver (with carrier signature) | takes custody of the goods | units stay reserved; sender may cancel |
| `rejectDelivery` / `cancelShipment` | receiver / sender | refuse goods / abort | reservation stays (receiver or sender can always close it) |
| `setPolicy` | holder | automated replenishment | no reorder signals |
| `signalReorder` | holder or central supply | triggers replenishment | planner relies on off-chain indexer |
| `commitPlan` | central supply (PLANNER) | auditable plans | shipments run without a plan reference |
| `setRegistry`, `setService`, `setLogistics` | admin (multisig in production) | upgrades/wiring | unchanged |

## Deployment runbook

**Local (anvil) with demo data**

```bash
anvil --state ~/pharmachain-anvil.json &
forge script script/DeployDemo.s.sol --rpc-url http://127.0.0.1:8545 --broadcast   --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80   # anvil's public test key
bash frontend/scripts/wsl-dev.sh        # front end on http://localhost:5173
```

**Sepolia (contracts + the same demo supply chain)**

```bash
cast wallet import deployer --interactive   # once: the key stays encrypted in Foundry's keystore
cp .env.example ~/.pharmachain-sepolia.env  # RPC URL, optional ETHERSCAN_API_KEY, throwaway DEMO_MNEMONIC
bash script/sepolia.sh check                # deployer balance, gas price, funding plan
bash script/sepolia.sh deploy               # deploy, seed, verify; writes deployments/11155111.json
```

The deployer becomes admin and regulator and funds the nine demo actors (0.015 ETH each); about 0.3 Sepolia ETH
covers deployment, seeding and funding. `script/Deploy.s.sol` deploys the bare contracts without demo data.

Production: the `AccessManager` admin and REGULATOR should be multisigs (e.g. Safe), not the deployer key.

## Licence

Code: [MIT](LICENSE). Third-party data ([NOTICE](NOTICE)) under `data/real/` (and the derived replay fixture) keep their own
licences, listed in [`data/real/README.md`](data/real/README.md): the pharmacy sales data are CC BY-NC 4.0
(non-commercial use, with attribution), OpenStreetMap-derived data are ODbL (© OpenStreetMap contributors).

## Citation

[![Software DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25379423.svg)](https://doi.org/10.5281/zenodo.25379423)
[![Paper DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25388066.svg)](https://doi.org/10.5281/zenodo.25388066)

Author: Ayman El Kaab ([ORCID 0009-0008-3217-0537](https://orcid.org/0009-0008-3217-0537)), ENSAM Meknès,
Moulay Ismail University.

- Paper (preprint): A. El Kaab, "Compliance-Gated Tokenization and Verifiable Inventory Decisions for Pharmaceutical
  Supply Chains on Ethereum," Zenodo, 2026, doi: [10.5281/zenodo.25388066](https://doi.org/10.5281/zenodo.25388066).
- Software: A. El Kaab, "PharmaChain," version 1.0.0, Zenodo, 2026, doi:
  [10.5281/zenodo.25379424](https://doi.org/10.5281/zenodo.25379424). The DOI
  [10.5281/zenodo.25379423](https://doi.org/10.5281/zenodo.25379423) always resolves to the latest release.

GitHub's "Cite this repository" button reads [`CITATION.cff`](CITATION.cff).
