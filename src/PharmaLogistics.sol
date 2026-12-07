// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ERC721} from "@openzeppelin/contracts/token/ERC721/ERC721.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {SignatureChecker} from "@openzeppelin/contracts/utils/cryptography/SignatureChecker.sol";
import {AccessManaged} from "@openzeppelin/contracts/access/manager/AccessManaged.sol";
import {IPharmaRegistry} from "./interfaces/IPharmaRegistry.sol";
import {IPharmaBatch} from "./interfaces/IPharmaBatch.sol";
import {
    ActorType,
    ProductStatus,
    StorageClass,
    ConditionReport,
    OrderStatus,
    ShipmentStatus,
    PolicyType,
    PlanType,
    OrderLine,
    Order,
    ShipmentItem,
    Shipment,
    DispatchItem,
    DispatchInput,
    InventoryPolicy,
    Plan
} from "./PharmaTypes.sol";

/// @title PharmaLogistics
/// @notice Orders, shipments with two-party handover, inventory policies with reorder signals, and committed
///         optimization plans for the PharmaChain supply chain.
/// @dev Custody model: dispatched units stay owned by the sender but are reserved in PharmaBatch (cannot be
///      spent twice). At delivery the receiver submits the carrier-signed transit evidence (EIP-712); the units
///      then move to the receiver through PharmaBatch's full compliance engine, and the transit conditions are
///      applied to the receiver's units. Orders are non-transferable ERC-721 tokens held by the buyer.
contract PharmaLogistics is ERC721, EIP712, AccessManaged {
    /// @notice Max allowed gap between custody window and transit evidence for cold-chain products.
    uint64 public constant CUSTODY_TOLERANCE = 2 hours;
    uint256 public constant MAX_ITEMS = 32;

    bytes32 public constant HANDOVER_TYPEHASH =
        keccak256("Handover(uint256 shipmentId,bytes32 reportHash,address receiver)");

    IPharmaRegistry public immutable registry;
    IPharmaBatch public immutable batch;

    uint256 public nextOrderId = 1;
    uint256 public nextShipmentId = 1;

    mapping(uint256 orderId => Order) private _orders;
    mapping(uint256 orderId => OrderLine[]) private _orderLines;
    mapping(uint256 shipmentId => Shipment) private _shipments;
    mapping(uint256 shipmentId => ShipmentItem[]) private _shipmentItems;

    /// @notice Units in transit towards a holder, per product (part of the inventory position).
    mapping(address holder => mapping(uint64 gtin => uint256)) public inboundOf;
    mapping(address holder => mapping(uint64 gtin => InventoryPolicy)) private _policies;
    mapping(address holder => mapping(uint64 gtin => uint64)) public lastReviewAt;
    mapping(bytes32 planHash => Plan) private _plans;

    event OrderPlaced(uint256 indexed orderId, address indexed buyer, address indexed seller, uint64 deliverBy, bytes32 termsHash);
    event OrderStatusChanged(uint256 indexed orderId, OrderStatus status, bytes32 reason);
    event ShipmentDispatched(
        uint256 indexed shipmentId,
        address indexed from,
        address indexed to,
        address carrier,
        uint256 orderId,
        bytes32 sscc,
        bytes32 planHash
    );
    event ShipmentItemAdded(uint256 indexed shipmentId, uint256 indexed batchId, uint64 gtin, uint64 amount);
    event ShipmentCheckpoint(uint256 indexed shipmentId, address indexed carrier, uint64 gln, bytes32 evidenceHash);
    event ShipmentDelivered(uint256 indexed shipmentId, bytes32 transitReportHash, bool custodyGap);
    event ShipmentClosed(uint256 indexed shipmentId, ShipmentStatus status, bytes32 reason);
    event PolicySet(address indexed holder, uint64 indexed gtin, InventoryPolicy policy);
    event ReorderSignal(
        address indexed holder, uint64 indexed gtin, PolicyType policyType, uint256 position, uint256 suggestedQuantity
    );
    event PlanCommitted(bytes32 indexed planHash, address indexed planner, PlanType planType, uint64 validFrom, uint64 validTo, string uri);

    error NotActive(address account);
    error InvalidOrder(bytes32 reason);
    error UnknownOrder(uint256 orderId);
    error InvalidOrderStatus(uint256 orderId, OrderStatus status);
    error NotOrderParty(uint256 orderId, address caller);
    error OrderNotTransferable(uint256 orderId);
    error InvalidShipment(bytes32 reason);
    error UnknownShipment(uint256 shipmentId);
    error InvalidShipmentStatus(uint256 shipmentId, ShipmentStatus status);
    error NotShipmentParty(uint256 shipmentId, address caller);
    error TransferWouldFail(uint256 batchId, bytes32 reason);
    error CarrierNotCapable(address carrier, uint64 gtin);
    error InvalidCarrier(address carrier);
    error GtinNotInOrder(uint256 orderId, uint64 gtin);
    error OrderQuantityExceeded(uint256 orderId, uint64 gtin);
    error BadHandoverSignature(uint256 shipmentId);
    error UnknownPlan(bytes32 planHash);
    error PlanExists(bytes32 planHash);
    error InvalidPlan(bytes32 reason);
    error InvalidPolicy(bytes32 reason);
    error NoPolicy(address holder, uint64 gtin);
    error NotAuthorizedForHolder(address caller, address holder);
    error BatchIdsNotAscending();
    error WrongGtin(uint256 batchId, uint64 gtin);
    error ReviewNotDue(uint64 nextReviewAt);
    error NoReorderNeeded(uint256 position);

    constructor(address initialAuthority, IPharmaRegistry registry_, IPharmaBatch batch_)
        ERC721("PharmaChain Order", "PCORD")
        EIP712("PharmaChain Logistics", "1")
        AccessManaged(initialAuthority)
    {
        registry = registry_;
        batch = batch_;
    }

    modifier onlyActive() {
        if (!registry.isActive(msg.sender)) revert NotActive(msg.sender);
        _;
    }

    // =====================================================================
    // Orders
    // =====================================================================

    /// @notice A licensed buyer (hospital, pharmacy, central supply...) orders products from a licensed seller.
    function placeOrder(
        address seller,
        uint64[] calldata gtins,
        uint64[] calldata quantities,
        uint64 deliverBy,
        bytes32 termsHash
    ) external onlyActive returns (uint256 orderId) {
        if (!registry.isActive(seller) || seller == msg.sender) revert InvalidOrder("SELLER");
        uint256 n = gtins.length;
        if (n == 0 || n != quantities.length || n > MAX_ITEMS) revert InvalidOrder("LINES");
        if (deliverBy <= block.timestamp) revert InvalidOrder("DELIVER_BY");

        orderId = nextOrderId++;
        Order storage o = _orders[orderId];
        o.buyer = msg.sender;
        o.seller = seller;
        o.status = OrderStatus.Placed;
        o.createdAt = uint64(block.timestamp);
        o.deliverBy = deliverBy;
        o.termsHash = termsHash;

        OrderLine[] storage lines = _orderLines[orderId];
        for (uint256 i; i < n; ++i) {
            (, ProductStatus ps) = registry.productCore(gtins[i]);
            if (ps != ProductStatus.Approved) revert InvalidOrder("PRODUCT");
            if (quantities[i] == 0) revert InvalidOrder("QUANTITY");
            for (uint256 j; j < i; ++j) {
                if (gtins[j] == gtins[i]) revert InvalidOrder("DUPLICATE_GTIN");
            }
            lines.push(OrderLine({gtin: gtins[i], quantity: quantities[i], shipped: 0, delivered: 0}));
        }
        _mint(msg.sender, orderId);
        emit OrderPlaced(orderId, msg.sender, seller, deliverBy, termsHash);
    }

    function acceptOrder(uint256 orderId) external onlyActive {
        Order storage o = _order(orderId);
        if (msg.sender != o.seller) revert NotOrderParty(orderId, msg.sender);
        _setOrderStatus(orderId, o, OrderStatus.Placed, OrderStatus.Accepted, bytes32(0));
    }

    function rejectOrder(uint256 orderId, bytes32 reason) external {
        Order storage o = _order(orderId);
        if (msg.sender != o.seller) revert NotOrderParty(orderId, msg.sender);
        _setOrderStatus(orderId, o, OrderStatus.Placed, OrderStatus.Rejected, reason);
    }

    function cancelOrder(uint256 orderId, bytes32 reason) external {
        Order storage o = _order(orderId);
        if (msg.sender != o.buyer) revert NotOrderParty(orderId, msg.sender);
        _setOrderStatus(orderId, o, OrderStatus.Placed, OrderStatus.Cancelled, reason);
    }

    // =====================================================================
    // Shipments
    // =====================================================================

    /// @notice Dispatch a shipment: units are reserved at the sender until the receiver accepts delivery.
    /// @dev Fails early if any unit could not legally be transferred to the receiver, or if the carrier is not
    ///      certified for the products' storage requirements (e.g. refrigerated transport for insulin).
    function dispatch(DispatchInput calldata input) external onlyActive returns (uint256 shipmentId) {
        uint256 n = input.items.length;
        if (n == 0 || n > MAX_ITEMS) revert InvalidShipment("ITEMS");
        if (input.to == msg.sender || !registry.isActive(input.to)) revert InvalidShipment("RECEIVER");
        _checkCarrier(input.carrier);
        if (input.planHash != bytes32(0) && _plans[input.planHash].planner == address(0)) revert UnknownPlan(input.planHash);
        if (input.orderId != 0) {
            Order storage o = _order(input.orderId);
            if (o.seller != msg.sender || o.buyer != input.to) revert NotOrderParty(input.orderId, msg.sender);
            if (o.status != OrderStatus.Accepted) revert InvalidOrderStatus(input.orderId, o.status);
        }

        shipmentId = nextShipmentId++;
        Shipment storage s = _shipments[shipmentId];
        s.from = msg.sender;
        s.to = input.to;
        s.carrier = input.carrier;
        s.status = ShipmentStatus.InTransit;
        s.dispatchedAt = uint64(block.timestamp);
        s.orderId = input.orderId;
        s.sscc = input.sscc;
        s.planHash = input.planHash;
        emit ShipmentDispatched(shipmentId, msg.sender, input.to, input.carrier, input.orderId, input.sscc, input.planHash);

        for (uint256 i; i < n; ++i) {
            _addItem(shipmentId, input, input.items[i]);
        }
    }

    /// @notice Carrier records a location checkpoint (scan of a site / hub GLN). Compared off-chain to the plan.
    function checkpoint(uint256 shipmentId, uint64 gln, bytes32 evidenceHash) external onlyActive {
        Shipment storage s = _inTransit(shipmentId);
        if (msg.sender != s.carrier) revert NotShipmentParty(shipmentId, msg.sender);
        s.checkpoints += 1;
        emit ShipmentCheckpoint(shipmentId, msg.sender, gln, evidenceHash);
    }

    /// @notice EIP-712 digest the carrier signs at handover (shown as a QR / NFC payload in the DApp).
    function handoverDigest(uint256 shipmentId, ConditionReport calldata transit, address receiver)
        public
        view
        returns (bytes32)
    {
        return _hashTypedDataV4(keccak256(abi.encode(HANDOVER_TYPEHASH, shipmentId, keccak256(abi.encode(transit)), receiver)));
    }

    /// @notice Receiver accepts delivery with the carrier-signed transit evidence. Custody moves in one transaction.
    function deliver(uint256 shipmentId, ConditionReport calldata transit, bytes calldata carrierSignature)
        external
        onlyActive
    {
        Shipment storage s = _inTransit(shipmentId);
        if (msg.sender != s.to) revert NotShipmentParty(shipmentId, msg.sender);
        if (!SignatureChecker.isValidSignatureNow(s.carrier, handoverDigest(shipmentId, transit, msg.sender), carrierSignature)) {
            revert BadHandoverSignature(shipmentId);
        }
        bool evidenceGap = transit.periodStart > s.dispatchedAt + CUSTODY_TOLERANCE
            || uint256(transit.periodEnd) + CUSTODY_TOLERANCE < block.timestamp;

        s.status = ShipmentStatus.Delivered;
        s.closedAt = uint64(block.timestamp);
        bool anyGap;
        ShipmentItem[] storage items = _shipmentItems[shipmentId];
        uint256 n = items.length;
        for (uint256 i; i < n; ++i) {
            ShipmentItem storage it = items[i];
            bool gap = evidenceGap && isColdChain(it.gtin);
            anyGap = anyGap || gap;
            batch.logisticsTransfer(s.from, s.to, it.batchId, it.amount);
            batch.recordTransitCondition(it.batchId, s.to, transit, gap);
            inboundOf[s.to][it.gtin] -= it.amount;
            if (s.orderId != 0) _orderLines[s.orderId][_lineIndex(s.orderId, it.gtin)].delivered += it.amount;
        }
        if (s.orderId != 0) _maybeFulfil(s.orderId);
        emit ShipmentDelivered(shipmentId, keccak256(abi.encode(transit)), anyGap);
    }

    /// @notice Receiver refuses the delivery (damage, wrong goods, failed compliance): reservations are released.
    function rejectDelivery(uint256 shipmentId, bytes32 reason) external {
        Shipment storage s = _inTransit(shipmentId);
        if (msg.sender != s.to) revert NotShipmentParty(shipmentId, msg.sender);
        _close(shipmentId, s, ShipmentStatus.Rejected, reason);
    }

    /// @notice Sender cancels a shipment that has not been delivered.
    function cancelShipment(uint256 shipmentId, bytes32 reason) external {
        Shipment storage s = _inTransit(shipmentId);
        if (msg.sender != s.from) revert NotShipmentParty(shipmentId, msg.sender);
        _close(shipmentId, s, ShipmentStatus.Cancelled, reason);
    }

    // =====================================================================
    // Inventory policies and reorder signals
    // =====================================================================

    /// @notice A holder publishes its inventory policy for a product (parameters computed off-chain).
    function setPolicy(uint64 gtin, InventoryPolicy calldata p) external onlyActive {
        PolicyType t = p.policyType;
        if (t == PolicyType.ContinuousReviewSQ && p.orderQuantity == 0) revert InvalidPolicy("Q");
        if (t == PolicyType.MinMaxSS && p.orderUpTo <= p.reorderPoint) revert InvalidPolicy("S_LE_s");
        if (t == PolicyType.PeriodicReviewRS && (p.reviewPeriodDays == 0 || p.orderUpTo == 0)) revert InvalidPolicy("RS");
        if ((t == PolicyType.Newsvendor || t == PolicyType.LotSizingPlan) && p.orderQuantity == 0) revert InvalidPolicy("Q");
        _policies[msg.sender][gtin] = p;
        emit PolicySet(msg.sender, gtin, p);
    }

    /// @notice Inventory position = available units of the given batches + units in transit to the holder.
    /// @param batchIds strictly ascending batch ids of this product held by the holder
    function inventoryPosition(address holder, uint64 gtin, uint256[] calldata batchIds)
        public
        view
        returns (uint256 onHand, uint256 inbound, uint256 position)
    {
        uint256 prev;
        for (uint256 i; i < batchIds.length; ++i) {
            uint256 id = batchIds[i];
            if (i > 0 && id <= prev) revert BatchIdsNotAscending();
            prev = id;
            if (batch.gtinOf(id) != gtin) revert WrongGtin(id, gtin);
            onHand += batch.availableOf(holder, id);
        }
        inbound = inboundOf[holder][gtin];
        position = onHand + inbound;
    }

    /// @notice Evaluate the holder's policy and emit a reorder signal with the suggested quantity.
    /// @dev Callable by the holder itself or by central supply (the regional planner). Advisory: the optimizer
    ///      turns signals into a committed replenishment/routing plan.
    function signalReorder(address holder, uint64 gtin, uint256[] calldata batchIds)
        external
        returns (uint256 suggested)
    {
        if (msg.sender != holder && registry.actorTypeOf(msg.sender) != ActorType.CentralSupply) {
            revert NotAuthorizedForHolder(msg.sender, holder);
        }
        InventoryPolicy storage p = _policies[holder][gtin];
        if (p.policyType == PolicyType.None) revert NoPolicy(holder, gtin);
        (,, uint256 position) = inventoryPosition(holder, gtin, batchIds);
        suggested = suggestedQuantity(p, position);

        if (p.policyType == PolicyType.PeriodicReviewRS) {
            uint64 next = lastReviewAt[holder][gtin] + uint64(p.reviewPeriodDays) * 1 days;
            if (block.timestamp < next) revert ReviewNotDue(next);
            lastReviewAt[holder][gtin] = uint64(block.timestamp);
        }
        if (suggested == 0) revert NoReorderNeeded(position);
        emit ReorderSignal(holder, gtin, p.policyType, position, suggested);
    }

    /// @notice Order quantity suggested by a policy for a given inventory position.
    function suggestedQuantity(InventoryPolicy memory p, uint256 position) public pure returns (uint256) {
        PolicyType t = p.policyType;
        if (t == PolicyType.ContinuousReviewSQ) {
            if (position > p.reorderPoint) return 0;
            // smallest multiple of Q that brings the position above s
            return ((p.reorderPoint - position) / p.orderQuantity + 1) * p.orderQuantity;
        }
        if (t == PolicyType.MinMaxSS) {
            return position > p.reorderPoint ? 0 : p.orderUpTo - position;
        }
        if (t == PolicyType.PeriodicReviewRS) {
            return position >= p.orderUpTo ? 0 : p.orderUpTo - position;
        }
        if (t == PolicyType.Newsvendor || t == PolicyType.LotSizingPlan) {
            return position > p.reorderPoint ? 0 : p.orderQuantity;
        }
        return 0;
    }

    // =====================================================================
    // Optimization plans
    // =====================================================================

    /// @notice Commit the hash of an optimization plan (replenishment, routing, transshipment, allocation).
    ///         Shipments that execute it reference the hash, so plan vs. execution can be audited.
    function commitPlan(bytes32 planHash, PlanType planType, uint64 validFrom, uint64 validTo, string calldata uri)
        external
        restricted
        onlyActive
    {
        if (planHash == bytes32(0) || planType == PlanType.None) revert InvalidPlan("EMPTY");
        if (validTo <= validFrom) revert InvalidPlan("WINDOW");
        if (_plans[planHash].planner != address(0)) revert PlanExists(planHash);
        _plans[planHash] = Plan({planner: msg.sender, planType: planType, validFrom: validFrom, validTo: validTo, uri: uri});
        emit PlanCommitted(planHash, msg.sender, planType, validFrom, validTo, uri);
    }

    // =====================================================================
    // Views
    // =====================================================================

    function getOrder(uint256 orderId) external view returns (Order memory, OrderLine[] memory) {
        return (_orders[orderId], _orderLines[orderId]);
    }

    function getShipment(uint256 shipmentId) external view returns (Shipment memory, ShipmentItem[] memory) {
        return (_shipments[shipmentId], _shipmentItems[shipmentId]);
    }

    function policyOf(address holder, uint64 gtin) external view returns (InventoryPolicy memory) {
        return _policies[holder][gtin];
    }

    function getPlan(bytes32 planHash) external view returns (Plan memory) {
        return _plans[planHash];
    }

    /// @notice Temperature-controlled products for which transit evidence must cover the whole custody window.
    function isColdChain(uint64 gtin) public view returns (bool) {
        StorageClass c = registry.storageProfileOf(gtin).storageClass;
        return c == StorageClass.Frozen || c == StorageClass.Refrigerated || c == StorageClass.Cool;
    }

    // =====================================================================
    // Internal
    // =====================================================================

    function _addItem(uint256 shipmentId, DispatchInput calldata input, DispatchItem calldata item) internal {
        if (item.amount == 0) revert InvalidShipment("AMOUNT");
        uint64 gtin = batch.gtinOf(item.batchId);
        (bool ok, bytes32 reason) = batch.checkTransfer(msg.sender, input.to, item.batchId, item.amount);
        if (!ok) revert TransferWouldFail(item.batchId, reason);
        uint32 required = registry.requiredCapabilities(gtin);
        if (registry.capabilitiesOf(input.carrier) & required != required) revert CarrierNotCapable(input.carrier, gtin);
        if (input.orderId != 0) {
            OrderLine storage line = _orderLines[input.orderId][_lineIndex(input.orderId, gtin)];
            if (uint256(line.shipped) + item.amount > line.quantity) revert OrderQuantityExceeded(input.orderId, gtin);
            line.shipped += item.amount;
        }
        batch.reserve(msg.sender, item.batchId, item.amount);
        inboundOf[input.to][gtin] += item.amount;
        _shipmentItems[shipmentId].push(ShipmentItem({batchId: item.batchId, gtin: gtin, amount: item.amount}));
        emit ShipmentItemAdded(shipmentId, item.batchId, gtin, item.amount);
    }

    function _checkCarrier(address carrier) internal view {
        // a sender may use its own fleet; otherwise the carrier must be a licensed transport company
        if (!registry.isActive(carrier)) revert InvalidCarrier(carrier);
        if (carrier != msg.sender && registry.actorTypeOf(carrier) != ActorType.Carrier) revert InvalidCarrier(carrier);
    }

    function _close(uint256 shipmentId, Shipment storage s, ShipmentStatus status, bytes32 reason) internal {
        s.status = status;
        s.closedAt = uint64(block.timestamp);
        ShipmentItem[] storage items = _shipmentItems[shipmentId];
        uint256 n = items.length;
        for (uint256 i; i < n; ++i) {
            ShipmentItem storage it = items[i];
            batch.release(s.from, it.batchId, it.amount);
            inboundOf[s.to][it.gtin] -= it.amount;
            if (s.orderId != 0) _orderLines[s.orderId][_lineIndex(s.orderId, it.gtin)].shipped -= it.amount;
        }
        emit ShipmentClosed(shipmentId, status, reason);
    }

    function _maybeFulfil(uint256 orderId) internal {
        OrderLine[] storage lines = _orderLines[orderId];
        for (uint256 i; i < lines.length; ++i) {
            if (lines[i].delivered < lines[i].quantity) return;
        }
        _orders[orderId].status = OrderStatus.Fulfilled;
        emit OrderStatusChanged(orderId, OrderStatus.Fulfilled, bytes32(0));
    }

    function _lineIndex(uint256 orderId, uint64 gtin) internal view returns (uint256) {
        OrderLine[] storage lines = _orderLines[orderId];
        for (uint256 i; i < lines.length; ++i) {
            if (lines[i].gtin == gtin) return i;
        }
        revert GtinNotInOrder(orderId, gtin);
    }

    function _setOrderStatus(uint256 orderId, Order storage o, OrderStatus from, OrderStatus to, bytes32 reason)
        internal
    {
        if (o.status != from) revert InvalidOrderStatus(orderId, o.status);
        o.status = to;
        emit OrderStatusChanged(orderId, to, reason);
    }

    function _order(uint256 orderId) internal view returns (Order storage o) {
        o = _orders[orderId];
        if (o.status == OrderStatus.None) revert UnknownOrder(orderId);
    }

    function _inTransit(uint256 shipmentId) internal view returns (Shipment storage s) {
        s = _shipments[shipmentId];
        if (s.status == ShipmentStatus.None) revert UnknownShipment(shipmentId);
        if (s.status != ShipmentStatus.InTransit) revert InvalidShipmentStatus(shipmentId, s.status);
    }

    /// @dev Order NFTs are receipts bound to the buyer: mint only, no transfers.
    function _update(address to, uint256 tokenId, address auth) internal override returns (address) {
        address from = _ownerOf(tokenId);
        if (from != address(0) && to != address(0)) revert OrderNotTransferable(tokenId);
        return super._update(to, tokenId, auth);
    }
}
