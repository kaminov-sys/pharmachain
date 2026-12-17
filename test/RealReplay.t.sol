// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {PharmaBase} from "./PharmaBase.t.sol";
import {Vm} from "forge-std/Vm.sol";
import {StorageClass, Segregation, StorageProfile, ConditionReport, BatchInput} from "../src/PharmaTypes.sol";

/// @notice Replays real data on the contracts and measures gas:
///         * 90 days of real point-of-sale sales of a pharmacy (Kaggle, 8 ATC classes), each box being a
///           serialized dispensing with a Merkle proof;
///         * a weekly storage-condition report per batch held;
///         * the 2019 FDA recall events (products per event from openFDA), each product being a batch recall.
///         Fixture: test/fixtures/real_replay.json (script/make_replay_fixture.py). Results:
///         results/phase5/onchain_replay.json.
contract RealReplayTest is PharmaBase {
    string internal constant FIXTURE = "test/fixtures/real_replay.json";
    string internal constant OUT = "results/phase5/onchain_replay.json";

    struct Tree {
        bytes32[][] layers;
        bytes32[] hashes;
    }

    uint256[8] internal batchIds;
    Tree[8] internal trees;
    uint256[8] internal nextSerial;

    // gas accumulators (regular gas, EIP-8037 state gas)
    uint256 internal dispenseCalls;
    uint256 internal dispenseGas;
    int256 internal dispenseState;
    uint256 internal dispenseMax;
    uint256 internal reportCalls;
    uint256 internal reportGas;
    int256 internal reportState;
    uint256 internal recallCalls;
    uint256 internal recallGas;
    int256 internal recallState;
    uint256 internal createCalls;
    uint256 internal createGas;
    int256 internal createState;
    uint256 internal peakDayGas;
    uint256 internal peakDayBoxes;

    function _profile() internal pure returns (StorageProfile memory p) {
        p.storageClass = StorageClass.ControlledRoom;
        p.segregation = Segregation.Standard;
        p.minTempCx100 = 1500;
        p.maxTempCx100 = 2500;
        p.minExcursionTempCx100 = 0;
        p.maxExcursionTempCx100 = 3000;
        p.maxRhBp = 10_000;
        p.torBudgetMinutes = 1440;
    }

    function _pow2(uint256 n) internal pure returns (uint256 p) {
        p = 1;
        while (p < n) p <<= 1;
    }

    function _buildTree(uint256 id, uint256 n, uint256 cls) internal returns (bytes32 root) {
        Tree storage t = trees[cls];
        bytes32[] memory level = new bytes32[](n);
        for (uint256 i; i < n; ++i) {
            bytes32 h = keccak256(abi.encodePacked("REAL-", vm.toString(cls), "-", vm.toString(i)));
            t.hashes.push(h);
            level[i] = batch.serialLeaf(id, i, h);
        }
        t.layers.push(level);
        while (level.length > 1) {
            bytes32[] memory up = new bytes32[](level.length / 2);
            for (uint256 i; i < up.length; ++i) {
                up[i] = _hashPair(level[2 * i], level[2 * i + 1]);
            }
            t.layers.push(up);
            level = up;
        }
        root = level[0];
    }

    function _treeProof(uint256 cls, uint256 index) internal view returns (bytes32[] memory proof) {
        Tree storage t = trees[cls];
        uint256 depth = t.layers.length - 1;
        proof = new bytes32[](depth);
        uint256 k = index;
        for (uint256 d; d < depth; ++d) {
            proof[d] = t.layers[d][k ^ 1];
            k >>= 1;
        }
    }

    function _gas() internal view returns (uint256 regular, int256 state) {
        Vm.Gas memory g = vm.lastFrameGas();
        return (g.gasTotalUsed, int256(g.gasStateUsed));
    }

    function test_replay_real_pharmacy_and_recalls() public {
        string memory json = vm.readFile(FIXTURE);
        uint256[][] memory disp = abi.decode(vm.parseJson(json, ".dispensing"), (uint256[][]));
        uint256[] memory totals = abi.decode(vm.parseJson(json, ".totalPerClass"), (uint256[]));
        uint256[] memory recallEvents = abi.decode(vm.parseJson(json, ".recallProductsPerEvent"), (uint256[]));

        // ---------------------------------------------------------------- 8 products, one serialized batch each
        for (uint256 c; c < 8; ++c) {
            uint64 gtin = uint64(6_118_000_900_000 + c);
            vm.prank(manufacturer);
            registry.registerProduct(gtin, string.concat("ATC class ", vm.toString(c)), keccak256(abi.encode(c)), _profile(), "");
            vm.prank(regulator);
            registry.approveProduct(gtin);
            uint256 n = _pow2(totals[c] + 1);
            string memory lot = string.concat("REAL-", vm.toString(c));
            uint256 id = batch.batchIdOf(gtin, lot);
            bytes32 root = _buildTree(id, n, c);
            BatchInput memory input = BatchInput({
                gtin: gtin, lot: lot, manufacturingDate: uint64(block.timestamp - 1 days), labelExpiry: labelExpiry,
                quantity: n, serialRoot: root, imported: false, documentHash: keccak256(abi.encode("CoA", c)), uri: ""
            });
            vm.prank(manufacturer);
            batchIds[c] = batch.createBatch(input);
            (uint256 g, int256 s) = _gas();
            createCalls++;
            createGas += g;
            createState += s;
            _release(batchIds[c]);
            _send(manufacturer, distributor, batchIds[c], n);
            _send(distributor, pharmacy, batchIds[c], n);
        }

        // ---------------------------------------------------------------- 90 days of real dispensing
        for (uint256 d; d < disp.length; ++d) {
            vm.warp(block.timestamp + 1 days);
            uint256 dayGas;
            uint256 dayBoxes;
            for (uint256 c; c < 8; ++c) {
                for (uint256 b; b < disp[d][c]; ++b) {
                    uint256 i = nextSerial[c]++;
                    bytes32[] memory proof = _treeProof(c, i);
                    vm.prank(pharmacy);
                    batch.dispense(batchIds[c], i, trees[c].hashes[i], proof);
                    (uint256 g, int256 s) = _gas();
                    dispenseCalls++;
                    dispenseGas += g;
                    dispenseState += s;
                    if (g > dispenseMax) dispenseMax = g;
                    dayGas += g;
                    dayBoxes++;
                }
            }
            if (d % 7 == 6) {
                for (uint256 c; c < 8; ++c) {
                    ConditionReport memory r = _report(uint64(block.timestamp - 7 days), uint64(block.timestamp), 1800, 2400, 0, 0);
                    vm.prank(pharmacy);
                    batch.recordCondition(batchIds[c], r);
                    (uint256 g, int256 s) = _gas();
                    reportCalls++;
                    reportGas += g;
                    reportState += s;
                    dayGas += g;
                }
            }
            if (dayGas > peakDayGas) {
                peakDayGas = dayGas;
                peakDayBoxes = dayBoxes;
            }
        }
        for (uint256 c; c < 8; ++c) {
            assertEq(batch.dispensedOf(batchIds[c]), totals[c], "every real box dispensed once");
        }

        // ---------------------------------------------------------------- 2019 FDA recall events
        uint256 recallLot;
        for (uint256 e; e < recallEvents.length; ++e) {
            for (uint256 p; p < recallEvents[e]; ++p) {
                uint256 id = _createBulk(recallLot++);
                vm.prank(regulator);
                batch.recall(id, keccak256(abi.encode("FDA-2019", e)));
                (uint256 g, int256 s) = _gas();
                recallCalls++;
                recallGas += g;
                recallState += s;
            }
        }

        _write(disp.length, recallEvents.length);
    }

    function _createBulk(uint256 lot) internal returns (uint256 id) {
        BatchInput memory input = BatchInput({
            gtin: GTIN_PARACETAMOL, lot: string.concat("RECALL-", vm.toString(lot)), manufacturingDate: uint64(block.timestamp - 1 days),
            labelExpiry: labelExpiry, quantity: 1000, serialRoot: bytes32(0), imported: false, documentHash: bytes32(lot), uri: ""
        });
        vm.prank(manufacturer);
        id = batch.createBatch(input);
        _release(id);
        _send(manufacturer, distributor, id, 600);
        _send(distributor, pharmacy, id, 200);
    }

    function _write(uint256 days_, uint256 events) internal {
        string memory k = "replay";
        vm.serializeUint(k, "days", days_);
        vm.serializeUint(k, "dispenseCalls", dispenseCalls);
        vm.serializeUint(k, "dispenseGasTotal", dispenseGas);
        vm.serializeInt(k, "dispenseStateGasTotal", dispenseState);
        vm.serializeUint(k, "dispenseGasMax", dispenseMax);
        vm.serializeUint(k, "reportCalls", reportCalls);
        vm.serializeUint(k, "reportGasTotal", reportGas);
        vm.serializeInt(k, "reportStateGasTotal", reportState);
        vm.serializeUint(k, "createCalls", createCalls);
        vm.serializeUint(k, "createGasTotal", createGas);
        vm.serializeInt(k, "createStateGasTotal", createState);
        vm.serializeUint(k, "recallEvents", events);
        vm.serializeUint(k, "recallCalls", recallCalls);
        vm.serializeUint(k, "recallGasTotal", recallGas);
        vm.serializeInt(k, "recallStateGasTotal", recallState);
        vm.serializeUint(k, "peakDayGas", peakDayGas);
        string memory out = vm.serializeUint(k, "peakDayBoxes", peakDayBoxes);
        vm.writeJson(out, vm.envOr("REPLAY_OUT", string(OUT)));
    }
}
