// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {PharmaBase} from "./PharmaBase.t.sol";
import {PharmaBatch} from "../src/PharmaBatch.sol";
import {PharmaLogistics} from "../src/PharmaLogistics.sol";
import {ConditionReport, Shipment, ShipmentItem, DispatchItem, DispatchInput} from "../src/PharmaTypes.sol";

/// @notice Drives random supply-chain activity on one paracetamol batch: direct transfers, condition reports,
///         dispensing, destruction, and shipments (dispatch, carrier-signed delivery, rejection).
contract PharmaHandler is Test {
    PharmaBatch internal batch;
    PharmaLogistics internal logistics;
    uint256 internal id;
    address[] internal actors;
    address internal disposal;
    address internal carrier;
    uint256 internal carrierKey;

    uint256 public ghostBreachedLeaks; // units of breached holders that reached anyone but disposal
    uint256 public ghostTransfers;
    uint256 public ghostDeliveries;
    uint256[] internal openShipments;
    uint64 internal lastEnd;

    constructor(
        PharmaBatch batch_,
        PharmaLogistics logistics_,
        uint256 id_,
        address[] memory actors_,
        address disposal_,
        address carrier_,
        uint256 carrierKey_
    ) {
        batch = batch_;
        logistics = logistics_;
        id = id_;
        actors = actors_;
        disposal = disposal_;
        carrier = carrier_;
        carrierKey = carrierKey_;
        lastEnd = uint64(block.timestamp);
    }

    function actorCount() external view returns (uint256) {
        return actors.length;
    }

    function actorAt(uint256 i) external view returns (address) {
        return actors[i];
    }

    function transfer(uint256 fromSeed, uint256 toSeed, uint256 amount) external {
        address from = actors[fromSeed % actors.length];
        address to = actors[toSeed % actors.length];
        uint256 avail = batch.availableOf(from, id);
        if (avail == 0 || from == to) return;
        amount = bound(amount, 1, avail);
        bool breached = batch.conditionOf(id, from).breached;
        vm.prank(from);
        try batch.safeTransferFrom(from, to, id, amount, "") {
            ghostTransfers++;
            if (breached && to != disposal) ghostBreachedLeaks++;
        } catch {}
    }

    function report(uint256 holderSeed, uint32 excursion, uint16 indicators, uint16 rh) external {
        address holder = actors[holderSeed % actors.length];
        if (batch.balanceOf(holder, id) == 0) return;
        vm.warp(vm.getBlockTimestamp() + 1 hours);
        ConditionReport memory r;
        r.periodStart = lastEnd;
        r.periodEnd = uint64(vm.getBlockTimestamp());
        r.minTempCx100 = 1600;
        r.maxTempCx100 = 2400;
        r.mktCx100 = 2000;
        r.maxRhBp = uint16(bound(rh, 0, 10_000));
        r.excursionMinutes = uint32(bound(excursion, 0, 600));
        r.indicatorFlags = indicators & 0x7f;
        vm.prank(holder);
        try batch.recordCondition(id, r) {} catch {}
        lastEnd = uint64(vm.getBlockTimestamp());
    }

    function dispense(uint256 holderSeed, uint256 amount) external {
        address holder = actors[holderSeed % actors.length];
        uint256 avail = batch.availableOf(holder, id);
        if (avail == 0) return;
        amount = bound(amount, 1, avail);
        vm.prank(holder);
        try batch.dispenseBulk(id, amount) {} catch {}
    }

    function destroy(uint256 amount) external {
        uint256 avail = batch.availableOf(disposal, id);
        if (avail == 0) return;
        amount = bound(amount, 1, avail);
        vm.prank(disposal);
        try batch.destroy(id, amount, keccak256("cert")) {} catch {}
    }

    function dispatch(uint256 fromSeed, uint256 toSeed, uint256 amount) external {
        address from = actors[fromSeed % actors.length];
        address to = actors[toSeed % actors.length];
        uint256 avail = batch.availableOf(from, id);
        if (avail == 0 || from == to) return;
        amount = bound(amount, 1, avail);
        DispatchItem[] memory items = new DispatchItem[](1);
        items[0] = DispatchItem({batchId: id, amount: uint64(amount)});
        DispatchInput memory input =
            DispatchInput({to: to, carrier: carrier, orderId: 0, sscc: bytes32(0), planHash: bytes32(0), items: items});
        vm.prank(from);
        try logistics.dispatch(input) returns (uint256 sid) {
            openShipments.push(sid);
        } catch {}
    }

    function deliver(uint256 seed) external {
        if (openShipments.length == 0) return;
        uint256 k = seed % openShipments.length;
        uint256 sid = openShipments[k];
        (Shipment memory s, ShipmentItem[] memory items) = logistics.getShipment(sid);
        vm.warp(vm.getBlockTimestamp() + 30 minutes);
        ConditionReport memory r;
        r.periodStart = s.dispatchedAt;
        r.periodEnd = uint64(vm.getBlockTimestamp());
        r.minTempCx100 = 1600;
        r.maxTempCx100 = 2400;
        r.mktCx100 = 2000;
        r.maxRhBp = 4000;
        (uint8 v, bytes32 rr, bytes32 ss) = vm.sign(carrierKey, logistics.handoverDigest(sid, r, s.to));
        bool breached = batch.conditionOf(id, s.from).breached;
        vm.prank(s.to);
        try logistics.deliver(sid, r, abi.encodePacked(rr, ss, v)) {
            ghostDeliveries++;
            if (breached && s.to != disposal) ghostBreachedLeaks += items[0].amount;
            _removeOpen(k);
        } catch {}
    }

    function reject(uint256 seed) external {
        if (openShipments.length == 0) return;
        uint256 k = seed % openShipments.length;
        (Shipment memory s,) = logistics.getShipment(openShipments[k]);
        vm.prank(s.to);
        try logistics.rejectDelivery(openShipments[k], "INVARIANT") {
            _removeOpen(k);
        } catch {}
    }

    function _removeOpen(uint256 k) internal {
        openShipments[k] = openShipments[openShipments.length - 1];
        openShipments.pop();
    }
}

contract PharmaInvariantTest is PharmaBase {
    PharmaHandler internal handler;
    uint256 internal paraId;

    function setUp() public override {
        super.setUp();
        paraId = _createParacetamol(1_000_000, false);
        _release(paraId);

        address[] memory actors = new address[](7);
        actors[0] = manufacturer;
        actors[1] = distributor;
        actors[2] = hospital;
        actors[3] = pharmacy;
        actors[4] = careUnit; // lacks humidity control: must never hold paracetamol
        actors[5] = disposal;
        actors[6] = outsider; // unlicensed: must never hold anything
        handler = new PharmaHandler(batch, logistics, paraId, actors, disposal, coldCarrier, coldCarrierKey);
        targetContract(address(handler));
    }

    /// @dev Sanity check that the handler's paths really succeed (they swallow failures with try/catch).
    function test_handlerPathsSucceed() public {
        handler.transfer(0, 1, 500_000); // manufacturer -> distributor
        assertEq(handler.ghostTransfers(), 1);
        handler.dispatch(1, 3, 1_000); // distributor -> pharmacy
        assertEq(logistics.inboundOf(pharmacy, GTIN_PARACETAMOL), 1_000);
        handler.deliver(0);
        assertEq(handler.ghostDeliveries(), 1);
        assertEq(batch.balanceOf(pharmacy, paraId), 1_000);
    }

    /// @dev Mass balance: what exists equals what was made minus what was dispensed or destroyed.
    function invariant_massBalance() public view {
        assertEq(batch.totalSupply(paraId), batch.mintedOf(paraId) - batch.dispensedOf(paraId) - batch.destroyedOf(paraId));
    }

    /// @dev No units appear or disappear outside the known actors.
    function invariant_balancesSumToSupply() public view {
        uint256 sum;
        for (uint256 i; i < handler.actorCount(); ++i) {
            sum += batch.balanceOf(handler.actorAt(i), paraId);
        }
        assertEq(sum, batch.totalSupply(paraId));
    }

    /// @dev Unlicensed or unequipped actors never take custody.
    function invariant_onlyLicensedAndCapableHolders() public view {
        assertEq(batch.balanceOf(outsider, paraId), 0);
        assertEq(batch.balanceOf(careUnit, paraId), 0);
    }

    /// @dev Units whose storage conditions were breached only ever move to destruction.
    function invariant_breachedUnitsNeverLeak() public view {
        assertEq(handler.ghostBreachedLeaks(), 0);
    }

    /// @dev In-transit reservations are always backed by stock the sender still owns.
    function invariant_reservationsBacked() public view {
        for (uint256 i; i < handler.actorCount(); ++i) {
            address a = handler.actorAt(i);
            assertLe(batch.reservedOf(paraId, a), batch.balanceOf(a, paraId));
        }
    }

    /// @dev Every unit reserved at a sender is counted as inbound at exactly one receiver.
    function invariant_reservedEqualsInbound() public view {
        uint256 reserved;
        uint256 inbound;
        for (uint256 i; i < handler.actorCount(); ++i) {
            address a = handler.actorAt(i);
            reserved += batch.reservedOf(paraId, a);
            inbound += logistics.inboundOf(a, GTIN_PARACETAMOL);
        }
        assertEq(reserved, inbound);
    }
}
