# Phase 2 results (2026-12-07)

Adds `PharmaLogistics` (orders, shipments with carrier-signed handover, inventory policies with reorder
signals, committed optimization plans) and reservation / transit hooks in `PharmaBatch`.
Toolchain unchanged (Foundry 1.10.1 in WSL, solc 0.8.38, via-IR, OpenZeppelin 5.7.0).

## Tests
- **75 tests, all passing**: registry 15, batch 33, logistics 25, invariant suite 2 (1 sanity test +
  6 invariants).
- Invariant campaign: 128 runs × 64 calls = 8,192 random calls over 7 actions (transfer, condition report,
  dispense, destroy, dispatch, carrier-signed delivery, rejection), ≈1,100–1,250 calls each.
- Invariants holding on every run:
  1. Mass balance `totalSupply = minted − dispensed − destroyed`.
  2. Holders' balances sum to total supply.
  3. Unlicensed / non-capable actors never hold stock.
  4. Breached units never reach anyone but disposal (also via shipments).
  5. In-transit reservations never exceed the sender's balance.
  6. Units reserved at senders = units inbound at receivers (no stock lost or double counted in transit).

## Gas (median, from `gas-report-phase2.txt`)
| Operation | Gas |
|---|---|
| Deploy PharmaLogistics | 4,965,938 |
| placeOrder (1 line, mints order NFT) | 205,149 |
| acceptOrder | 35,448 |
| dispatch (1 item: compliance dry-run, carrier capability, reservation) | 279,819 (max 346,903) |
| deliver (carrier EIP-712 signature, custody transfer, transit conditions, order update) | 184,227 (max 237,906) |
| rejectDelivery (release reservation) | 94,960 |
| checkpoint (carrier location scan) | 55,211 max |
| setPolicy | 101,216 |
| signalReorder | 47,675 |
| commitPlan | 114,070 max |
| safeTransferFrom (now also enforcing reservations) | 103,373 |

## Contract sizes (runtime, limit 24,576 B)
PharmaBatch 20,125 B (margin 4,451) · PharmaLogistics 22,112 B (margin 2,464) · PharmaRegistry 9,097 B.
PharmaLogistics is close to the limit: further features (escrow, transshipment, routing checks) should go in
a separate module contract rather than grow it.
