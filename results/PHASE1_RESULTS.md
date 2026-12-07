# Phase 1 results (2026-12-07)

Toolchain: Foundry 1.10.1 (in WSL Ubuntu), solc 0.8.38, optimizer 200 runs, via-IR, OpenZeppelin Contracts 5.7.0.

## Tests
- **49 tests, all passing**: 15 registry + 33 batch unit/fuzz tests + 1 invariant suite with 4 invariants.
- Fuzz: 512 runs per fuzz test. Invariants: 128 runs × 64 calls = 8,192 random calls
  (≈2,000 each of transfer, storage-condition report, dispense, destroy).
- Invariants that held on every run:
  1. Mass balance: `totalSupply = minted − dispensed − destroyed`.
  2. Sum of all holders' balances = total supply (no units appear or vanish).
  3. Unlicensed accounts and actors without the required storage capability never hold stock.
  4. Units whose storage conditions were breached never move except to destruction.

## Gas (median unless noted; from `gas-report-phase1.txt`)
| Operation | Gas |
|---|---|
| Deploy PharmaBatch / PharmaRegistry | 4,011,790 / 2,043,064 |
| registerActor (incl. automatic role grant) | 98,021 |
| registerProduct (full storage profile) | 139,572 |
| createBatch (mint whole batch + serial root) | 285,289 |
| qcDecision (release) | 51,884 |
| safeTransferFrom (with full compliance check) | 98,219 (max 118,351) |
| recordCondition (storage evidence) | 59,302 (max 78,628) |
| dispense one serialized box (Merkle proof + bitmap) | 72,230 median, 133,970 max |
| dispenseBulk | 36,180 |
| recall (whole batch, every holder) | 43,038 |
| verifyUnit (public check, view) | 13,302 (free off-chain call) |

Batch creation cost is independent of the number of boxes (one Merkle root), so per-box on-chain cost at
creation is ≈ 285,289 / N (e.g. ≈ 285 gas per box for a 1,000-box batch).

## Contract sizes
PharmaBatch 17,942 B runtime (6,634 B under the 24,576 B limit); PharmaRegistry 9,083 B.
