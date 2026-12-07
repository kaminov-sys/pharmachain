// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

/// @title PharmaTypes
/// @notice Shared enums, structs, role ids and bit flags for PharmaChain.
/// @dev Temperatures are in hundredths of a degree Celsius (e.g. 800 = 8.00 C).
///      Relative humidity is in basis points (e.g. 6000 = 60.00 %RH).

/// @dev AccessManager role ids (permission groups, not actor types).
library PharmaRoles {
    uint64 internal constant ADMIN = 0; // AccessManager.ADMIN_ROLE
    uint64 internal constant REGULATOR = 1; // national medicines authority
    uint64 internal constant REGISTRAR = 2; // held by PharmaRegistry so it can grant/revoke operational roles
    uint64 internal constant MANUFACTURER = 3; // create batches, register products
    uint64 internal constant QUALITY = 4; // QC lab + regulator: release, quarantine, clear breaches
    uint64 internal constant CUSTOMS = 5; // clear imported batches
    uint64 internal constant DISPENSER = 6; // hospital and community pharmacies
    uint64 internal constant DISPOSAL = 7; // destruction contractors
    uint64 internal constant PLANNER = 8; // central supply / optimizer service: commits replenishment & routing plans
    uint64 internal constant LOGISTICS = 9; // held by the PharmaLogistics contract (reserve, deliver, transit conditions)
    uint64 internal constant NONE = type(uint64).max - 1; // sentinel: actor type needs no operational role
}

/// @dev Stakeholder types (see docs/ARCHITECTURE.md section 1).
enum ActorType {
    None,
    Regulator,
    QCLab,
    Customs,
    Supplier, // API / raw-material supplier
    Manufacturer,
    Distributor, // importer, wholesaler, regional warehouse
    CentralSupply, // Division of Supply (Ministry of Health)
    Carrier,
    HospitalPharmacy,
    CareUnit,
    Pharmacy, // community pharmacy (officine)
    Payer,
    Disposal,
    Auditor
}

enum ActorStatus {
    None,
    Pending,
    Active,
    Suspended,
    Revoked
}

enum ProductStatus {
    None,
    Pending,
    Approved,
    Suspended,
    Withdrawn
}

/// @dev Storage temperature classes.
enum StorageClass {
    Unset,
    Frozen, // -25 .. -15 C
    Refrigerated, // +2 .. +8 C
    Cool, // +8 .. +15 C
    ControlledRoom, // +15 .. +25 C
    Below30 // <= +30 C
}

/// @dev Products that must be stored apart from others.
enum Segregation {
    Standard,
    Narcotic, // narcotics and psychotropics
    Cytotoxic,
    MedicalGas,
    Radiopharmaceutical
}

enum BatchState {
    None,
    Created, // minted, waiting for QC release
    Released, // may circulate
    Rejected, // failed QC
    Quarantined // blocked pending investigation
}

/// @notice Storage requirements of a product (set by the manufacturer, approved by the regulator).
struct StorageProfile {
    StorageClass storageClass;
    Segregation segregation;
    int32 minTempCx100; // labelled range
    int32 maxTempCx100;
    int32 minExcursionTempCx100; // hard limits: crossing them is an immediate breach
    int32 maxExcursionTempCx100;
    int32 mktLimitCx100; // mean kinetic temperature limit (only if HANDLING_HAS_MKT_LIMIT)
    uint16 minRhBp; // relative humidity range in basis points
    uint16 maxRhBp;
    uint32 torBudgetMinutes; // cumulative minutes allowed outside the labelled range (0 = none allowed)
    uint32 shelfLifeLossPerTorMinute; // seconds of shelf life lost per excursion minute (dynamic expiry)
    uint32 inUseShelfLifeHours; // after opening / reconstitution
    uint32 deltaHJPerMol; // activation energy used for MKT (typically 83144)
    uint16 handlingFlags; // Flags.HANDLING_*
}

/// @notice Aggregated storage-condition evidence for one period at one holder.
/// @dev Captured by phone: QR/DataMatrix scan, optional NFC logger label, indicator states, manual readings.
struct ConditionReport {
    uint64 periodStart;
    uint64 periodEnd;
    int32 minTempCx100;
    int32 maxTempCx100;
    int32 mktCx100; // computed off-chain from the logger/readings
    uint16 maxRhBp;
    uint32 excursionMinutes; // minutes outside the labelled temperature range during the period
    uint16 indicatorFlags; // Flags.IND_*
    bytes32 evidenceHash; // hash of the full record (logger dump, photos, signatures) stored off-chain
}

struct Actor {
    ActorType actorType;
    ActorStatus status;
    uint64 gln; // GS1 Global Location Number (13 digits)
    uint64 licenceExpiry; // unix seconds
    uint32 capabilities; // Flags.CAP_*
    string uri; // off-chain profile (IPFS)
}

struct Product {
    uint64 gtin; // GS1 GTIN-14
    address manufacturer;
    ProductStatus status;
    bytes32 marketingAuthorization; // hash/reference of the AMM
    StorageProfile profile;
    string name;
    string uri;
}

/// @notice Input for creating a batch (struct avoids stack-too-deep).
struct BatchInput {
    uint64 gtin;
    string lot;
    uint64 manufacturingDate;
    uint64 labelExpiry;
    uint256 quantity;
    bytes32 serialRoot; // Merkle root of (batchId, index, serialHash) leaves; 0 = not serialized
    bool imported;
    bytes32 documentHash; // certificate of analysis / batch record
    string uri;
}

struct Batch {
    uint64 gtin;
    address manufacturer;
    BatchState state;
    bool recalled;
    bool imported;
    bool customsCleared;
    uint64 manufacturingDate;
    uint64 labelExpiry;
    bytes32 serialRoot;
    bytes32 documentHash;
    string lot;
}

/// @notice Storage-condition state of one holder's units of one batch.
struct HolderCondition {
    uint32 torUsedMinutes;
    bool breached;
    uint64 lastReportEnd;
}

library Flags {
    // Actor capabilities (certified storage / handling abilities)
    uint32 internal constant CAP_FROZEN = 1 << 0;
    uint32 internal constant CAP_REFRIGERATED = 1 << 1;
    uint32 internal constant CAP_COOL = 1 << 2;
    uint32 internal constant CAP_CONTROLLED_ROOM = 1 << 3;
    uint32 internal constant CAP_BELOW_30 = 1 << 4;
    uint32 internal constant CAP_HUMIDITY_CONTROL = 1 << 5;
    uint32 internal constant CAP_LIGHT_PROTECTION = 1 << 6;
    uint32 internal constant CAP_NARCOTICS = 1 << 7;
    uint32 internal constant CAP_CYTOTOXIC = 1 << 8;
    uint32 internal constant CAP_MEDICAL_GAS = 1 << 9;
    uint32 internal constant CAP_RADIOPHARMA = 1 << 10;

    // Product handling flags
    uint16 internal constant HANDLING_FREEZE_SENSITIVE = 1 << 0;
    uint16 internal constant HANDLING_LIGHT_SENSITIVE = 1 << 1;
    uint16 internal constant HANDLING_SHOCK_SENSITIVE = 1 << 2;
    uint16 internal constant HANDLING_ORIENTATION_UP = 1 << 3;
    uint16 internal constant HANDLING_TAMPER_SEAL = 1 << 4;
    uint16 internal constant HANDLING_HUMIDITY_SENSITIVE = 1 << 5;
    uint16 internal constant HANDLING_HAS_MKT_LIMIT = 1 << 6;

    // Indicator states observed in a condition report
    uint16 internal constant IND_FREEZE_TRIPPED = 1 << 0; // freeze indicator
    uint16 internal constant IND_TTI_LIMIT = 1 << 1; // time-temperature indicator / VVM reached discard point
    uint16 internal constant IND_HUMIDITY_TRIPPED = 1 << 2; // humidity indicator card
    uint16 internal constant IND_SHOCK_TRIPPED = 1 << 3;
    uint16 internal constant IND_TAMPER_BROKEN = 1 << 4;
    uint16 internal constant IND_LIGHT_EXPOSED = 1 << 5;
    uint16 internal constant IND_ORIENTATION_WRONG = 1 << 6;

    // Compliance rules (toggled by the regulator; recall is always enforced)
    uint256 internal constant RULE_ACTOR_STATUS = 1 << 0;
    uint256 internal constant RULE_BATCH_STATE = 1 << 1;
    uint256 internal constant RULE_EXPIRY = 1 << 2;
    uint256 internal constant RULE_CONDITION = 1 << 3;
    uint256 internal constant RULE_CAPABILITY = 1 << 4;
    uint256 internal constant RULE_CUSTOMS = 1 << 5;
    uint256 internal constant ALL_RULES = (1 << 6) - 1;
}

// ---------------------------------------------------------------------------
// Logistics (PharmaLogistics)
// ---------------------------------------------------------------------------

enum OrderStatus {
    None,
    Placed,
    Accepted,
    Rejected,
    Cancelled,
    Fulfilled
}

enum ShipmentStatus {
    None,
    InTransit,
    Delivered,
    Rejected,
    Cancelled
}

/// @dev Inventory control policies (ARCHITECTURE.md section 6.2); parameters are computed off-chain by the optimizer.
enum PolicyType {
    None,
    ContinuousReviewSQ, // (s, Q): when position <= s order n*Q
    MinMaxSS, // (s, S): when position <= s order up to S
    PeriodicReviewRS, // (R, S): every R days order up to S
    Newsvendor, // single-period quantity Q (epidemic / seasonal stock)
    LotSizingPlan // quantity Q from a dynamic lot-sizing plan (Wagner-Whitin, Silver-Meal, ...)
}

enum PlanType {
    None,
    Replenishment,
    Routing,
    Transshipment,
    Allocation
}

struct OrderLine {
    uint64 gtin;
    uint64 quantity;
    uint64 shipped; // dispatched (in transit or delivered)
    uint64 delivered;
}

struct Order {
    address buyer;
    address seller;
    OrderStatus status;
    uint64 createdAt;
    uint64 deliverBy;
    bytes32 termsHash; // price, SLA, tender reference (off-chain document hash)
}

struct ShipmentItem {
    uint256 batchId;
    uint64 gtin;
    uint64 amount;
}

struct Shipment {
    address from;
    address to;
    address carrier;
    ShipmentStatus status;
    uint64 dispatchedAt;
    uint64 closedAt;
    uint32 checkpoints;
    uint256 orderId; // 0 = no order
    bytes32 sscc; // GS1 SSCC of the logistic unit (pallet / case)
    bytes32 planHash; // committed routing/replenishment plan this shipment executes (0 = none)
}

struct DispatchItem {
    uint256 batchId;
    uint64 amount;
}

struct DispatchInput {
    address to;
    address carrier;
    uint256 orderId;
    bytes32 sscc;
    bytes32 planHash;
    DispatchItem[] items;
}

struct InventoryPolicy {
    PolicyType policyType;
    uint64 reorderPoint; // s
    uint64 orderUpTo; // S
    uint64 orderQuantity; // Q
    uint32 reviewPeriodDays; // R
    uint32 leadTimeDays;
    uint64 safetyStock;
    bytes32 modelHash; // which model + parameters produced this policy (for audit / the paper)
}

struct Plan {
    address planner;
    PlanType planType;
    uint64 validFrom;
    uint64 validTo;
    string uri; // full plan (routes, quantities) off-chain
}
