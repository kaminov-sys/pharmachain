// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Script, console2} from "forge-std/Script.sol";
import {PharmaSetup} from "./PharmaSetup.sol";
import {
    ActorType,
    StorageClass,
    Segregation,
    StorageProfile,
    ConditionReport,
    BatchInput,
    Flags,
    DispatchInput,
    DispatchItem,
    InventoryPolicy,
    PolicyType,
    PlanType
} from "../src/PharmaTypes.sol";

/// @notice Deploys PharmaChain and seeds a demo national supply chain for the front end and the paper:
///         actors of every type, three products (cold-chain serialized insulin, imported paracetamol, narcotic
///         morphine), released batches, an order delivered by a refrigerated carrier with a signed handover,
///         a shipment still in transit, a dispensed box, a recalled lot, a policy and a committed plan.
///
/// Local (anvil, public test mnemonic):
///   forge script script/DeployDemo.s.sol --rpc-url http://127.0.0.1:8545 --broadcast \
///     --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80
/// Sepolia (deployer key in Foundry's encrypted keystore; demo actors from a throwaway DEMO_MNEMONIC in .env):
///   forge script script/DeployDemo.s.sol --rpc-url $SEPOLIA_RPC_URL --account deployer --broadcast --verify
/// The deployer becomes admin + regulator and funds each demo actor with DEMO_FUND_WEI (testnets only).
/// Output: deployments/<chainId>.json (addresses, deployment block, actors, demo batches, serial manifest).
contract DeployDemo is Script {
    string internal constant ANVIL_MNEMONIC = "test test test test test test test test test test test junk";

    uint64 internal constant GTIN_INSULIN = 3_400_000_000_017;
    uint64 internal constant GTIN_PARACETAMOL = 3_400_000_000_024;
    uint64 internal constant GTIN_MORPHINE = 3_400_000_000_031;
    uint32 internal constant CAPS_FULL = Flags.CAP_REFRIGERATED | Flags.CAP_CONTROLLED_ROOM | Flags.CAP_BELOW_30
        | Flags.CAP_HUMIDITY_CONTROL | Flags.CAP_LIGHT_PROTECTION;
    uint256 internal constant N_SERIALS = 8;

    struct Who {
        address addr;
        uint256 key;
    }

    PharmaSetup.Deployment internal d;
    address internal admin;
    Who internal manufacturer;
    Who internal qcLab;
    Who internal customs;
    Who internal distributor;
    Who internal centralSupply;
    Who internal coldCarrier;
    Who internal hospital;
    Who internal pharmacy;
    Who internal disposal;

    uint256 internal insulinId;
    uint256 internal paraId;
    uint256 internal paraRecalledId;
    uint256 internal morphineId;
    bytes32[N_SERIALS] internal serialHashes;
    bytes32 internal planHash;
    uint256 internal deployBlock;

    function run() external {
        deployBlock = block.number;
        string memory mnemonic = vm.envOr("DEMO_MNEMONIC", ANVIL_MNEMONIC);
        manufacturer = _who(mnemonic, 1);
        qcLab = _who(mnemonic, 2);
        customs = _who(mnemonic, 3);
        distributor = _who(mnemonic, 4);
        centralSupply = _who(mnemonic, 5);
        coldCarrier = _who(mnemonic, 6);
        hospital = _who(mnemonic, 7);
        pharmacy = _who(mnemonic, 8);
        disposal = _who(mnemonic, 9);

        _deployAndRegister();
        _products();
        _batches();
        _flows();
        _write();
    }

    // ------------------------------------------------------------------ steps

    function _deployAndRegister() internal {
        vm.startBroadcast();
        (, admin,) = vm.readCallers();
        d = PharmaSetup.deploy(admin);
        PharmaSetup.configure(d, admin);
        uint64 lic = uint64(block.timestamp + 1000 days);
        d.registry.registerActor(admin, ActorType.Regulator, 6_110_000_000_001, 0, lic, "ipfs://demo/regulator");
        d.registry.registerActor(manufacturer.addr, ActorType.Manufacturer, 6_110_000_000_002, CAPS_FULL | Flags.CAP_NARCOTICS, lic, "");
        d.registry.registerActor(qcLab.addr, ActorType.QCLab, 6_110_000_000_003, 0, lic, "");
        d.registry.registerActor(customs.addr, ActorType.Customs, 6_110_000_000_004, 0, lic, "");
        d.registry.registerActor(distributor.addr, ActorType.Distributor, 6_110_000_000_005, CAPS_FULL | Flags.CAP_NARCOTICS, lic, "");
        d.registry.registerActor(centralSupply.addr, ActorType.CentralSupply, 6_110_000_000_010, CAPS_FULL, lic, "");
        d.registry.registerActor(coldCarrier.addr, ActorType.Carrier, 6_110_000_000_011, CAPS_FULL | Flags.CAP_NARCOTICS, lic, "");
        d.registry.registerActor(hospital.addr, ActorType.HospitalPharmacy, 6_110_000_000_006, CAPS_FULL | Flags.CAP_NARCOTICS, lic, "");
        d.registry.registerActor(pharmacy.addr, ActorType.Pharmacy, 6_110_000_000_007, CAPS_FULL, lic, "");
        d.registry.registerActor(disposal.addr, ActorType.Disposal, 6_110_000_000_009, 0, lic, "");
        if (block.chainid != 31337) {
            uint256 fund = vm.envOr("DEMO_FUND_WEI", uint256(0.015 ether));
            address[9] memory all = [manufacturer.addr, qcLab.addr, customs.addr, distributor.addr, centralSupply.addr,
                coldCarrier.addr, hospital.addr, pharmacy.addr, disposal.addr];
            for (uint256 i; i < all.length; ++i) {
                if (all[i].balance < fund) payable(all[i]).transfer(fund - all[i].balance);
            }
        }
        vm.stopBroadcast();
    }

    function _products() internal {
        vm.startBroadcast(manufacturer.key);
        d.registry.registerProduct(GTIN_INSULIN, "Insulin glargine 100 IU/ml pen", keccak256("AMM-INS-2026"), _insulinProfile(), "");
        d.registry.registerProduct(GTIN_PARACETAMOL, "Paracetamol 500 mg x16", keccak256("AMM-PARA-2026"), _paracetamolProfile(), "");
        d.registry.registerProduct(GTIN_MORPHINE, "Morphine 10 mg/ml ampoule", keccak256("AMM-MOR-2026"), _morphineProfile(), "");
        vm.stopBroadcast();

        vm.startBroadcast();
        d.registry.approveProduct(GTIN_INSULIN);
        d.registry.approveProduct(GTIN_PARACETAMOL);
        d.registry.approveProduct(GTIN_MORPHINE);
        vm.stopBroadcast();
    }

    function _batches() internal {
        insulinId = d.batch.batchIdOf(GTIN_INSULIN, "INS-2026-001");
        bytes32[] memory leaves = new bytes32[](N_SERIALS);
        for (uint256 i; i < N_SERIALS; ++i) {
            serialHashes[i] = keccak256(bytes(_serial(i)));
            leaves[i] = d.batch.serialLeaf(insulinId, i, serialHashes[i]);
        }
        bytes32 root = _root(leaves);
        uint64 mfg = uint64(block.timestamp - 3 days);
        uint64 exp = uint64(block.timestamp + 730 days);

        vm.startBroadcast(manufacturer.key);
        d.batch.createBatch(BatchInput(GTIN_INSULIN, "INS-2026-001", mfg, exp, N_SERIALS, root, false, keccak256("CoA-INS-2026-001"), ""));
        paraId = d.batch.createBatch(BatchInput(GTIN_PARACETAMOL, "PARA-2026-014", mfg, exp, 5000, bytes32(0), true, keccak256("CoA-PARA-2026-014"), ""));
        paraRecalledId = d.batch.createBatch(BatchInput(GTIN_PARACETAMOL, "PARA-2026-009", mfg, exp, 1000, bytes32(0), false, keccak256("CoA-PARA-2026-009"), ""));
        morphineId = d.batch.createBatch(BatchInput(GTIN_MORPHINE, "MOR-2026-003", mfg, exp, 200, bytes32(0), false, keccak256("CoA-MOR-2026-003"), ""));
        vm.stopBroadcast();

        vm.startBroadcast(qcLab.key);
        d.batch.qcDecision(insulinId, true, keccak256("QC-INS-2026-001"));
        d.batch.qcDecision(paraId, true, keccak256("QC-PARA-2026-014"));
        d.batch.qcDecision(paraRecalledId, true, keccak256("QC-PARA-2026-009"));
        d.batch.qcDecision(morphineId, true, keccak256("QC-MOR-2026-003"));
        vm.stopBroadcast();

        vm.startBroadcast(customs.key);
        d.batch.customsClear(paraId, keccak256("DUM-2026-118734"));
        vm.stopBroadcast();
    }

    function _flows() internal {
        // manufacturer -> regional distributor
        vm.startBroadcast(manufacturer.key);
        d.batch.safeTransferFrom(manufacturer.addr, distributor.addr, insulinId, N_SERIALS, "");
        d.batch.safeTransferFrom(manufacturer.addr, distributor.addr, paraId, 3000, "");
        d.batch.safeTransferFrom(manufacturer.addr, distributor.addr, morphineId, 100, "");
        vm.stopBroadcast();

        // distributor cold-room evidence for the last 24 h (NFC logger label: 2.6 .. 6.8 C, MKT 4.9 C)
        vm.startBroadcast(distributor.key);
        d.batch.recordCondition(insulinId, _report(uint64(block.timestamp - 1 days), uint64(block.timestamp - 60), 260, 680, 0, "cold-room-day-1"));
        vm.stopBroadcast();

        // hospital inventory policy (from pharmaopt: (s,S) for insulin) and central-supply routing plan
        vm.startBroadcast(hospital.key);
        d.logistics.setPolicy(
            GTIN_INSULIN,
            InventoryPolicy(PolicyType.MinMaxSS, 5, 20, 15, 0, 3, 3, keccak256("pharmaopt:sS:insulin:z=2.33"))
        );
        vm.stopBroadcast();

        planHash = keccak256("pharmaopt-demo-plan:routing:2026-12-08");
        vm.startBroadcast(centralSupply.key);
        d.logistics.commitPlan(planHash, PlanType.Routing, uint64(block.timestamp), uint64(block.timestamp + 2 days), "ipfs://demo/plan-routing");
        vm.stopBroadcast();

        // hospital order -> accepted -> dispatched by the refrigerated carrier -> checkpoint -> delivered
        uint256 orderId = _placeOrder(hospital.key, distributor.addr, GTIN_INSULIN, 4, GTIN_PARACETAMOL, 500);
        vm.startBroadcast(distributor.key);
        d.logistics.acceptOrder(orderId);
        DispatchItem[] memory items = new DispatchItem[](2);
        items[0] = DispatchItem(insulinId, 4);
        items[1] = DispatchItem(paraId, 500);
        uint256 shipmentId = d.logistics.dispatch(DispatchInput(hospital.addr, coldCarrier.addr, orderId, bytes32(uint256(361_100_000_000_000_017)), planHash, items));
        vm.stopBroadcast();

        vm.startBroadcast(coldCarrier.key);
        d.logistics.checkpoint(shipmentId, 6_110_000_000_005, keccak256("pickup-scan"));
        vm.stopBroadcast();

        ConditionReport memory transit = _report(uint64(block.timestamp), uint64(block.timestamp), 310, 640, 0, "transit-logger");
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(coldCarrier.key, d.logistics.handoverDigest(shipmentId, transit, hospital.addr));
        vm.startBroadcast(hospital.key);
        d.logistics.deliver(shipmentId, transit, abi.encodePacked(r, s, v));
        // dispense box #0 to a patient (serial proof from the manifest)
        d.batch.dispense(insulinId, 0, serialHashes[0], _proof(0));
        // stock (3) is now below s = 5: emit a reorder signal for the planner
        uint256[] memory ids = new uint256[](1);
        ids[0] = insulinId;
        d.logistics.signalReorder(hospital.addr, GTIN_INSULIN, ids);
        vm.stopBroadcast();

        // community pharmacy order still in transit
        uint256 order2 = _placeOrder(pharmacy.key, distributor.addr, GTIN_PARACETAMOL, 200, 0, 0);
        vm.startBroadcast(distributor.key);
        d.logistics.acceptOrder(order2);
        DispatchItem[] memory items2 = new DispatchItem[](1);
        items2[0] = DispatchItem(paraId, 200);
        d.logistics.dispatch(DispatchInput(pharmacy.addr, coldCarrier.addr, order2, bytes32(uint256(361_100_000_000_000_024)), bytes32(0), items2));
        vm.stopBroadcast();

        // regulator recalls a paracetamol lot (dissolution failure in post-market testing)
        vm.startBroadcast();
        d.batch.recall(paraRecalledId, "DISSOLUTION_OOS");
        vm.stopBroadcast();
    }

    function _placeOrder(uint256 key, address seller, uint64 g1, uint64 q1, uint64 g2, uint64 q2) internal returns (uint256 id) {
        uint256 n = g2 == 0 ? 1 : 2;
        uint64[] memory gtins = new uint64[](n);
        uint64[] memory qty = new uint64[](n);
        gtins[0] = g1;
        qty[0] = q1;
        if (n == 2) {
            gtins[1] = g2;
            qty[1] = q2;
        }
        vm.startBroadcast(key);
        id = d.logistics.placeOrder(seller, gtins, qty, uint64(block.timestamp + 3 days), keccak256("tender-2026-DA-17"));
        vm.stopBroadcast();
    }

    // ------------------------------------------------------------------ output

    function _write() internal {
        string memory a = "actors";
        vm.serializeAddress(a, "regulator", admin);
        vm.serializeAddress(a, "manufacturer", manufacturer.addr);
        vm.serializeAddress(a, "qcLab", qcLab.addr);
        vm.serializeAddress(a, "customs", customs.addr);
        vm.serializeAddress(a, "distributor", distributor.addr);
        vm.serializeAddress(a, "centralSupply", centralSupply.addr);
        vm.serializeAddress(a, "coldCarrier", coldCarrier.addr);
        vm.serializeAddress(a, "hospital", hospital.addr);
        vm.serializeAddress(a, "pharmacy", pharmacy.addr);
        string memory actors = vm.serializeAddress(a, "disposal", disposal.addr);

        string memory c = "contracts";
        vm.serializeAddress(c, "accessManager", address(d.manager));
        vm.serializeAddress(c, "registry", address(d.registry));
        vm.serializeAddress(c, "batch", address(d.batch));
        string memory contracts = vm.serializeAddress(c, "logistics", address(d.logistics));

        string memory b = "batches";
        vm.serializeString(b, "insulin", vm.toString(insulinId));
        vm.serializeString(b, "paracetamol", vm.toString(paraId));
        vm.serializeString(b, "paracetamolRecalled", vm.toString(paraRecalledId));
        string memory batches = vm.serializeString(b, "morphine", vm.toString(morphineId));

        string[] memory serials = new string[](N_SERIALS);
        for (uint256 i; i < N_SERIALS; ++i) {
            serials[i] = _serial(i);
        }

        string memory o = "out";
        vm.serializeUint(o, "chainId", block.chainid);
        vm.serializeUint(o, "deployBlock", deployBlock);
        vm.serializeString(o, "contracts", contracts);
        vm.serializeString(o, "actors", actors);
        vm.serializeString(o, "batches", batches);
        vm.serializeBytes32(o, "demoPlanHash", planHash);
        string memory json = vm.serializeString(o, "insulinSerials", serials);
        string memory path = string.concat(vm.projectRoot(), "/deployments/", vm.toString(block.chainid), ".json");
        vm.writeJson(json, path);
        console2.log("Deployment written to", path);
        console2.log("PharmaRegistry :", address(d.registry));
        console2.log("PharmaBatch    :", address(d.batch));
        console2.log("PharmaLogistics:", address(d.logistics));
    }

    // ------------------------------------------------------------------ helpers

    function _who(string memory mnemonic, uint32 index) internal returns (Who memory w) {
        w.key = vm.deriveKey(mnemonic, index);
        w.addr = vm.rememberKey(w.key);
    }

    function _serial(uint256 i) internal pure returns (string memory) {
        return string.concat("INS-2026-001/SN", vm.toString(100_001 + i));
    }

    /// @dev Merkle root with sorted pair hashing (OpenZeppelin MerkleProof), leaves in index order, size 2^k.
    function _root(bytes32[] memory level) internal pure returns (bytes32) {
        uint256 n = level.length;
        while (n > 1) {
            for (uint256 i; i < n / 2; ++i) {
                level[i] = _hashPair(level[2 * i], level[2 * i + 1]);
            }
            n /= 2;
        }
        return level[0];
    }

    function _proof(uint256 index) internal view returns (bytes32[] memory proof) {
        bytes32[] memory level = new bytes32[](N_SERIALS);
        for (uint256 i; i < N_SERIALS; ++i) {
            level[i] = d.batch.serialLeaf(insulinId, i, serialHashes[i]);
        }
        proof = new bytes32[](3); // log2(8)
        uint256 n = N_SERIALS;
        uint256 k;
        while (n > 1) {
            proof[k++] = level[index ^ 1];
            for (uint256 i; i < n / 2; ++i) {
                level[i] = _hashPair(level[2 * i], level[2 * i + 1]);
            }
            index /= 2;
            n /= 2;
        }
    }

    function _hashPair(bytes32 x, bytes32 y) internal pure returns (bytes32) {
        return x < y ? keccak256(abi.encode(x, y)) : keccak256(abi.encode(y, x));
    }

    function _report(uint64 start, uint64 end, int32 minT, int32 maxT, uint32 excursion, string memory tag)
        internal
        pure
        returns (ConditionReport memory r)
    {
        r.periodStart = start;
        r.periodEnd = end;
        r.minTempCx100 = minT;
        r.maxTempCx100 = maxT;
        r.mktCx100 = (minT + maxT) / 2;
        r.maxRhBp = 4500;
        r.excursionMinutes = excursion;
        r.evidenceHash = keccak256(bytes(tag));
    }

    function _insulinProfile() internal pure returns (StorageProfile memory p) {
        p.storageClass = StorageClass.Refrigerated;
        p.segregation = Segregation.Standard;
        p.minTempCx100 = 200;
        p.maxTempCx100 = 800;
        p.minExcursionTempCx100 = 0;
        p.maxExcursionTempCx100 = 2500;
        p.maxRhBp = 10_000;
        p.torBudgetMinutes = 120;
        p.shelfLifeLossPerTorMinute = 600;
        p.inUseShelfLifeHours = 28 * 24;
        p.deltaHJPerMol = 83_144;
        p.handlingFlags = Flags.HANDLING_FREEZE_SENSITIVE | Flags.HANDLING_LIGHT_SENSITIVE | Flags.HANDLING_HAS_MKT_LIMIT;
        p.mktLimitCx100 = 800;
    }

    function _paracetamolProfile() internal pure returns (StorageProfile memory p) {
        p.storageClass = StorageClass.ControlledRoom;
        p.minTempCx100 = 1500;
        p.maxTempCx100 = 2500;
        p.maxExcursionTempCx100 = 3000;
        p.maxRhBp = 6500;
        p.torBudgetMinutes = 1440;
        p.handlingFlags = Flags.HANDLING_HUMIDITY_SENSITIVE;
    }

    function _morphineProfile() internal pure returns (StorageProfile memory p) {
        p.storageClass = StorageClass.ControlledRoom;
        p.segregation = Segregation.Narcotic;
        p.minTempCx100 = 1500;
        p.maxTempCx100 = 2500;
        p.maxExcursionTempCx100 = 3000;
        p.maxRhBp = 10_000;
        p.torBudgetMinutes = 1440;
        p.handlingFlags = Flags.HANDLING_TAMPER_SEAL;
    }
}
