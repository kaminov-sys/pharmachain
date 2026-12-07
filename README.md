# PharmaChain — phase 1 (core contracts)

Ethereum/Solidity contracts for a pharmaceutical supply chain: licensed actors, a product catalog with
full storage profiles, and tokenized medicine batches whose every transfer passes a compliance engine.
Design: [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md).

## Contracts

| Contract | Purpose |
|---|---|
| OpenZeppelin `AccessManager` | Roles and per-function permissions (REGULATOR, REGISTRAR, MANUFACTURER, QUALITY, CUSTOMS, DISPENSER, DISPOSAL) |
| `src/PharmaRegistry.sol` | Actors (type, GLN, status, licence expiry, certified storage capabilities), onboarding requests, product catalog with storage profiles, service directory. Activating/suspending an actor grants/revokes its operational role automatically. |
| `src/PharmaBatch.sol` | ERC-1155 batch tokens (id = hash(GTIN, lot)); QC release, quarantine, customs, recall; compliance engine on every transfer (licences, state, recall, expiry, storage breach, receiver capabilities, customs, pluggable modules); storage-condition reports with time-out-of-range budget and dynamic expiry; serial Merkle root + one-time dispense bitmap with clone alerts; bulk dispensing; certified destruction; mass-balance counters. |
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
| `setRegistry`, `setService` | admin (multisig in production) | upgrades/wiring | unchanged |

## Deployment runbook (Sepolia)

```bash
# keys stay encrypted in Foundry's keystore (never a plaintext PRIVATE_KEY)
cast wallet import deployer --interactive

export SEPOLIA_RPC_URL=<your RPC endpoint>
export ETHERSCAN_API_KEY=<key for verification>
export REGULATOR=<regulator address>      # optional, defaults to the deployer

forge script script/Deploy.s.sol --rpc-url $SEPOLIA_RPC_URL --account deployer --broadcast --verify
```

Post-deploy check: as the regulator, call `PharmaRegistry.registerActor` for a test manufacturer, then
`registerProduct` → `approveProduct` → `createBatch` → `qcDecision` → `safeTransferFrom` to a licensed
pharmacy, and confirm `balanceOf` and the `BatchCreated`/`TransferSingle` events on Etherscan.

Production: the `AccessManager` admin and REGULATOR should be multisigs (e.g. Safe), not the deployer key.
