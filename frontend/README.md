# PharmaChain front end

React 18 + TypeScript + Vite, wagmi 2 / viem 2. One app for every stakeholder: the connected account's licence
(read from `PharmaRegistry`) decides which workspace and actions it sees.

| Page | What it does |
|---|---|
| Overview | Network KPIs, alerts (recalls, condition breaches, clone alerts, custody gaps, reorder signals), live event feed |
| My workspace | Role-specific actions: regulator (licences, product approval, recall/quarantine, clear breaches), manufacturer (register product with a storage profile, mint serialized batches), QC lab, customs, distributor / central supply (accept and dispatch orders with FEFO lot choice and a committed plan), carrier (checkpoints, EIP-712 handover signature shown as QR), hospital / pharmacy (order, receive with the carrier's handover code, dispense serialized boxes with a Merkle proof), disposal, replenishment policies and reorder signals, plan commitment |
| Batches / batch detail | Every lot: state, holders, per-holder storage condition, excursion budget used and effective expiry, serialized boxes, full on-chain trace |
| Orders & shipments | Orders, shipments, committed optimization plans and which shipments executed them |
| Registry | Licensed actors with certified capabilities; products with storage profiles |
| Verify a box | Public check (no wallet): genuine serial, clone, recall, QC release, expiry, storage breaches, batch journey. Camera scan of QR / GS1 DataMatrix, Web NFC, or paste |
| Labels | Printable box labels: QR with the serial's Merkle proof + GS1 human-readable line |

Data comes straight from the chain: event logs from the deployment block (incremental, chunked for public RPCs)
plus contract views; no backend or indexer is required.

## Run locally (WSL)

```bash
# 1. local chain + demo data (from pharmachain/)
anvil --state ~/pharmachain-anvil.json &
forge script script/DeployDemo.s.sol --rpc-url http://127.0.0.1:8545 --broadcast \
  --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80   # anvil's public test key
# 2. front end (keeps node_modules on the Linux filesystem and bind-mounts it; needs root in WSL)
bash frontend/scripts/wsl-dev.sh          # http://localhost:5173
```

On the local chain the account menu offers the ten demo actors (anvil's unlocked test accounts), so every role can
be tried without a wallet. On Sepolia, connect MetaMask.

Environment (optional, `.env.local`): `VITE_DEFAULT_CHAIN_ID`, `VITE_SEPOLIA_RPC_URL`, `VITE_LOCAL_RPC_URL`.
`scripts/abis.mjs` regenerates `src/generated/` (ABIs from `forge build`, addresses from `../deployments/*.json`)
before every dev/build run.

## Build

```bash
bash frontend/scripts/wsl-dev.sh build    # static site in frontend/dist (any static host / IPFS)
```
