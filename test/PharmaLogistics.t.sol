// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {IAccessManaged} from "@openzeppelin/contracts/access/manager/IAccessManaged.sol";
import {PharmaBase} from "./PharmaBase.t.sol";
import {PharmaBatch} from "../src/PharmaBatch.sol";
import {PharmaLogistics} from "../src/PharmaLogistics.sol";
import {
    ConditionReport,
    OrderStatus,
    ShipmentStatus,
    PolicyType,
    PlanType,
    Order,
    OrderLine,
    Shipment,
    ShipmentItem,
    DispatchItem,
    DispatchInput,
    InventoryPolicy,
    Plan
} from "../src/PharmaTypes.sol";

contract PharmaLogisticsTest is PharmaBase {
    uint256 internal ins;
    uint256 internal para;

    function setUp() public override {
        super.setUp();
        ins = _createInsulin();
        para = _createParacetamol(1000, false);
        _release(ins);
        _release(para);
        _send(manufacturer, distributor, ins, 4);
        _send(manufacturer, distributor, para, 1000);
    }

    // ------------------------------------------------------------------ helpers

    function _order(address buyer, address seller, uint64 gtin, uint64 qty) internal returns (uint256 orderId) {
        uint64[] memory g = new uint64[](1);
        uint64[] memory q = new uint64[](1);
        g[0] = gtin;
        q[0] = qty;
        vm.prank(buyer);
        orderId = logistics.placeOrder(seller, g, q, uint64(block.timestamp + 7 days), keccak256("terms"));
        vm.prank(seller);
        logistics.acceptOrder(orderId);
    }

    function _dispatch(address from, address to, address carrier, uint256 orderId, uint256 id, uint64 amount, bytes32 plan)
        internal
        returns (uint256 shipmentId)
    {
        DispatchItem[] memory items = new DispatchItem[](1);
        items[0] = DispatchItem({batchId: id, amount: amount});
        DispatchInput memory input = DispatchInput({
            to: to, carrier: carrier, orderId: orderId, sscc: keccak256("SSCC-1"), planHash: plan, items: items
        });
        vm.prank(from);
        shipmentId = logistics.dispatch(input);
    }

    function _sign(uint256 key, uint256 shipmentId, ConditionReport memory r, address receiver)
        internal
        view
        returns (bytes memory)
    {
        (uint8 v, bytes32 rr, bytes32 ss) = vm.sign(key, logistics.handoverDigest(shipmentId, r, receiver));
        return abi.encodePacked(rr, ss, v);
    }

    function _deliver(uint256 shipmentId, address receiver, ConditionReport memory r) internal {
        bytes memory sig = _sign(coldCarrierKey, shipmentId, r, receiver);
        vm.prank(receiver);
        logistics.deliver(shipmentId, r, sig);
    }

    // ------------------------------------------------------------------ orders

    function test_Order_placeAccept_nftIsNonTransferable() public {
        uint256 orderId = _order(pharmacy, distributor, GTIN_INSULIN, 2);
        assertEq(logistics.ownerOf(orderId), pharmacy);
        (Order memory o, OrderLine[] memory lines) = logistics.getOrder(orderId);
        assertEq(uint8(o.status), uint8(OrderStatus.Accepted));
        assertEq(lines.length, 1);
        assertEq(lines[0].quantity, 2);

        vm.prank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.OrderNotTransferable.selector, orderId));
        logistics.transferFrom(pharmacy, hospital, orderId);
    }

    function test_Order_rejectsInvalidRequests() public {
        uint64[] memory g = new uint64[](2);
        uint64[] memory q = new uint64[](2);
        g[0] = GTIN_INSULIN;
        g[1] = GTIN_INSULIN;
        q[0] = 1;
        q[1] = 1;
        uint64 by = uint64(block.timestamp + 1 days);

        vm.startPrank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.InvalidOrder.selector, bytes32("SELLER")));
        logistics.placeOrder(outsider, g, q, by, bytes32(0));
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.InvalidOrder.selector, bytes32("DUPLICATE_GTIN")));
        logistics.placeOrder(distributor, g, q, by, bytes32(0));
        g[1] = 999; // unknown product
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.InvalidOrder.selector, bytes32("PRODUCT")));
        logistics.placeOrder(distributor, g, q, by, bytes32(0));
        vm.stopPrank();

        vm.prank(outsider);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.NotActive.selector, outsider));
        logistics.placeOrder(distributor, g, q, by, bytes32(0));
    }

    function test_Order_onlySellerAccepts_buyerCancels() public {
        uint64[] memory g = new uint64[](1);
        uint64[] memory q = new uint64[](1);
        g[0] = GTIN_PARACETAMOL;
        q[0] = 10;
        vm.prank(pharmacy);
        uint256 orderId = logistics.placeOrder(distributor, g, q, uint64(block.timestamp + 1 days), bytes32(0));
        vm.prank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.NotOrderParty.selector, orderId, pharmacy));
        logistics.acceptOrder(orderId);
        vm.prank(pharmacy);
        logistics.cancelOrder(orderId, "NO_LONGER_NEEDED");
        (Order memory o,) = logistics.getOrder(orderId);
        assertEq(uint8(o.status), uint8(OrderStatus.Cancelled));
    }

    // ------------------------------------------------------------------ shipments

    function test_Dispatch_reservesUnits_preventsDoubleSpend() public {
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, ins, 3, bytes32(0));
        assertEq(batch.reservedOf(ins, distributor), 3);
        assertEq(batch.availableOf(distributor, ins), 1);
        assertEq(batch.balanceOf(distributor, ins), 4); // still owned by the sender while in transit
        assertEq(logistics.inboundOf(pharmacy, GTIN_INSULIN), 3);

        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.InsufficientAvailable.selector, ins, distributor));
        batch.safeTransferFrom(distributor, hospital, ins, 2, "");
        _send(distributor, hospital, ins, 1); // the unreserved unit can still move

        (Shipment memory s, ShipmentItem[] memory items) = logistics.getShipment(sid);
        assertEq(uint8(s.status), uint8(ShipmentStatus.InTransit));
        assertEq(items[0].amount, 3);
    }

    function test_Deliver_movesCustody_appliesTransit_fulfilsOrder() public {
        uint256 orderId = _order(pharmacy, distributor, GTIN_INSULIN, 2);
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, orderId, ins, 2, bytes32(0));
        uint64 t0 = uint64(block.timestamp);
        vm.warp(t0 + 3 hours);
        ConditionReport memory r = _report(t0, t0 + 3 hours, 300, 900, 20, 0); // 20 min above 8 C

        _deliver(sid, pharmacy, r);

        assertEq(batch.balanceOf(pharmacy, ins), 2);
        assertEq(batch.balanceOf(distributor, ins), 2);
        assertEq(batch.reservedOf(ins, distributor), 0);
        assertEq(logistics.inboundOf(pharmacy, GTIN_INSULIN), 0);
        assertEq(batch.conditionOf(ins, pharmacy).torUsedMinutes, 20);
        assertFalse(batch.conditionOf(ins, pharmacy).breached);
        (Order memory o, OrderLine[] memory lines) = logistics.getOrder(orderId);
        assertEq(uint8(o.status), uint8(OrderStatus.Fulfilled));
        assertEq(lines[0].delivered, 2);
    }

    function test_Deliver_requiresCarrierSignatureAndReceiver() public {
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, ins, 1, bytes32(0));
        uint64 t0 = uint64(block.timestamp);
        vm.warp(t0 + 1 hours);
        ConditionReport memory r = _report(t0, t0 + 1 hours, 300, 700, 0, 0);

        (, uint256 forgerKey) = makeAddrAndKey("forger");
        bytes memory forged = _sign(forgerKey, sid, r, pharmacy);
        vm.prank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.BadHandoverSignature.selector, sid));
        logistics.deliver(sid, r, forged);

        // signature bound to the evidence: altering the report invalidates it
        bytes memory sig = _sign(coldCarrierKey, sid, r, pharmacy);
        r.maxTempCx100 = 600;
        vm.prank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.BadHandoverSignature.selector, sid));
        logistics.deliver(sid, r, sig);

        vm.prank(hospital);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.NotShipmentParty.selector, sid, hospital));
        logistics.deliver(sid, r, sig);
    }

    function test_Deliver_custodyGap_breachesColdChainOnly() public {
        uint256 s1 = _dispatch(distributor, pharmacy, coldCarrier, 0, ins, 1, bytes32(0));
        uint256 s2 = _dispatch(distributor, pharmacy, coldCarrier, 0, para, 10, bytes32(0));
        uint64 t0 = uint64(block.timestamp);
        vm.warp(t0 + 10 hours);
        // evidence only covers the last 4 hours of a 10-hour trip
        ConditionReport memory rIns = _report(t0 + 6 hours, t0 + 10 hours, 300, 700, 0, 0);
        ConditionReport memory rPara = _report(t0 + 6 hours, t0 + 10 hours, 1800, 2400, 0, 0);

        vm.expectEmit(true, true, false, true, address(batch));
        emit PharmaBatch.ConditionBreach(ins, pharmacy, "CUSTODY_GAP");
        _deliver(s1, pharmacy, rIns);
        _deliver(s2, pharmacy, rPara);

        assertTrue(batch.conditionOf(ins, pharmacy).breached); // insulin: cold chain, gap is a breach
        assertFalse(batch.conditionOf(para, pharmacy).breached); // paracetamol: room temperature
    }

    function test_Deliver_breachInTransit_isInherited() public {
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, ins, 2, bytes32(0));
        uint64 t0 = uint64(block.timestamp);
        vm.warp(t0 + 2 hours);
        _deliver(sid, pharmacy, _report(t0, t0 + 2 hours, 300, 700, 0, 1 /* IND_FREEZE_TRIPPED */ ));
        assertTrue(batch.conditionOf(ins, pharmacy).breached);
        (bool ok, bytes32 reason) = batch.checkTransfer(pharmacy, hospital, ins, 1);
        assertFalse(ok);
        assertEq(reason, bytes32("CONDITION_BREACH"));
    }

    function test_Dispatch_rejectsCarrierWithoutRefrigeration() public {
        DispatchItem[] memory items = new DispatchItem[](1);
        items[0] = DispatchItem({batchId: ins, amount: 1});
        DispatchInput memory input =
            DispatchInput({to: pharmacy, carrier: roomCarrier, orderId: 0, sscc: 0, planHash: 0, items: items});
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.CarrierNotCapable.selector, roomCarrier, GTIN_INSULIN));
        logistics.dispatch(input);
    }

    function test_Dispatch_failsEarlyWhenReceiverCannotHold() public {
        DispatchItem[] memory items = new DispatchItem[](1);
        items[0] = DispatchItem({batchId: ins, amount: 1});
        DispatchInput memory input =
            DispatchInput({to: careUnit, carrier: coldCarrier, orderId: 0, sscc: 0, planHash: 0, items: items});
        vm.prank(distributor);
        vm.expectRevert(
            abi.encodeWithSelector(PharmaLogistics.TransferWouldFail.selector, ins, bytes32("RECEIVER_CAPABILITY"))
        );
        logistics.dispatch(input);
    }

    function test_Dispatch_unlicensedCarrierRejected() public {
        DispatchItem[] memory items = new DispatchItem[](1);
        items[0] = DispatchItem({batchId: para, amount: 1});
        DispatchInput memory input =
            DispatchInput({to: pharmacy, carrier: outsider, orderId: 0, sscc: 0, planHash: 0, items: items});
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.InvalidCarrier.selector, outsider));
        logistics.dispatch(input);
    }

    function test_Dispatch_cannotExceedOrderedQuantity() public {
        uint256 orderId = _order(pharmacy, distributor, GTIN_PARACETAMOL, 100);
        _dispatch(distributor, pharmacy, coldCarrier, orderId, para, 60, bytes32(0));
        DispatchItem[] memory items = new DispatchItem[](1);
        items[0] = DispatchItem({batchId: para, amount: 41});
        DispatchInput memory input =
            DispatchInput({to: pharmacy, carrier: coldCarrier, orderId: orderId, sscc: 0, planHash: 0, items: items});
        vm.prank(distributor);
        vm.expectRevert(
            abi.encodeWithSelector(PharmaLogistics.OrderQuantityExceeded.selector, orderId, GTIN_PARACETAMOL)
        );
        logistics.dispatch(input);
    }

    function test_RejectDelivery_releasesReservation() public {
        uint256 orderId = _order(pharmacy, distributor, GTIN_PARACETAMOL, 100);
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, orderId, para, 100, bytes32(0));
        vm.prank(pharmacy);
        logistics.rejectDelivery(sid, "DAMAGED");
        assertEq(batch.reservedOf(para, distributor), 0);
        assertEq(logistics.inboundOf(pharmacy, GTIN_PARACETAMOL), 0);
        (, OrderLine[] memory lines) = logistics.getOrder(orderId);
        assertEq(lines[0].shipped, 0); // can be shipped again
        (Shipment memory s,) = logistics.getShipment(sid);
        assertEq(uint8(s.status), uint8(ShipmentStatus.Rejected));
    }

    function test_CancelShipment_onlySender() public {
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, para, 5, bytes32(0));
        vm.prank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.NotShipmentParty.selector, sid, pharmacy));
        logistics.cancelShipment(sid, "X");
        vm.prank(distributor);
        logistics.cancelShipment(sid, "VEHICLE_BREAKDOWN");
        assertEq(batch.availableOf(distributor, para), 1000);
    }

    function test_RecallInTransit_blocksDelivery_thenReturn() public {
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, ins, 2, bytes32(0));
        vm.prank(regulator);
        batch.recall(ins, "CONTAMINATION");
        uint64 t0 = uint64(block.timestamp);
        vm.warp(t0 + 1 hours);
        ConditionReport memory r = _report(t0, t0 + 1 hours, 300, 700, 0, 0);
        bytes memory sig = _sign(coldCarrierKey, sid, r, pharmacy);
        vm.prank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, ins, bytes32("RECALLED")));
        logistics.deliver(sid, r, sig);

        vm.prank(pharmacy);
        logistics.rejectDelivery(sid, "RECALLED");
        _send(distributor, manufacturer, ins, 4); // recall return
        assertEq(batch.balanceOf(manufacturer, ins), 4);
    }

    function test_Checkpoint_onlyCarrier() public {
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, para, 5, bytes32(0));
        vm.prank(coldCarrier);
        logistics.checkpoint(sid, 6_110_000_000_777, keccak256("hub-scan"));
        (Shipment memory s,) = logistics.getShipment(sid);
        assertEq(s.checkpoints, 1);
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.NotShipmentParty.selector, sid, distributor));
        logistics.checkpoint(sid, 1, bytes32(0));
    }

    // ------------------------------------------------------------------ plans

    function test_Plan_commitByCentralSupply_andReferencedByShipment() public {
        bytes32 planHash = keccak256("routing-plan-2026-12-07");
        vm.prank(centralSupply);
        logistics.commitPlan(planHash, PlanType.Routing, uint64(block.timestamp), uint64(block.timestamp + 1 days), "ipfs://plan");
        Plan memory p = logistics.getPlan(planHash);
        assertEq(p.planner, centralSupply);

        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, para, 5, planHash);
        (Shipment memory s,) = logistics.getShipment(sid);
        assertEq(s.planHash, planHash);
    }

    function test_Plan_onlyPlanners_andMustExistForShipments() public {
        vm.prank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(IAccessManaged.AccessManagedUnauthorized.selector, pharmacy));
        logistics.commitPlan(keccak256("p"), PlanType.Routing, 1, 2, "");

        DispatchItem[] memory items = new DispatchItem[](1);
        items[0] = DispatchItem({batchId: para, amount: 1});
        DispatchInput memory input = DispatchInput({
            to: pharmacy, carrier: coldCarrier, orderId: 0, sscc: 0, planHash: keccak256("unknown"), items: items
        });
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.UnknownPlan.selector, keccak256("unknown")));
        logistics.dispatch(input);
    }

    // ------------------------------------------------------------------ inventory policies

    function _policy(PolicyType t, uint64 s, uint64 bigS, uint64 q, uint32 r) internal pure returns (InventoryPolicy memory p) {
        p.policyType = t;
        p.reorderPoint = s;
        p.orderUpTo = bigS;
        p.orderQuantity = q;
        p.reviewPeriodDays = r;
        p.leadTimeDays = 3;
        p.safetyStock = s / 2;
        p.modelHash = keccak256("model");
    }

    function test_Policy_minMax_countsInboundInPosition() public {
        _send(distributor, pharmacy, para, 20);
        vm.prank(pharmacy);
        logistics.setPolicy(GTIN_PARACETAMOL, _policy(PolicyType.MinMaxSS, 50, 200, 0, 0));
        _dispatch(distributor, pharmacy, coldCarrier, 0, para, 10, bytes32(0)); // 10 in transit

        uint256[] memory ids = new uint256[](1);
        ids[0] = para;
        (uint256 onHand, uint256 inbound, uint256 position) = logistics.inventoryPosition(pharmacy, GTIN_PARACETAMOL, ids);
        assertEq(onHand, 20);
        assertEq(inbound, 10);
        assertEq(position, 30);

        vm.prank(pharmacy);
        uint256 q = logistics.signalReorder(pharmacy, GTIN_PARACETAMOL, ids);
        assertEq(q, 170); // order up to S = 200
    }

    function test_Policy_continuousReview_ordersMultiplesOfQ() public {
        _send(distributor, pharmacy, para, 5);
        vm.prank(pharmacy);
        logistics.setPolicy(GTIN_PARACETAMOL, _policy(PolicyType.ContinuousReviewSQ, 100, 0, 40, 0));
        uint256[] memory ids = new uint256[](1);
        ids[0] = para;
        vm.prank(centralSupply); // the regional planner may also trigger the evaluation
        uint256 q = logistics.signalReorder(pharmacy, GTIN_PARACETAMOL, ids);
        assertEq(q, 120); // 3 x 40 brings the position from 5 to 125 > 100
    }

    function test_Policy_periodicReview_respectsReviewPeriod() public {
        _send(distributor, pharmacy, para, 10);
        vm.prank(pharmacy);
        logistics.setPolicy(GTIN_PARACETAMOL, _policy(PolicyType.PeriodicReviewRS, 0, 300, 0, 7));
        uint256[] memory ids = new uint256[](1);
        ids[0] = para;
        vm.startPrank(pharmacy);
        assertEq(logistics.signalReorder(pharmacy, GTIN_PARACETAMOL, ids), 290);
        vm.expectRevert();
        logistics.signalReorder(pharmacy, GTIN_PARACETAMOL, ids);
        vm.warp(vm.getBlockTimestamp() + 7 days);
        assertEq(logistics.signalReorder(pharmacy, GTIN_PARACETAMOL, ids), 290);
        vm.stopPrank();
    }

    function test_Policy_guards() public {
        vm.startPrank(pharmacy);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.InvalidPolicy.selector, bytes32("S_LE_s")));
        logistics.setPolicy(GTIN_PARACETAMOL, _policy(PolicyType.MinMaxSS, 50, 50, 0, 0));
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.NoPolicy.selector, pharmacy, GTIN_PARACETAMOL));
        logistics.signalReorder(pharmacy, GTIN_PARACETAMOL, new uint256[](0));
        vm.stopPrank();

        vm.prank(outsider);
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.NotAuthorizedForHolder.selector, outsider, pharmacy));
        logistics.signalReorder(pharmacy, GTIN_PARACETAMOL, new uint256[](0));

        uint256[] memory ids = new uint256[](2);
        ids[0] = para;
        ids[1] = para; // duplicates would double count stock
        vm.expectRevert(PharmaLogistics.BatchIdsNotAscending.selector);
        logistics.inventoryPosition(pharmacy, GTIN_PARACETAMOL, ids);

        ids = new uint256[](1);
        ids[0] = ins;
        vm.expectRevert(abi.encodeWithSelector(PharmaLogistics.WrongGtin.selector, ins, GTIN_PARACETAMOL));
        logistics.inventoryPosition(pharmacy, GTIN_PARACETAMOL, ids);
    }

    // ------------------------------------------------------------------ fuzz

    /// @dev (s,Q): the suggestion is the smallest multiple of Q that lifts the position above s.
    function testFuzz_SuggestedQuantity_sQ(uint64 s, uint64 q, uint64 position) public view {
        s = uint64(bound(s, 0, 1e9));
        q = uint64(bound(q, 1, 1e9));
        position = uint64(bound(position, 0, s));
        uint256 suggested = logistics.suggestedQuantity(_policy(PolicyType.ContinuousReviewSQ, s, 0, q, 0), position);
        assertEq(suggested % q, 0);
        assertGt(position + suggested, s);
        assertLe(position + suggested - q, s); // one Q less would not be enough
    }

    /// @dev (s,S): the order always brings the position exactly to S, and nothing is ordered above s.
    function testFuzz_SuggestedQuantity_sS(uint64 s, uint64 bigS, uint64 position) public view {
        s = uint64(bound(s, 0, 1e9));
        bigS = uint64(bound(bigS, uint256(s) + 1, 2e9));
        position = uint64(bound(position, 0, 3e9));
        uint256 suggested = logistics.suggestedQuantity(_policy(PolicyType.MinMaxSS, s, bigS, 0, 0), position);
        if (position > s) assertEq(suggested, 0);
        else assertEq(position + suggested, bigS);
    }

    function testFuzz_DispatchThenReject_restoresAvailability(uint64 amount) public {
        amount = uint64(bound(amount, 1, 1000));
        uint256 sid = _dispatch(distributor, pharmacy, coldCarrier, 0, para, amount, bytes32(0));
        assertEq(batch.availableOf(distributor, para), 1000 - amount);
        vm.prank(pharmacy);
        logistics.rejectDelivery(sid, "X");
        assertEq(batch.availableOf(distributor, para), 1000);
        assertEq(logistics.inboundOf(pharmacy, GTIN_PARACETAMOL), 0);
    }
}
