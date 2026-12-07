// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ERC1155} from "@openzeppelin/contracts/token/ERC1155/ERC1155.sol";
import {ERC1155Supply} from "@openzeppelin/contracts/token/ERC1155/extensions/ERC1155Supply.sol";
import {AccessManaged} from "@openzeppelin/contracts/access/manager/AccessManaged.sol";
import {MerkleProof} from "@openzeppelin/contracts/utils/cryptography/MerkleProof.sol";
import {IPharmaRegistry} from "./interfaces/IPharmaRegistry.sol";
import {IPharmaComplianceModule} from "./interfaces/IPharmaComplianceModule.sol";
import {
    ActorType,
    ProductStatus,
    BatchState,
    StorageProfile,
    ConditionReport,
    BatchInput,
    Batch,
    HolderCondition,
    Flags
} from "./PharmaTypes.sol";

/// @title PharmaBatch
/// @notice Tokenized medicine batches. Each batch (GTIN + lot) is an ERC-1155 id; balances are units in custody.
///         Every transfer between holders passes a compliance engine (licences, batch state, recall, expiry,
///         storage conditions, certified capabilities, customs, plus pluggable modules). Individual boxes are
///         verified with a Merkle root of serials and dispensed once through a 1-bit-per-box bitmap, which
///         exposes cloned serial numbers.
/// @dev Storage conditions are tracked per (batch, holder). When units move, the receiver inherits the worst
///      history of the two holders (conservative, because ERC-1155 balances of the same id are fungible).
contract PharmaBatch is ERC1155Supply, AccessManaged {
    uint256 public constant MAX_MODULES = 8;

    IPharmaRegistry public registry;
    uint256 public ruleMask = Flags.ALL_RULES;
    IPharmaComplianceModule[] private _modules;

    mapping(uint256 batchId => Batch) private _batches;
    mapping(uint256 batchId => string) private _uris;
    mapping(uint256 batchId => mapping(address holder => HolderCondition)) private _conditions;
    mapping(uint256 batchId => mapping(uint256 word => uint256 bits)) private _dispensedBitmap;

    /// @notice PharmaLogistics contract: may move reserved units at delivery and record transit conditions.
    address public logistics;
    /// @notice Units reserved for an in-transit shipment (still owned by the sender, not spendable).
    mapping(uint256 batchId => mapping(address holder => uint256)) public reservedOf;

    /// @notice Mass-balance counters: totalSupply(id) == minted - dispensed - destroyed.
    mapping(uint256 batchId => uint256) public mintedOf;
    mapping(uint256 batchId => uint256) public dispensedOf;
    mapping(uint256 batchId => uint256) public destroyedOf;

    event BatchCreated(
        uint256 indexed batchId,
        uint64 indexed gtin,
        address indexed manufacturer,
        string lot,
        uint256 quantity,
        uint64 labelExpiry,
        bytes32 serialRoot,
        bool imported
    );
    event QcDecision(uint256 indexed batchId, address indexed lab, bool released, bytes32 certificateHash);
    event Quarantined(uint256 indexed batchId, address indexed by, bytes32 reason);
    event CustomsCleared(uint256 indexed batchId, address indexed by, bytes32 declarationHash);
    event Recalled(uint256 indexed batchId, address indexed by, bytes32 reason);
    event ConditionRecorded(
        uint256 indexed batchId, address indexed holder, ConditionReport report, uint32 torUsedMinutes, bool breached
    );
    event ConditionBreach(uint256 indexed batchId, address indexed holder, bytes32 reason);
    event ConditionBreachCleared(uint256 indexed batchId, address indexed holder, bytes32 evidenceHash);
    event Dispensed(uint256 indexed batchId, address indexed dispenser, uint256 serialIndex, bytes32 serialHash);
    event DispensedBulk(uint256 indexed batchId, address indexed dispenser, uint256 amount);
    event SerialCloneAlert(uint256 indexed batchId, uint256 indexed serialIndex, address indexed scannedBy);
    event Destroyed(uint256 indexed batchId, address indexed by, uint256 amount, bytes32 certificateHash);
    event RuleMaskChanged(uint256 ruleMask);
    event ModuleAdded(address indexed module);
    event ModuleRemoved(address indexed module);
    event RegistryChanged(address indexed registry);
    event LogisticsChanged(address indexed logistics);
    event Reserved(uint256 indexed batchId, address indexed holder, uint256 amount);
    event ReservationReleased(uint256 indexed batchId, address indexed holder, uint256 amount);

    error TransferNotCompliant(uint256 batchId, bytes32 reason);
    error NotActive(address account);
    error UnknownBatch(uint256 batchId);
    error BatchExists(uint256 batchId);
    error ProductNotApproved(uint64 gtin);
    error NotProductManufacturer(uint64 gtin, address caller);
    error InvalidBatchInput(bytes32 reason);
    error InvalidState(uint256 batchId, BatchState state);
    error AlreadyRecalled(uint256 batchId);
    error NotImported(uint256 batchId);
    error NotHolder(uint256 batchId, address account);
    error InvalidReport(bytes32 reason);
    error NotSerialized(uint256 batchId);
    error SerializedBatch(uint256 batchId);
    error InvalidSerialProof(uint256 batchId, uint256 serialIndex);
    error SerialIndexOutOfRange(uint256 batchId, uint256 serialIndex);
    error NotDispensable(uint256 batchId, bytes32 reason);
    error TooManyModules();
    error ModuleNotFound(address module);
    error ZeroAddress();
    error InsufficientAvailable(uint256 batchId, address holder);

    constructor(address initialAuthority, IPharmaRegistry registry_) ERC1155("") AccessManaged(initialAuthority) {
        if (address(registry_) == address(0)) revert ZeroAddress();
        registry = registry_;
        emit RegistryChanged(address(registry_));
    }

    modifier onlyActive() {
        if (!registry.isActive(msg.sender)) revert NotActive(msg.sender);
        _;
    }

    // ---------------------------------------------------------------------
    // Batch lifecycle
    // ---------------------------------------------------------------------

    /// @notice Deterministic batch id from GS1 GTIN and lot number.
    function batchIdOf(uint64 gtin, string memory lot) public pure returns (uint256) {
        return uint256(keccak256(abi.encode(gtin, lot)));
    }

    /// @notice A licensed manufacturer creates a batch of one of its approved products and receives all units.
    function createBatch(BatchInput calldata input) external restricted onlyActive returns (uint256 batchId) {
        (address manufacturer, ProductStatus pStatus) = registry.productCore(input.gtin);
        if (pStatus != ProductStatus.Approved) revert ProductNotApproved(input.gtin);
        if (manufacturer != msg.sender) revert NotProductManufacturer(input.gtin, msg.sender);
        if (input.quantity == 0) revert InvalidBatchInput("QUANTITY");
        if (bytes(input.lot).length == 0) revert InvalidBatchInput("LOT");
        if (input.labelExpiry <= block.timestamp || input.labelExpiry <= input.manufacturingDate) {
            revert InvalidBatchInput("EXPIRY");
        }
        if (input.manufacturingDate > block.timestamp) revert InvalidBatchInput("MFG_DATE");

        batchId = batchIdOf(input.gtin, input.lot);
        Batch storage b = _batches[batchId];
        if (b.state != BatchState.None) revert BatchExists(batchId);

        b.gtin = input.gtin;
        b.manufacturer = msg.sender;
        b.state = BatchState.Created;
        b.imported = input.imported;
        b.manufacturingDate = input.manufacturingDate;
        b.labelExpiry = input.labelExpiry;
        b.serialRoot = input.serialRoot;
        b.documentHash = input.documentHash;
        b.lot = input.lot;
        _uris[batchId] = input.uri;
        mintedOf[batchId] = input.quantity;

        emit BatchCreated(
            batchId, input.gtin, msg.sender, input.lot, input.quantity, input.labelExpiry, input.serialRoot, input.imported
        );
        _mint(msg.sender, batchId, input.quantity, "");
    }

    /// @notice QC laboratory releases or rejects a created (or quarantined) batch.
    function qcDecision(uint256 batchId, bool passed, bytes32 certificateHash) external restricted onlyActive {
        Batch storage b = _existing(batchId);
        if (b.state != BatchState.Created && b.state != BatchState.Quarantined) revert InvalidState(batchId, b.state);
        b.state = passed ? BatchState.Released : BatchState.Rejected;
        emit QcDecision(batchId, msg.sender, passed, certificateHash);
    }

    /// @notice Block a released batch everywhere pending investigation.
    function quarantine(uint256 batchId, bytes32 reason) external restricted {
        Batch storage b = _existing(batchId);
        if (b.state != BatchState.Released) revert InvalidState(batchId, b.state);
        b.state = BatchState.Quarantined;
        emit Quarantined(batchId, msg.sender, reason);
    }

    /// @notice Customs clearance for imported batches (required before they circulate).
    function customsClear(uint256 batchId, bytes32 declarationHash) external restricted onlyActive {
        Batch storage b = _existing(batchId);
        if (!b.imported) revert NotImported(batchId);
        b.customsCleared = true;
        emit CustomsCleared(batchId, msg.sender, declarationHash);
    }

    /// @notice One-transaction recall: every holder is frozen; units may only go back to the manufacturer or to disposal.
    function recall(uint256 batchId, bytes32 reason) external restricted {
        Batch storage b = _existing(batchId);
        if (b.recalled) revert AlreadyRecalled(batchId);
        b.recalled = true;
        emit Recalled(batchId, msg.sender, reason);
    }

    // ---------------------------------------------------------------------
    // Storage conditions
    // ---------------------------------------------------------------------

    /// @notice A holder records storage-condition evidence for its units of a batch (scan + NFC label + indicators).
    /// @dev Evaluated against the product's storage profile. Excursion minutes consume the time-out-of-range budget
    ///      and shorten the effective expiry; any hard-limit violation marks the holder's units as breached.
    function recordCondition(uint256 batchId, ConditionReport calldata report) external onlyActive {
        Batch storage b = _existing(batchId);
        if (balanceOf(msg.sender, batchId) == 0) revert NotHolder(batchId, msg.sender);
        _validateReport(report);
        HolderCondition storage c = _conditions[batchId][msg.sender];
        if (report.periodStart < c.lastReportEnd) revert InvalidReport("OVERLAP");
        c.lastReportEnd = report.periodEnd;
        _applyCondition(batchId, b.gtin, msg.sender, report, bytes32(0));
    }

    /// @notice Transit evidence handed over at delivery (carrier-signed NFC logger dump + indicators), applied to the
    ///         receiver's units by PharmaLogistics after the custody transfer.
    /// @param custodyGap true when the evidence does not cover the whole custody window of a cold-chain product
    function recordTransitCondition(uint256 batchId, address holder, ConditionReport calldata report, bool custodyGap)
        external
        restricted
    {
        Batch storage b = _existing(batchId);
        _validateReport(report);
        _applyCondition(batchId, b.gtin, holder, report, custodyGap ? bytes32("CUSTODY_GAP") : bytes32(0));
    }

    /// @notice Quality decision after investigation (e.g. lab test) that a holder's units remain usable.
    function clearConditionBreach(uint256 batchId, address holder, bytes32 evidenceHash) external restricted {
        _existing(batchId);
        _conditions[batchId][holder].breached = false;
        emit ConditionBreachCleared(batchId, holder, evidenceHash);
    }

    // ---------------------------------------------------------------------
    // Dispensing, verification, destruction
    // ---------------------------------------------------------------------

    /// @notice Dispense one serialized box to a patient/care unit. A box already dispensed raises a clone alert.
    /// @return dispensed false when the serial had already been dispensed (clone detected, nothing burned)
    function dispense(uint256 batchId, uint256 serialIndex, bytes32 serialHash, bytes32[] calldata proof)
        external
        restricted
        onlyActive
        returns (bool dispensed)
    {
        Batch storage b = _existing(batchId);
        if (b.serialRoot == bytes32(0)) revert NotSerialized(batchId);
        if (serialIndex >= mintedOf[batchId]) revert SerialIndexOutOfRange(batchId, serialIndex);
        if (!MerkleProof.verifyCalldata(proof, b.serialRoot, serialLeaf(batchId, serialIndex, serialHash))) {
            revert InvalidSerialProof(batchId, serialIndex);
        }
        _requireDispensable(batchId, b, msg.sender);

        uint256 word = serialIndex >> 8;
        uint256 mask = uint256(1) << (serialIndex & 0xff);
        uint256 bits = _dispensedBitmap[batchId][word];
        if (bits & mask != 0) {
            emit SerialCloneAlert(batchId, serialIndex, msg.sender);
            return false;
        }
        _dispensedBitmap[batchId][word] = bits | mask;
        dispensedOf[batchId] += 1;
        emit Dispensed(batchId, msg.sender, serialIndex, serialHash);
        _burn(msg.sender, batchId, 1);
        return true;
    }

    /// @notice Dispense units of a non-serialized batch (e.g. bulk issue to a care unit).
    function dispenseBulk(uint256 batchId, uint256 amount) external restricted onlyActive {
        Batch storage b = _existing(batchId);
        if (b.serialRoot != bytes32(0)) revert SerializedBatch(batchId);
        _requireDispensable(batchId, b, msg.sender);
        dispensedOf[batchId] += amount;
        emit DispensedBulk(batchId, msg.sender, amount);
        _burn(msg.sender, batchId, amount);
    }

    /// @notice Certified destruction of units held by a disposal contractor.
    function destroy(uint256 batchId, uint256 amount, bytes32 certificateHash) external restricted onlyActive {
        _existing(batchId);
        destroyedOf[batchId] += amount;
        emit Destroyed(batchId, msg.sender, amount, certificateHash);
        _burn(msg.sender, batchId, amount);
    }

    /// @notice Public verification of a box (patient / pharmacist scan). Read-only, free to call.
    function verifyUnit(uint256 batchId, uint256 serialIndex, bytes32 serialHash, bytes32[] calldata proof)
        external
        view
        returns (bool genuine, bool alreadyDispensed, bool recalled, BatchState state, uint64 labelExpiry)
    {
        Batch storage b = _batches[batchId];
        if (b.state == BatchState.None || b.serialRoot == bytes32(0) || serialIndex >= mintedOf[batchId]) {
            return (false, false, false, b.state, b.labelExpiry);
        }
        genuine = MerkleProof.verifyCalldata(proof, b.serialRoot, serialLeaf(batchId, serialIndex, serialHash));
        alreadyDispensed = isDispensed(batchId, serialIndex);
        return (genuine, alreadyDispensed, b.recalled, b.state, b.labelExpiry);
    }

    /// @notice Leaf format (compatible with OpenZeppelin's StandardMerkleTree double hashing).
    function serialLeaf(uint256 batchId, uint256 serialIndex, bytes32 serialHash) public pure returns (bytes32) {
        return keccak256(bytes.concat(keccak256(abi.encode(batchId, serialIndex, serialHash))));
    }

    function isDispensed(uint256 batchId, uint256 serialIndex) public view returns (bool) {
        return _dispensedBitmap[batchId][serialIndex >> 8] & (uint256(1) << (serialIndex & 0xff)) != 0;
    }

    // ---------------------------------------------------------------------
    // Logistics hooks (PharmaLogistics only)
    // ---------------------------------------------------------------------

    /// @notice Reserve a holder's units for a dispatched shipment so they cannot be spent twice.
    function reserve(address holder, uint256 batchId, uint256 amount) external restricted {
        _existing(batchId);
        uint256 reserved = reservedOf[batchId][holder];
        if (balanceOf(holder, batchId) < reserved + amount) revert InsufficientAvailable(batchId, holder);
        reservedOf[batchId][holder] = reserved + amount;
        emit Reserved(batchId, holder, amount);
    }

    /// @notice Release a reservation (shipment rejected or cancelled).
    function release(address holder, uint256 batchId, uint256 amount) external restricted {
        reservedOf[batchId][holder] -= amount;
        emit ReservationReleased(batchId, holder, amount);
    }

    /// @notice Delivery: move reserved units to the receiver. The full compliance engine still applies.
    function logisticsTransfer(address from, address to, uint256 batchId, uint256 amount) external restricted {
        reservedOf[batchId][from] -= amount;
        emit ReservationReleased(batchId, from, amount);
        _safeTransferFrom(from, to, batchId, amount, "");
    }

    function setLogistics(address newLogistics) external restricted {
        logistics = newLogistics;
        emit LogisticsChanged(newLogistics);
    }

    // ---------------------------------------------------------------------
    // Compliance administration (regulator)
    // ---------------------------------------------------------------------

    function setRuleMask(uint256 newMask) external restricted {
        ruleMask = newMask & Flags.ALL_RULES;
        emit RuleMaskChanged(ruleMask);
    }

    function addModule(IPharmaComplianceModule module) external restricted {
        if (address(module) == address(0)) revert ZeroAddress();
        if (_modules.length >= MAX_MODULES) revert TooManyModules();
        _modules.push(module);
        emit ModuleAdded(address(module));
    }

    function removeModule(IPharmaComplianceModule module) external restricted {
        uint256 n = _modules.length;
        for (uint256 i; i < n; ++i) {
            if (address(_modules[i]) == address(module)) {
                _modules[i] = _modules[n - 1];
                _modules.pop();
                emit ModuleRemoved(address(module));
                return;
            }
        }
        revert ModuleNotFound(address(module));
    }

    function setRegistry(IPharmaRegistry newRegistry) external restricted {
        if (address(newRegistry) == address(0)) revert ZeroAddress();
        registry = newRegistry;
        emit RegistryChanged(address(newRegistry));
    }

    // ---------------------------------------------------------------------
    // Views
    // ---------------------------------------------------------------------

    function getBatch(uint256 batchId) external view returns (Batch memory) {
        return _batches[batchId];
    }

    function gtinOf(uint256 batchId) external view returns (uint64) {
        return _batches[batchId].gtin;
    }

    /// @notice Units a holder can spend now (balance minus in-transit reservations).
    function availableOf(address holder, uint256 batchId) external view returns (uint256) {
        return balanceOf(holder, batchId) - reservedOf[batchId][holder];
    }

    function conditionOf(uint256 batchId, address holder) external view returns (HolderCondition memory) {
        return _conditions[batchId][holder];
    }

    function modules() external view returns (IPharmaComplianceModule[] memory) {
        return _modules;
    }

    /// @notice Label expiry shortened by the excursions this holder's units went through (dynamic expiry).
    function effectiveExpiry(uint256 batchId, address holder) public view returns (uint64) {
        Batch storage b = _batches[batchId];
        uint256 loss = uint256(_conditions[batchId][holder].torUsedMinutes)
            * registry.storageProfileOf(b.gtin).shelfLifeLossPerTorMinute;
        // forge-lint: disable-next-line(unsafe-typecast) -- loss < labelExpiry (a uint64) on this branch
        return loss >= b.labelExpiry ? 0 : b.labelExpiry - uint64(loss);
    }

    /// @notice Dry-run of the compliance engine for a prospective transfer (used by the DApp before sending).
    function checkTransfer(address from, address to, uint256 batchId, uint256 amount)
        external
        view
        returns (bool ok, bytes32 reason)
    {
        return _checkTransfer(msg.sender, from, to, batchId, amount);
    }

    function uri(uint256 batchId) public view override returns (string memory) {
        return _uris[batchId];
    }

    // ---------------------------------------------------------------------
    // Internal
    // ---------------------------------------------------------------------

    function _update(address from, address to, uint256[] memory ids, uint256[] memory values) internal override {
        bool isTransfer = from != address(0) && to != address(0);
        // Reserved (in-transit) units can only be moved by PharmaLogistics at delivery.
        if (from != address(0) && _msgSender() != logistics) {
            for (uint256 i; i < ids.length; ++i) {
                if (balanceOf(from, ids[i]) < values[i] + reservedOf[ids[i]][from]) {
                    revert InsufficientAvailable(ids[i], from);
                }
            }
        }
        if (isTransfer) {
            for (uint256 i; i < ids.length; ++i) {
                (bool ok, bytes32 reason) = _checkTransfer(_msgSender(), from, to, ids[i], values[i]);
                if (!ok) revert TransferNotCompliant(ids[i], reason);
            }
        }
        super._update(from, to, ids, values);
        if (isTransfer) {
            for (uint256 i; i < ids.length; ++i) {
                _inheritCondition(ids[i], from, to);
            }
        }
    }

    function _checkTransfer(address operator, address from, address to, uint256 batchId, uint256 amount)
        internal
        view
        returns (bool, bytes32)
    {
        Batch storage b = _batches[batchId];
        if (b.state == BatchState.None) return (false, "UNKNOWN_BATCH");
        uint256 rules = ruleMask;
        bool toDisposal = registry.actorTypeOf(to) == ActorType.Disposal;
        bool recallReturn = b.recalled && to == b.manufacturer;

        if (rules & Flags.RULE_ACTOR_STATUS != 0) {
            if (!registry.isActive(from)) return (false, "SENDER_INACTIVE");
            if (!registry.isActive(to)) return (false, "RECEIVER_INACTIVE");
        }
        // Recall is always enforced.
        if (b.recalled && !toDisposal && !recallReturn) return (false, "RECALLED");
        if (!toDisposal && !recallReturn) {
            if (rules & Flags.RULE_BATCH_STATE != 0 && b.state != BatchState.Released) return (false, "NOT_RELEASED");
            if (rules & Flags.RULE_CUSTOMS != 0 && b.imported && !b.customsCleared) return (false, "CUSTOMS_PENDING");
            if (rules & Flags.RULE_EXPIRY != 0 && effectiveExpiry(batchId, from) <= block.timestamp) {
                return (false, "EXPIRED");
            }
            if (rules & Flags.RULE_CONDITION != 0 && _conditions[batchId][from].breached) {
                return (false, "CONDITION_BREACH");
            }
            if (rules & Flags.RULE_CAPABILITY != 0) {
                uint32 required = registry.requiredCapabilities(b.gtin);
                if (registry.capabilitiesOf(to) & required != required) return (false, "RECEIVER_CAPABILITY");
            }
        }
        uint256 n = _modules.length;
        for (uint256 i; i < n; ++i) {
            (bool ok, bytes32 reason) = _modules[i].check(operator, from, to, batchId, amount);
            if (!ok) return (false, reason);
        }
        return (true, bytes32(0));
    }

    /// @dev Receiver inherits the worst storage history (fungible units of the same batch merge).
    function _inheritCondition(uint256 batchId, address from, address to) internal {
        HolderCondition storage src = _conditions[batchId][from];
        HolderCondition storage dst = _conditions[batchId][to];
        if (src.torUsedMinutes > dst.torUsedMinutes) dst.torUsedMinutes = src.torUsedMinutes;
        if (src.breached && !dst.breached) dst.breached = true;
    }

    function _requireDispensable(uint256 batchId, Batch storage b, address holder) internal view {
        if (b.recalled) revert NotDispensable(batchId, "RECALLED");
        if (b.state != BatchState.Released) revert NotDispensable(batchId, "NOT_RELEASED");
        if (_conditions[batchId][holder].breached) revert NotDispensable(batchId, "CONDITION_BREACH");
        if (effectiveExpiry(batchId, holder) <= block.timestamp) revert NotDispensable(batchId, "EXPIRED");
    }

    function _validateReport(ConditionReport calldata report) internal view {
        if (report.periodEnd < report.periodStart || report.periodEnd > block.timestamp) revert InvalidReport("PERIOD");
        if (report.minTempCx100 > report.maxTempCx100) revert InvalidReport("TEMP_ORDER");
        if (report.maxRhBp > 10_000) revert InvalidReport("RH");
    }

    /// @dev Evaluate a report against the product profile, consume the excursion budget, flag breaches.
    function _applyCondition(
        uint256 batchId,
        uint64 gtin,
        address holder,
        ConditionReport calldata report,
        bytes32 forcedReason
    ) internal {
        HolderCondition storage c = _conditions[batchId][holder];
        StorageProfile memory profile = registry.storageProfileOf(gtin);
        bytes32 reason = forcedReason != bytes32(0) ? forcedReason : _evaluate(profile, report);

        uint256 tor = uint256(c.torUsedMinutes) + report.excursionMinutes;
        if (tor > type(uint32).max) tor = type(uint32).max;
        // forge-lint: disable-next-line(unsafe-typecast) -- capped at type(uint32).max just above
        c.torUsedMinutes = uint32(tor);
        if (reason == bytes32(0) && report.excursionMinutes > 0 && tor > profile.torBudgetMinutes) {
            reason = "TOR_BUDGET";
        }
        if (reason != bytes32(0) && !c.breached) {
            c.breached = true;
            emit ConditionBreach(batchId, holder, reason);
        }
        emit ConditionRecorded(batchId, holder, report, c.torUsedMinutes, c.breached);
    }

    function _evaluate(StorageProfile memory p, ConditionReport calldata r) internal pure returns (bytes32) {
        uint16 ind = r.indicatorFlags;
        uint16 h = p.handlingFlags;
        if (ind & Flags.IND_TTI_LIMIT != 0) return "TTI_LIMIT";
        if (ind & Flags.IND_TAMPER_BROKEN != 0) return "TAMPER";
        if (h & Flags.HANDLING_FREEZE_SENSITIVE != 0 && (ind & Flags.IND_FREEZE_TRIPPED != 0 || r.minTempCx100 <= 0)) {
            return "FROZEN";
        }
        if (h & Flags.HANDLING_SHOCK_SENSITIVE != 0 && ind & Flags.IND_SHOCK_TRIPPED != 0) return "SHOCK";
        if (h & Flags.HANDLING_LIGHT_SENSITIVE != 0 && ind & Flags.IND_LIGHT_EXPOSED != 0) return "LIGHT";
        if (h & Flags.HANDLING_ORIENTATION_UP != 0 && ind & Flags.IND_ORIENTATION_WRONG != 0) return "ORIENTATION";
        if (
            h & Flags.HANDLING_HUMIDITY_SENSITIVE != 0
                && (ind & Flags.IND_HUMIDITY_TRIPPED != 0 || r.maxRhBp > p.maxRhBp)
        ) return "HUMIDITY";
        if (r.maxTempCx100 > p.maxExcursionTempCx100) return "TEMP_HIGH";
        if (r.minTempCx100 < p.minExcursionTempCx100) return "TEMP_LOW";
        if (h & Flags.HANDLING_HAS_MKT_LIMIT != 0 && r.mktCx100 > p.mktLimitCx100) return "MKT";
        return bytes32(0);
    }

    function _existing(uint256 batchId) internal view returns (Batch storage b) {
        b = _batches[batchId];
        if (b.state == BatchState.None) revert UnknownBatch(batchId);
    }
}
