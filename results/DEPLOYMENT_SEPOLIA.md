# Sepolia deployment (2026-12-08)

Network: Ethereum Sepolia (chain id 11155111). Script: `script/DeployDemo.s.sol` via `script/sepolia.sh`.
All four contracts verified on Etherscan and Sourcify (solc 0.8.38, via-IR, 200 runs, EVM `osaka`).

| Contract | Address |
|---|---|
| AccessManager | [0x25dce209e055015f88ca9a89e0d5eaf1c7afe8bc](https://sepolia.etherscan.io/address/0x25dce209e055015f88ca9a89e0d5eaf1c7afe8bc#code) |
| PharmaRegistry | [0x65c16c9df8b30c45adc2742dcb9f6096e1b2ed78](https://sepolia.etherscan.io/address/0x65c16c9df8b30c45adc2742dcb9f6096e1b2ed78#code) |
| PharmaBatch | [0x49f8cc67ff64b62fcb6abdc729d5d4912c205abe](https://sepolia.etherscan.io/address/0x49f8cc67ff64b62fcb6abdc729d5d4912c205abe#code) |
| PharmaLogistics | [0x98b0cde2eb88e96c094b3a57bf267a3a67074509](https://sepolia.etherscan.io/address/0x98b0cde2eb88e96c094b3a57bf267a3a67074509#code) |

Deployer / admin / regulator: `0x62669FC3075f697B6CC8D1b1Ea4f80FeD4e13F48` (keystore account, test ETH only).
Demo actors (throwaway testnet keys): see `deployments/11155111.json`.

## Execution
- 88 transactions, 88 successful, blocks 12,292,162 – 12,292,280 (~24 min with `--slow`, one transaction
  confirmed before the next is sent).
- Gas used 118,461,708 in total; fees paid 0.0592 ETH at an average effective price of 0.50 gwei (base fee
  < 0.000002 gwei; essentially the 0.5 gwei tip).
- On-chain state checked after deployment: contract code present (Registry 9,097 B, Batch 20,125 B,
  Logistics 22,112 B); insulin lot: 1 unit dispensed, hospital holds 3; paracetamol lot PARA-2026-009 recalled;
  2 orders, 2 shipments (one delivered against a carrier EIP-712 signature, one in transit); public
  `verifyUnit` on unit SN100001 returns "already dispensed" (clone detection) through the front end.

## Gas per operation on Sepolia (measured)

| Operation | Contract | Calls | Gas per call |
|---|---|---|---|
| deploy | AccessManager | 1 | 14,576,676 |
| deploy | PharmaRegistry | 1 | 14,389,411 |
| deploy | PharmaBatch | 1 | 31,672,498 |
| deploy | PharmaLogistics | 1 | 34,973,544 |
| registerActor (licence + role grant) | PharmaRegistry | 10 | 243,188 |
| registerProduct (with storage profile) | PharmaRegistry | 3 | 594,600 |
| approveProduct | PharmaRegistry | 3 | 43,169 |
| createBatch (mint, ERC-1155) | PharmaBatch | 4 | 897,302 |
| qcDecision | PharmaBatch | 4 | 53,890 |
| customsClear | PharmaBatch | 1 | 53,763 |
| safeTransferFrom (compliance-checked custody) | PharmaBatch | 3 | 189,599 |
| recordCondition (storage evidence) | PharmaBatch | 1 | 159,145 |
| dispense (Merkle proof + bitmap) | PharmaBatch | 1 | 332,448 |
| recall | PharmaBatch | 1 | 44,860 |
| placeOrder | PharmaLogistics | 2 | 988,798 |
| acceptOrder | PharmaLogistics | 2 | 37,048 |
| dispatch (reservation, 1–2 lines) | PharmaLogistics | 2 | 1,540,943 |
| checkpoint | PharmaLogistics | 1 | 137,631 |
| deliver (EIP-712 handover, custody move, transit condition) | PharmaLogistics | 1 | 512,344 |
| setPolicy | PharmaLogistics | 1 | 359,631 |
| signalReorder | PharmaLogistics | 1 | 42,075 |
| commitPlan | PharmaLogistics | 1 | 373,098 |
| ETH transfer to a new account | — | 9 | 204,600 |

**Note for the paper (to confirm before publication).** Operations that create new storage cost several times
more on Sepolia than in the local Foundry measurements of phases 1–2 (`results/PHASE1_RESULTS.md`): e.g. a
plain value transfer to a fresh account uses 204,600 gas instead of ~21,000–46,000, and contract creation
~14–35 M gas. Updates of existing storage (acceptOrder 37k, recall 45k, qcDecision 54k) are in line with local
figures. This pattern points to a state-creation repricing in the protocol version Sepolia runs today
versus the local EVM; the cause should be checked against the current Sepolia fork specification, and both
local and Sepolia figures reported. Fees remain negligible on the testnet (0.5 gwei tip, near-zero base fee).

## Operational lessons (deployment engineering)
1. **Fee spikes.** Sepolia's base fee rose from ~15 to 442 wei during the first attempt; forge had priced
   transactions at simulation time (max fee 63 wei) and transaction 16 stayed unmined. Fix: fixed EIP-1559 cap
   (2 gwei) and tip (0.5 gwei); `sepolia.sh unstick` replaces stuck nonces with 0-ETH self-transfers.
2. **Stale nonces from load-balanced public RPCs** ("provider nonce is still behind expected nonce") after 57
   of 88 transactions. Fix: `sepolia.sh resume` continues the same broadcast.
3. **Deployment file drift.** Resuming re-simulates the script from the current nonce, so addresses written
   during simulation were wrong; `script/sync-deployment.py` now rewrites `deployments/11155111.json` from the
   CREATE transactions of the broadcast record after every deploy/resume.
