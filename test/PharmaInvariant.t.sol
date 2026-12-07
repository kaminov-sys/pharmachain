// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {PharmaBase} from "./PharmaBase.t.sol";
import {PharmaBatch} from "../src/PharmaBatch.sol";
import {ConditionReport} from "../src/PharmaTypes.sol";

/// @notice Drives random supply-chain activity on one paracetamol batch.
contract PharmaHandler is Test {
    PharmaBatch internal batch;
    uint256 internal id;
    address[] internal actors;
    address internal disposal;

    uint256 public ghostBreachedLeaks; // successful transfers of breached units to anyone but disposal
    uint256 public ghostTransfers;
    uint64 internal lastEnd;

    constructor(PharmaBatch batch_, uint256 id_, address[] memory actors_, address disposal_) {
        batch = batch_;
        id = id_;
        actors = actors_;
        disposal = disposal_;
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
        uint256 bal = batch.balanceOf(from, id);
        if (bal == 0 || from == to) return;
        amount = bound(amount, 1, bal);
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
        uint256 bal = batch.balanceOf(holder, id);
        if (bal == 0) return;
        amount = bound(amount, 1, bal);
        vm.prank(holder);
        try batch.dispenseBulk(id, amount) {} catch {}
    }

    function destroy(uint256 amount) external {
        uint256 bal = batch.balanceOf(disposal, id);
        if (bal == 0) return;
        amount = bound(amount, 1, bal);
        vm.prank(disposal);
        try batch.destroy(id, amount, keccak256("cert")) {} catch {}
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
        handler = new PharmaHandler(batch, paraId, actors, disposal);
        targetContract(address(handler));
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
}
