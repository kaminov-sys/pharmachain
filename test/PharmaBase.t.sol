// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {AccessManager} from "@openzeppelin/contracts/access/manager/AccessManager.sol";
import {PharmaSetup} from "../script/PharmaSetup.sol";
import {PharmaRegistry} from "../src/PharmaRegistry.sol";
import {PharmaBatch} from "../src/PharmaBatch.sol";
import {PharmaLogistics} from "../src/PharmaLogistics.sol";
import {
    ActorType,
    StorageClass,
    Segregation,
    StorageProfile,
    ConditionReport,
    BatchInput,
    Flags
} from "../src/PharmaTypes.sol";

/// @notice Shared fixture: a small national supply chain with an insulin (cold-chain, serialized) product,
///         a paracetamol (room temperature, humidity-sensitive, bulk) product and a morphine (narcotic) product.
abstract contract PharmaBase is Test {
    AccessManager internal manager;
    PharmaRegistry internal registry;
    PharmaBatch internal batch;
    PharmaLogistics internal logistics;

    address internal admin;
    address internal regulator = makeAddr("regulator");
    address internal manufacturer = makeAddr("manufacturer");
    address internal qcLab = makeAddr("qcLab");
    address internal customs = makeAddr("customs");
    address internal distributor = makeAddr("distributor");
    address internal hospital = makeAddr("hospital");
    address internal pharmacy = makeAddr("pharmacy");
    address internal careUnit = makeAddr("careUnit"); // only room-temperature storage
    address internal disposal = makeAddr("disposal");
    address internal outsider = makeAddr("outsider"); // never licensed
    address internal centralSupply = makeAddr("centralSupply"); // Division of Supply: planner
    address internal coldCarrier; // refrigerated fleet (signs handovers)
    uint256 internal coldCarrierKey;
    address internal roomCarrier = makeAddr("roomCarrier"); // ambient fleet only

    uint64 internal constant GTIN_INSULIN = 3_400_000_000_017;
    uint64 internal constant GTIN_PARACETAMOL = 3_400_000_000_024;
    uint64 internal constant GTIN_MORPHINE = 3_400_000_000_031;

    uint32 internal constant CAPS_FULL = Flags.CAP_REFRIGERATED | Flags.CAP_CONTROLLED_ROOM | Flags.CAP_BELOW_30
        | Flags.CAP_HUMIDITY_CONTROL | Flags.CAP_LIGHT_PROTECTION;

    uint64 internal licenceExpiry;
    uint64 internal labelExpiry;

    // 4-unit serialized insulin batch
    string internal constant LOT_INSULIN = "INS-2026-001";
    uint256 internal insulinId;
    bytes32[4] internal serialHashes;
    bytes32[4] internal leaves;
    bytes32 internal serialRoot;

    function setUp() public virtual {
        vm.warp(1_780_000_000); // fixed, realistic timestamp
        admin = address(this);
        licenceExpiry = uint64(block.timestamp + 1000 days); // outlives the 730-day label expiry
        labelExpiry = uint64(block.timestamp + 730 days);

        PharmaSetup.Deployment memory d = PharmaSetup.deploy(admin);
        PharmaSetup.configure(d, regulator);
        manager = d.manager;
        registry = d.registry;
        batch = d.batch;
        logistics = d.logistics;
        (coldCarrier, coldCarrierKey) = makeAddrAndKey("coldCarrier");

        vm.startPrank(regulator);
        registry.registerActor(regulator, ActorType.Regulator, 6_110_000_000_001, 0, licenceExpiry, "");
        registry.registerActor(manufacturer, ActorType.Manufacturer, 6_110_000_000_002, CAPS_FULL | Flags.CAP_NARCOTICS, licenceExpiry, "");
        registry.registerActor(qcLab, ActorType.QCLab, 6_110_000_000_003, 0, licenceExpiry, "");
        registry.registerActor(customs, ActorType.Customs, 6_110_000_000_004, 0, licenceExpiry, "");
        registry.registerActor(distributor, ActorType.Distributor, 6_110_000_000_005, CAPS_FULL, licenceExpiry, "");
        registry.registerActor(hospital, ActorType.HospitalPharmacy, 6_110_000_000_006, CAPS_FULL | Flags.CAP_NARCOTICS, licenceExpiry, "");
        registry.registerActor(pharmacy, ActorType.Pharmacy, 6_110_000_000_007, CAPS_FULL, licenceExpiry, "");
        registry.registerActor(careUnit, ActorType.CareUnit, 6_110_000_000_008, Flags.CAP_CONTROLLED_ROOM, licenceExpiry, "");
        registry.registerActor(disposal, ActorType.Disposal, 6_110_000_000_009, 0, licenceExpiry, "");
        registry.registerActor(centralSupply, ActorType.CentralSupply, 6_110_000_000_010, CAPS_FULL, licenceExpiry, "");
        registry.registerActor(coldCarrier, ActorType.Carrier, 6_110_000_000_011, CAPS_FULL, licenceExpiry, "");
        registry.registerActor(
            roomCarrier, ActorType.Carrier, 6_110_000_000_012, Flags.CAP_CONTROLLED_ROOM | Flags.CAP_HUMIDITY_CONTROL, licenceExpiry, ""
        );
        vm.stopPrank();

        vm.startPrank(manufacturer);
        registry.registerProduct(GTIN_INSULIN, "Insulin 100 IU/ml", keccak256("AMM-INS"), insulinProfile(), "");
        registry.registerProduct(GTIN_PARACETAMOL, "Paracetamol 500 mg", keccak256("AMM-PARA"), paracetamolProfile(), "");
        registry.registerProduct(GTIN_MORPHINE, "Morphine 10 mg", keccak256("AMM-MOR"), morphineProfile(), "");
        vm.stopPrank();

        vm.startPrank(regulator);
        registry.approveProduct(GTIN_INSULIN);
        registry.approveProduct(GTIN_PARACETAMOL);
        registry.approveProduct(GTIN_MORPHINE);
        vm.stopPrank();

        insulinId = batch.batchIdOf(GTIN_INSULIN, LOT_INSULIN);
        for (uint256 i; i < 4; ++i) {
            serialHashes[i] = keccak256(abi.encodePacked("SN-", vm.toString(i)));
            leaves[i] = batch.serialLeaf(insulinId, i, serialHashes[i]);
        }
        serialRoot = _hashPair(_hashPair(leaves[0], leaves[1]), _hashPair(leaves[2], leaves[3]));
    }

    // ------------------------------------------------------------------ profiles

    function insulinProfile() internal pure returns (StorageProfile memory p) {
        p.storageClass = StorageClass.Refrigerated;
        p.segregation = Segregation.Standard;
        p.minTempCx100 = 200;
        p.maxTempCx100 = 800;
        p.minExcursionTempCx100 = 0;
        p.maxExcursionTempCx100 = 2500;
        p.minRhBp = 0;
        p.maxRhBp = 10_000;
        p.torBudgetMinutes = 120;
        p.shelfLifeLossPerTorMinute = 600; // 10 minutes of shelf life lost per excursion minute
        p.inUseShelfLifeHours = 28 * 24;
        p.deltaHJPerMol = 83_144;
        p.handlingFlags = Flags.HANDLING_FREEZE_SENSITIVE | Flags.HANDLING_LIGHT_SENSITIVE | Flags.HANDLING_HAS_MKT_LIMIT;
        p.mktLimitCx100 = 800;
    }

    function paracetamolProfile() internal pure returns (StorageProfile memory p) {
        p.storageClass = StorageClass.ControlledRoom;
        p.minTempCx100 = 1500;
        p.maxTempCx100 = 2500;
        p.minExcursionTempCx100 = 0;
        p.maxExcursionTempCx100 = 3000;
        p.maxRhBp = 6500;
        p.torBudgetMinutes = 1440;
        p.handlingFlags = Flags.HANDLING_HUMIDITY_SENSITIVE;
    }

    function morphineProfile() internal pure returns (StorageProfile memory p) {
        p.storageClass = StorageClass.ControlledRoom;
        p.segregation = Segregation.Narcotic;
        p.minTempCx100 = 1500;
        p.maxTempCx100 = 2500;
        p.minExcursionTempCx100 = 0;
        p.maxExcursionTempCx100 = 3000;
        p.maxRhBp = 10_000;
        p.torBudgetMinutes = 1440;
        p.handlingFlags = Flags.HANDLING_TAMPER_SEAL;
    }

    // ------------------------------------------------------------------ helpers

    function _createInsulin() internal returns (uint256 id) {
        BatchInput memory input = BatchInput({
            gtin: GTIN_INSULIN,
            lot: LOT_INSULIN,
            manufacturingDate: uint64(block.timestamp - 1 days),
            labelExpiry: labelExpiry,
            quantity: 4,
            serialRoot: serialRoot,
            imported: false,
            documentHash: keccak256("CoA-INS"),
            uri: "ipfs://insulin-batch"
        });
        vm.prank(manufacturer);
        id = batch.createBatch(input);
    }

    function _createParacetamol(uint256 quantity, bool imported) internal returns (uint256 id) {
        BatchInput memory input = BatchInput({
            gtin: GTIN_PARACETAMOL,
            lot: "PARA-2026-001",
            manufacturingDate: uint64(block.timestamp - 1 days),
            labelExpiry: labelExpiry,
            quantity: quantity,
            serialRoot: bytes32(0),
            imported: imported,
            documentHash: keccak256("CoA-PARA"),
            uri: ""
        });
        vm.prank(manufacturer);
        id = batch.createBatch(input);
    }

    function _release(uint256 id) internal {
        vm.prank(qcLab);
        batch.qcDecision(id, true, keccak256("QC-OK"));
    }

    function _send(address from, address to, uint256 id, uint256 amount) internal {
        vm.prank(from);
        batch.safeTransferFrom(from, to, id, amount, "");
    }

    function _report(uint64 start, uint64 end, int32 minT, int32 maxT, uint32 excursion, uint16 indicators)
        internal
        pure
        returns (ConditionReport memory r)
    {
        r.periodStart = start;
        r.periodEnd = end;
        r.minTempCx100 = minT;
        r.maxTempCx100 = maxT;
        r.mktCx100 = (minT + maxT) / 2;
        r.maxRhBp = 4000;
        r.excursionMinutes = excursion;
        r.indicatorFlags = indicators;
        r.evidenceHash = keccak256(abi.encode(start, end, minT, maxT));
    }

    function _proof(uint256 index) internal view returns (bytes32[] memory proof) {
        proof = new bytes32[](2);
        uint256 sibling = index ^ 1;
        proof[0] = leaves[sibling];
        proof[1] = index < 2 ? _hashPair(leaves[2], leaves[3]) : _hashPair(leaves[0], leaves[1]);
    }

    function _hashPair(bytes32 a, bytes32 b) internal pure returns (bytes32) {
        return a < b ? keccak256(abi.encode(a, b)) : keccak256(abi.encode(b, a));
    }
}
