// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {IAccessManaged} from "@openzeppelin/contracts/access/manager/IAccessManaged.sol";
import {PharmaBase} from "./PharmaBase.t.sol";
import {PharmaBatch} from "../src/PharmaBatch.sol";
import {MockComplianceModule} from "./mocks/MockComplianceModule.sol";
import {
    ActorStatus, BatchState, BatchInput, Batch, ConditionReport, HolderCondition, Flags
} from "../src/PharmaTypes.sol";

contract PharmaBatchTest is PharmaBase {
    // ------------------------------------------------------------------ creation & release

    function test_CreateBatch_mintsToManufacturer() public {
        uint256 id = _createInsulin();
        assertEq(id, insulinId);
        assertEq(batch.balanceOf(manufacturer, id), 4);
        assertEq(batch.totalSupply(id), 4);
        assertEq(batch.mintedOf(id), 4);
        Batch memory b = batch.getBatch(id);
        assertEq(uint8(b.state), uint8(BatchState.Created));
        assertEq(b.serialRoot, serialRoot);
        assertEq(batch.uri(id), "ipfs://insulin-batch");
    }

    function test_CreateBatch_rejectsDuplicateAndBadInput() public {
        _createInsulin();
        BatchInput memory input = BatchInput({
            gtin: GTIN_INSULIN,
            lot: LOT_INSULIN,
            manufacturingDate: uint64(block.timestamp),
            labelExpiry: labelExpiry,
            quantity: 4,
            serialRoot: serialRoot,
            imported: false,
            documentHash: bytes32(0),
            uri: ""
        });
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.BatchExists.selector, insulinId));
        batch.createBatch(input);

        input.lot = "OTHER";
        input.labelExpiry = uint64(block.timestamp);
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.InvalidBatchInput.selector, bytes32("EXPIRY")));
        batch.createBatch(input);
    }

    function test_CreateBatch_onlyManufacturerRole() public {
        BatchInput memory input;
        input.gtin = GTIN_INSULIN;
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(IAccessManaged.AccessManagedUnauthorized.selector, distributor));
        batch.createBatch(input);
    }

    function test_Transfer_blockedUntilQcRelease() public {
        uint256 id = _createInsulin();
        (bool ok, bytes32 reason) = batch.checkTransfer(manufacturer, distributor, id, 1);
        assertFalse(ok);
        assertEq(reason, bytes32("NOT_RELEASED"));

        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("NOT_RELEASED")));
        batch.safeTransferFrom(manufacturer, distributor, id, 1, "");

        _release(id);
        _send(manufacturer, distributor, id, 2);
        assertEq(batch.balanceOf(distributor, id), 2);
    }

    function test_QcReject_blocksForever() public {
        uint256 id = _createInsulin();
        vm.prank(qcLab);
        batch.qcDecision(id, false, keccak256("QC-FAIL"));
        assertEq(uint8(batch.getBatch(id).state), uint8(BatchState.Rejected));
        vm.prank(qcLab);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.InvalidState.selector, id, BatchState.Rejected));
        batch.qcDecision(id, true, bytes32(0));
        // rejected stock can still be sent to destruction
        _send(manufacturer, disposal, id, 4);
        vm.prank(disposal);
        batch.destroy(id, 4, keccak256("destruction-certificate"));
        assertEq(batch.totalSupply(id), 0);
    }

    // ------------------------------------------------------------------ compliance rules

    function test_Transfer_toUnlicensedReceiver_reverts() public {
        uint256 id = _createInsulin();
        _release(id);
        vm.prank(manufacturer);
        vm.expectRevert(
            abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("RECEIVER_INACTIVE"))
        );
        batch.safeTransferFrom(manufacturer, outsider, id, 1, "");
    }

    function test_Transfer_fromSuspendedSender_reverts() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, distributor, id, 2);
        vm.prank(regulator);
        registry.setActorStatus(distributor, ActorStatus.Suspended);
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("SENDER_INACTIVE")));
        batch.safeTransferFrom(distributor, hospital, id, 1, "");
    }

    function test_Transfer_toReceiverWithoutColdStorage_reverts() public {
        uint256 id = _createInsulin();
        _release(id);
        vm.prank(manufacturer);
        vm.expectRevert(
            abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("RECEIVER_CAPABILITY"))
        );
        batch.safeTransferFrom(manufacturer, careUnit, id, 1, "");
    }

    function test_Narcotics_requireNarcoticsLicence() public {
        BatchInput memory input = BatchInput({
            gtin: GTIN_MORPHINE,
            lot: "MOR-1",
            manufacturingDate: uint64(block.timestamp),
            labelExpiry: labelExpiry,
            quantity: 10,
            serialRoot: bytes32(0),
            imported: false,
            documentHash: bytes32(0),
            uri: ""
        });
        vm.prank(manufacturer);
        uint256 id = batch.createBatch(input);
        _release(id);
        (bool ok, bytes32 reason) = batch.checkTransfer(manufacturer, pharmacy, id, 1);
        assertFalse(ok);
        assertEq(reason, bytes32("RECEIVER_CAPABILITY"));
        _send(manufacturer, hospital, id, 10); // hospital holds a narcotics licence
        assertEq(batch.balanceOf(hospital, id), 10);
    }

    function test_ImportedBatch_requiresCustomsClearance() public {
        uint256 id = _createParacetamol(100, true);
        _release(id);
        (bool ok, bytes32 reason) = batch.checkTransfer(manufacturer, distributor, id, 1);
        assertFalse(ok);
        assertEq(reason, bytes32("CUSTOMS_PENDING"));
        vm.prank(customs);
        batch.customsClear(id, keccak256("DUM-2026-123"));
        _send(manufacturer, distributor, id, 100);
        assertEq(batch.balanceOf(distributor, id), 100);
    }

    function test_Expired_cannotMoveExceptToDisposal() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        vm.warp(labelExpiry);
        vm.prank(hospital);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("EXPIRED")));
        batch.safeTransferFrom(hospital, pharmacy, id, 1, "");
        _send(hospital, disposal, id, 4);
        assertEq(batch.balanceOf(disposal, id), 4);
    }

    function test_Recall_freezesEveryone_allowsReturnAndDisposal() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, distributor, id, 2);
        _send(manufacturer, hospital, id, 2);

        vm.prank(regulator);
        batch.recall(id, "CONTAMINATION");

        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("RECALLED")));
        batch.safeTransferFrom(distributor, pharmacy, id, 1, "");

        _send(distributor, manufacturer, id, 2); // return to manufacturer
        _send(hospital, disposal, id, 2); // or destroy
        assertEq(batch.balanceOf(manufacturer, id), 2);
        assertEq(batch.balanceOf(disposal, id), 2);

        vm.prank(hospital);
        vm.expectRevert(); // nothing left, and dispensing a recalled batch is impossible anyway
        batch.dispense(id, 0, serialHashes[0], _proof(0));
    }

    function test_OnlyRegulator_canRecall() public {
        uint256 id = _createInsulin();
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(IAccessManaged.AccessManagedUnauthorized.selector, manufacturer));
        batch.recall(id, "X");
    }

    function test_Quarantine_thenQcRelease() public {
        uint256 id = _createInsulin();
        _release(id);
        vm.prank(regulator);
        batch.quarantine(id, "SUSPECT");
        (bool ok, bytes32 reason) = batch.checkTransfer(manufacturer, distributor, id, 1);
        assertFalse(ok);
        assertEq(reason, bytes32("NOT_RELEASED"));
        _release(id);
        (ok,) = batch.checkTransfer(manufacturer, distributor, id, 1);
        assertTrue(ok);
    }

    function test_RuleMask_canDisableARule_butNotRecall() public {
        uint256 id = _createInsulin();
        _release(id);
        vm.prank(regulator);
        batch.setRuleMask(Flags.ALL_RULES & ~Flags.RULE_CAPABILITY);
        _send(manufacturer, careUnit, id, 1); // capability rule off

        vm.prank(regulator);
        batch.setRuleMask(0);
        vm.prank(regulator);
        batch.recall(id, "X");
        (bool ok, bytes32 reason) = batch.checkTransfer(manufacturer, distributor, id, 1);
        assertFalse(ok);
        assertEq(reason, bytes32("RECALLED"));
    }

    function test_ComplianceModule_pluggedAtRuntime() public {
        uint256 id = _createParacetamol(100, false);
        _release(id);
        MockComplianceModule quota = new MockComplianceModule(10);
        vm.prank(regulator);
        batch.addModule(quota);

        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("QUOTA_EXCEEDED")));
        batch.safeTransferFrom(manufacturer, distributor, id, 11, "");
        _send(manufacturer, distributor, id, 10);

        vm.prank(regulator);
        batch.removeModule(quota);
        _send(manufacturer, distributor, id, 50);
        assertEq(batch.balanceOf(distributor, id), 60);
        assertEq(batch.modules().length, 0);
    }

    function test_BatchTransfer_checksEveryId() public {
        uint256 ins = _createInsulin();
        uint256 para = _createParacetamol(10, false);
        _release(ins); // paracetamol not released
        uint256[] memory ids = new uint256[](2);
        uint256[] memory amounts = new uint256[](2);
        ids[0] = ins;
        ids[1] = para;
        amounts[0] = 1;
        amounts[1] = 1;
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, para, bytes32("NOT_RELEASED")));
        batch.safeBatchTransferFrom(manufacturer, distributor, ids, amounts, "");
    }

    // ------------------------------------------------------------------ storage conditions

    function test_Condition_withinRange_noBreach() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        uint64 t = uint64(block.timestamp);
        vm.prank(hospital);
        batch.recordCondition(id, _report(t - 1 days, t, 300, 700, 0, 0));
        HolderCondition memory c = batch.conditionOf(id, hospital);
        assertFalse(c.breached);
        assertEq(c.torUsedMinutes, 0);
        assertEq(batch.effectiveExpiry(id, hospital), labelExpiry);
    }

    function test_Condition_excursionConsumesBudget_andShortensExpiry() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        uint64 t = uint64(block.timestamp);
        vm.prank(hospital);
        batch.recordCondition(id, _report(t - 2 hours, t, 300, 1200, 45, 0)); // 45 min at up to 12 C
        HolderCondition memory c = batch.conditionOf(id, hospital);
        assertFalse(c.breached);
        assertEq(c.torUsedMinutes, 45);
        assertEq(batch.effectiveExpiry(id, hospital), labelExpiry - 45 * 600);

        vm.warp(t + 1 days);
        vm.prank(hospital);
        batch.recordCondition(id, _report(t, t + 1 days, 300, 1500, 80, 0)); // budget 120 exceeded
        c = batch.conditionOf(id, hospital);
        assertTrue(c.breached);
        assertEq(c.torUsedMinutes, 125);
    }

    function test_Condition_freezeIndicator_breaches_andBlocksTransferAndDispense() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        uint64 t = uint64(block.timestamp);
        vm.expectEmit(true, true, false, true, address(batch));
        emit PharmaBatch.ConditionBreach(id, hospital, "FROZEN");
        vm.prank(hospital);
        batch.recordCondition(id, _report(t - 1 hours, t, 300, 700, 0, Flags.IND_FREEZE_TRIPPED));

        vm.prank(hospital);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.TransferNotCompliant.selector, id, bytes32("CONDITION_BREACH")));
        batch.safeTransferFrom(hospital, pharmacy, id, 1, "");

        bytes32[] memory proof = _proof(0);
        vm.prank(hospital);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.NotDispensable.selector, id, bytes32("CONDITION_BREACH")));
        batch.dispense(id, 0, serialHashes[0], proof);

        // quality investigation clears the units (e.g. lab test shows potency intact)
        vm.prank(qcLab);
        batch.clearConditionBreach(id, hospital, keccak256("lab-report"));
        _send(hospital, pharmacy, id, 1);
    }

    function test_Condition_hardLimitsAndIndicators() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 1);
        _send(manufacturer, pharmacy, id, 1);
        _send(manufacturer, distributor, id, 1);
        uint64 t = uint64(block.timestamp);

        vm.prank(hospital); // above the 25 C hard limit
        batch.recordCondition(id, _report(t - 1 hours, t, 300, 2600, 10, 0));
        assertTrue(batch.conditionOf(id, hospital).breached);

        vm.prank(pharmacy); // light-sensitive product exposed to light
        batch.recordCondition(id, _report(t - 1 hours, t, 300, 700, 0, Flags.IND_LIGHT_EXPOSED));
        assertTrue(batch.conditionOf(id, pharmacy).breached);

        vm.prank(distributor); // tamper seal broken is always a breach
        batch.recordCondition(id, _report(t - 1 hours, t, 300, 700, 0, Flags.IND_TAMPER_BROKEN));
        assertTrue(batch.conditionOf(id, distributor).breached);
    }

    function test_Condition_humidityForHumiditySensitiveProduct() public {
        uint256 id = _createParacetamol(10, false);
        _release(id);
        _send(manufacturer, pharmacy, id, 10);
        uint64 t = uint64(block.timestamp);
        ConditionReport memory r = _report(t - 1 hours, t, 1800, 2400, 0, 0);
        r.maxRhBp = 8000; // limit is 65 %RH
        vm.prank(pharmacy);
        batch.recordCondition(id, r);
        assertTrue(batch.conditionOf(id, pharmacy).breached);
    }

    function test_Condition_rejectsBadReports() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        uint64 t = uint64(block.timestamp);

        vm.prank(outsider);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.NotActive.selector, outsider));
        batch.recordCondition(id, _report(t - 1, t, 300, 700, 0, 0));

        vm.prank(pharmacy); // not a holder
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.NotHolder.selector, id, pharmacy));
        batch.recordCondition(id, _report(t - 1, t, 300, 700, 0, 0));

        vm.prank(hospital); // period in the future
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.InvalidReport.selector, bytes32("PERIOD")));
        batch.recordCondition(id, _report(t, t + 1, 300, 700, 0, 0));

        vm.prank(hospital);
        batch.recordCondition(id, _report(t - 100, t - 50, 300, 700, 0, 0));
        vm.prank(hospital); // overlapping periods cannot double count or rewrite history
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.InvalidReport.selector, bytes32("OVERLAP")));
        batch.recordCondition(id, _report(t - 60, t, 300, 700, 0, 0));
    }

    function test_Condition_receiverInheritsWorstHistory() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, distributor, id, 4);
        uint64 t = uint64(block.timestamp);
        vm.prank(distributor);
        batch.recordCondition(id, _report(t - 2 hours, t, 300, 1200, 60, 0));
        _send(distributor, hospital, id, 2);
        assertEq(batch.conditionOf(id, hospital).torUsedMinutes, 60);
        assertEq(batch.effectiveExpiry(id, hospital), batch.effectiveExpiry(id, distributor));
    }

    // ------------------------------------------------------------------ serials & dispensing

    function test_Dispense_serial_thenCloneDetected() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 2);
        _send(manufacturer, pharmacy, id, 2);

        bytes32[] memory proof = _proof(1);
        vm.prank(hospital);
        assertTrue(batch.dispense(id, 1, serialHashes[1], proof));
        assertTrue(batch.isDispensed(id, 1));
        assertEq(batch.balanceOf(hospital, id), 1);
        assertEq(batch.dispensedOf(id), 1);

        // the same serial (a cloned box) is scanned at another pharmacy
        vm.expectEmit(true, true, true, true, address(batch));
        emit PharmaBatch.SerialCloneAlert(id, 1, pharmacy);
        vm.prank(pharmacy);
        assertFalse(batch.dispense(id, 1, serialHashes[1], proof));
        assertEq(batch.balanceOf(pharmacy, id), 2); // nothing burned
    }

    function test_Dispense_invalidProof_reverts() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        bytes32[] memory proof = _proof(0);
        vm.prank(hospital);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.InvalidSerialProof.selector, id, 0));
        batch.dispense(id, 0, keccak256("counterfeit-serial"), proof);
    }

    function test_Dispense_onlyDispensers() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, distributor, id, 4);
        bytes32[] memory proof = _proof(0);
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(IAccessManaged.AccessManagedUnauthorized.selector, distributor));
        batch.dispense(id, 0, serialHashes[0], proof);
    }

    function test_VerifyUnit_publicCheck() public {
        uint256 id = _createInsulin();
        _release(id);
        bytes32[] memory proof = _proof(2);
        (bool genuine, bool used, bool recalled, BatchState state, uint64 exp) =
            batch.verifyUnit(id, 2, serialHashes[2], proof);
        assertTrue(genuine);
        assertFalse(used);
        assertFalse(recalled);
        assertEq(uint8(state), uint8(BatchState.Released));
        assertEq(exp, labelExpiry);

        (genuine,,,,) = batch.verifyUnit(id, 2, keccak256("fake"), proof);
        assertFalse(genuine);
    }

    function test_DispenseBulk_nonSerialized() public {
        uint256 id = _createParacetamol(100, false);
        _release(id);
        _send(manufacturer, hospital, id, 100);
        vm.prank(hospital);
        batch.dispenseBulk(id, 30);
        assertEq(batch.balanceOf(hospital, id), 70);
        assertEq(batch.dispensedOf(id), 30);
    }

    function test_DispenseBulk_refusedForSerializedBatch() public {
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        vm.prank(hospital);
        vm.expectRevert(abi.encodeWithSelector(PharmaBatch.SerializedBatch.selector, id));
        batch.dispenseBulk(id, 1);
    }

    // ------------------------------------------------------------------ fuzz

    function testFuzz_ExcursionMinutes_accumulateAndBreachAtBudget(uint32 a, uint32 b) public {
        a = uint32(bound(a, 0, 200));
        b = uint32(bound(b, 0, 200));
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        uint64 t = uint64(block.timestamp);
        vm.startPrank(hospital);
        batch.recordCondition(id, _report(t - 2 days, t - 1 days, 300, 1000, a, 0));
        batch.recordCondition(id, _report(t - 1 days, t, 300, 1000, b, 0));
        vm.stopPrank();
        HolderCondition memory c = batch.conditionOf(id, hospital);
        assertEq(c.torUsedMinutes, a + b);
        assertEq(c.breached, a + b > 120);
        assertEq(batch.effectiveExpiry(id, hospital), labelExpiry - uint64(a + b) * 600);
    }

    function testFuzz_Transfer_conservesSupply(uint256 amount1, uint256 amount2) public {
        uint256 id = _createParacetamol(1_000_000, false);
        _release(id);
        amount1 = bound(amount1, 0, 1_000_000);
        amount2 = bound(amount2, 0, amount1);
        _send(manufacturer, distributor, id, amount1);
        _send(distributor, pharmacy, id, amount2);
        assertEq(
            batch.balanceOf(manufacturer, id) + batch.balanceOf(distributor, id) + batch.balanceOf(pharmacy, id),
            1_000_000
        );
        assertEq(batch.totalSupply(id), 1_000_000);
    }

    function testFuzz_DispenseEachSerialOnce(uint8 index) public {
        uint256 i = bound(index, 0, 3);
        uint256 id = _createInsulin();
        _release(id);
        _send(manufacturer, hospital, id, 4);
        bytes32[] memory proof = _proof(i);
        vm.startPrank(hospital);
        assertTrue(batch.dispense(id, i, serialHashes[i], proof));
        assertFalse(batch.dispense(id, i, serialHashes[i], proof));
        vm.stopPrank();
        for (uint256 j; j < 4; ++j) {
            assertEq(batch.isDispensed(id, j), j == i);
        }
        assertEq(batch.totalSupply(id), 3);
    }
}
