// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {AccessManaged} from "@openzeppelin/contracts/access/manager/AccessManaged.sol";
import {IAccessManager} from "@openzeppelin/contracts/access/manager/IAccessManager.sol";
import {IPharmaRegistry} from "./interfaces/IPharmaRegistry.sol";
import {
    PharmaRoles,
    ActorType,
    ActorStatus,
    ProductStatus,
    StorageClass,
    Segregation,
    StorageProfile,
    Actor,
    Product,
    Flags
} from "./PharmaTypes.sol";

/// @title PharmaRegistry
/// @notice Reference data of PharmaChain: licensed actors (with certified storage capabilities),
///         the product catalog with full storage profiles, and a service directory.
/// @dev Permissions come from an OpenZeppelin AccessManager (`restricted`). The registry holds the
///      REGISTRAR role in that manager, so activating/suspending an actor automatically grants/revokes
///      the operational role that matches the actor type (licence = permission, kept in sync).
contract PharmaRegistry is AccessManaged, IPharmaRegistry {
    uint16 internal constant MAX_RH_BP = 10_000;

    mapping(address account => Actor) private _actors;
    mapping(uint64 gtin => Product) private _products;
    mapping(bytes32 key => address target) private _services;

    event RegistrationRequested(address indexed account, ActorType actorType, uint64 gln, string uri);
    event ActorRegistered(address indexed account, ActorType actorType, uint64 gln, uint32 capabilities, uint64 licenceExpiry);
    event ActorStatusChanged(address indexed account, ActorStatus status);
    event CapabilitiesChanged(address indexed account, uint32 capabilities);
    event LicenceRenewed(address indexed account, uint64 licenceExpiry);
    event ProductRegistered(uint64 indexed gtin, address indexed manufacturer, string name, bytes32 marketingAuthorization);
    event ProductStatusChanged(uint64 indexed gtin, ProductStatus status);
    event ServiceSet(bytes32 indexed key, address target);

    error InvalidActorType();
    error InvalidAccount();
    error InvalidStatusTransition(ActorStatus from, ActorStatus to);
    error AlreadyRegistered(address account);
    error NotPending(address account);
    error UnknownActor(address account);
    error InvalidLicenceExpiry();
    error NotActiveManufacturer(address account);
    error InvalidGtin();
    error ProductExists(uint64 gtin);
    error UnknownProduct(uint64 gtin);
    error InvalidProductStatusTransition(ProductStatus from, ProductStatus to);
    error InvalidStorageProfile(bytes32 reason);

    constructor(address initialAuthority) AccessManaged(initialAuthority) {}

    // ---------------------------------------------------------------------
    // Actors
    // ---------------------------------------------------------------------

    /// @notice Self-service onboarding request (the regulator approves it). Mirrors the prototype's requestAccess().
    function requestRegistration(ActorType actorType, uint64 gln, string calldata uri) external {
        if (actorType == ActorType.None || actorType == ActorType.Regulator) revert InvalidActorType();
        Actor storage a = _actors[msg.sender];
        if (a.status != ActorStatus.None) revert AlreadyRegistered(msg.sender);
        a.actorType = actorType;
        a.status = ActorStatus.Pending;
        a.gln = gln;
        a.uri = uri;
        emit RegistrationRequested(msg.sender, actorType, gln, uri);
    }

    /// @notice Approve a pending request, setting certified capabilities and licence validity.
    function approveActor(address account, uint32 capabilities, uint64 licenceExpiry) external restricted {
        Actor storage a = _actors[account];
        if (a.status != ActorStatus.Pending) revert NotPending(account);
        if (licenceExpiry <= block.timestamp) revert InvalidLicenceExpiry();
        a.status = ActorStatus.Active;
        a.capabilities = capabilities;
        a.licenceExpiry = licenceExpiry;
        _syncRole(account);
        emit ActorRegistered(account, a.actorType, a.gln, capabilities, licenceExpiry);
    }

    /// @notice Directly register and activate an actor (regulator onboarding).
    function registerActor(
        address account,
        ActorType actorType,
        uint64 gln,
        uint32 capabilities,
        uint64 licenceExpiry,
        string calldata uri
    ) external restricted {
        if (account == address(0)) revert InvalidAccount();
        if (actorType == ActorType.None) revert InvalidActorType();
        if (licenceExpiry <= block.timestamp) revert InvalidLicenceExpiry();
        Actor storage a = _actors[account];
        if (a.status != ActorStatus.None && a.status != ActorStatus.Pending) revert AlreadyRegistered(account);
        a.actorType = actorType;
        a.status = ActorStatus.Active;
        a.gln = gln;
        a.licenceExpiry = licenceExpiry;
        a.capabilities = capabilities;
        a.uri = uri;
        _syncRole(account);
        emit ActorRegistered(account, actorType, gln, capabilities, licenceExpiry);
    }

    /// @notice Activate, suspend or revoke an actor. Revocation is final; a pending request can only be revoked.
    function setActorStatus(address account, ActorStatus status) external restricted {
        Actor storage a = _actors[account];
        ActorStatus current = a.status;
        bool valid = false;
        if (current == ActorStatus.Active) valid = status == ActorStatus.Suspended || status == ActorStatus.Revoked;
        else if (current == ActorStatus.Suspended) valid = status == ActorStatus.Active || status == ActorStatus.Revoked;
        else if (current == ActorStatus.Pending) valid = status == ActorStatus.Revoked;
        if (!valid) revert InvalidStatusTransition(current, status);
        a.status = status;
        _syncRole(account);
        emit ActorStatusChanged(account, status);
    }

    function setCapabilities(address account, uint32 capabilities) external restricted {
        Actor storage a = _actors[account];
        if (a.status == ActorStatus.None) revert UnknownActor(account);
        a.capabilities = capabilities;
        emit CapabilitiesChanged(account, capabilities);
    }

    function renewLicence(address account, uint64 licenceExpiry) external restricted {
        Actor storage a = _actors[account];
        if (a.status == ActorStatus.None) revert UnknownActor(account);
        if (licenceExpiry <= block.timestamp) revert InvalidLicenceExpiry();
        a.licenceExpiry = licenceExpiry;
        emit LicenceRenewed(account, licenceExpiry);
    }

    // ---------------------------------------------------------------------
    // Products
    // ---------------------------------------------------------------------

    /// @notice A licensed manufacturer registers a product with its full storage profile (pending approval).
    function registerProduct(
        uint64 gtin,
        string calldata name,
        bytes32 marketingAuthorization,
        StorageProfile calldata profile,
        string calldata uri
    ) external restricted {
        if (!isActive(msg.sender) || _actors[msg.sender].actorType != ActorType.Manufacturer) {
            revert NotActiveManufacturer(msg.sender);
        }
        if (gtin == 0) revert InvalidGtin();
        Product storage p = _products[gtin];
        if (p.status != ProductStatus.None) revert ProductExists(gtin);
        _validateProfile(profile);
        p.gtin = gtin;
        p.manufacturer = msg.sender;
        p.status = ProductStatus.Pending;
        p.marketingAuthorization = marketingAuthorization;
        p.profile = profile;
        p.name = name;
        p.uri = uri;
        emit ProductRegistered(gtin, msg.sender, name, marketingAuthorization);
    }

    function approveProduct(uint64 gtin) external restricted {
        Product storage p = _products[gtin];
        if (p.status != ProductStatus.Pending) revert InvalidProductStatusTransition(p.status, ProductStatus.Approved);
        p.status = ProductStatus.Approved;
        emit ProductStatusChanged(gtin, ProductStatus.Approved);
    }

    /// @notice Suspend, re-approve or withdraw a product. Withdrawal is final.
    function setProductStatus(uint64 gtin, ProductStatus status) external restricted {
        Product storage p = _products[gtin];
        ProductStatus current = p.status;
        bool valid = false;
        if (current == ProductStatus.Approved) valid = status == ProductStatus.Suspended || status == ProductStatus.Withdrawn;
        else if (current == ProductStatus.Suspended) valid = status == ProductStatus.Approved || status == ProductStatus.Withdrawn;
        else if (current == ProductStatus.Pending) valid = status == ProductStatus.Withdrawn;
        if (!valid) revert InvalidProductStatusTransition(current, status);
        p.status = status;
        emit ProductStatusChanged(gtin, status);
    }

    // ---------------------------------------------------------------------
    // Service directory (runtime wiring between PharmaChain contracts)
    // ---------------------------------------------------------------------

    function setService(bytes32 key, address target) external restricted {
        _services[key] = target;
        emit ServiceSet(key, target);
    }

    function service(bytes32 key) external view returns (address) {
        return _services[key];
    }

    // ---------------------------------------------------------------------
    // Views
    // ---------------------------------------------------------------------

    /// @notice True if the actor is active and its licence has not expired.
    function isActive(address account) public view returns (bool) {
        Actor storage a = _actors[account];
        return a.status == ActorStatus.Active && a.licenceExpiry > block.timestamp;
    }

    function actorTypeOf(address account) external view returns (ActorType) {
        return _actors[account].actorType;
    }

    function capabilitiesOf(address account) external view returns (uint32) {
        return _actors[account].capabilities;
    }

    function getActor(address account) external view returns (Actor memory) {
        return _actors[account];
    }

    function getProduct(uint64 gtin) external view returns (Product memory) {
        return _products[gtin];
    }

    function productCore(uint64 gtin) external view returns (address manufacturer, ProductStatus status) {
        Product storage p = _products[gtin];
        return (p.manufacturer, p.status);
    }

    function storageProfileOf(uint64 gtin) external view returns (StorageProfile memory) {
        return _products[gtin].profile;
    }

    /// @notice Capabilities a holder must be certified for to receive this product.
    function requiredCapabilities(uint64 gtin) public view returns (uint32 caps) {
        StorageProfile storage s = _products[gtin].profile;
        StorageClass c = s.storageClass;
        if (c == StorageClass.Frozen) caps |= Flags.CAP_FROZEN;
        else if (c == StorageClass.Refrigerated) caps |= Flags.CAP_REFRIGERATED;
        else if (c == StorageClass.Cool) caps |= Flags.CAP_COOL;
        else if (c == StorageClass.ControlledRoom) caps |= Flags.CAP_CONTROLLED_ROOM;
        else if (c == StorageClass.Below30) caps |= Flags.CAP_BELOW_30;

        Segregation g = s.segregation;
        if (g == Segregation.Narcotic) caps |= Flags.CAP_NARCOTICS;
        else if (g == Segregation.Cytotoxic) caps |= Flags.CAP_CYTOTOXIC;
        else if (g == Segregation.MedicalGas) caps |= Flags.CAP_MEDICAL_GAS;
        else if (g == Segregation.Radiopharmaceutical) caps |= Flags.CAP_RADIOPHARMA;

        if (s.handlingFlags & Flags.HANDLING_HUMIDITY_SENSITIVE != 0) caps |= Flags.CAP_HUMIDITY_CONTROL;
        if (s.handlingFlags & Flags.HANDLING_LIGHT_SENSITIVE != 0) caps |= Flags.CAP_LIGHT_PROTECTION;
    }

    /// @notice Operational AccessManager role granted to an active actor of this type.
    function roleForType(ActorType t) public pure returns (uint64) {
        if (t == ActorType.Manufacturer) return PharmaRoles.MANUFACTURER;
        if (t == ActorType.QCLab) return PharmaRoles.QUALITY;
        if (t == ActorType.Customs) return PharmaRoles.CUSTOMS;
        if (t == ActorType.HospitalPharmacy || t == ActorType.Pharmacy) return PharmaRoles.DISPENSER;
        if (t == ActorType.Disposal) return PharmaRoles.DISPOSAL;
        if (t == ActorType.CentralSupply) return PharmaRoles.PLANNER;
        return PharmaRoles.NONE; // regulator roles are granted by the admin, others only need an active licence
    }

    // ---------------------------------------------------------------------
    // Internal
    // ---------------------------------------------------------------------

    function _syncRole(address account) internal {
        Actor storage a = _actors[account];
        uint64 role = roleForType(a.actorType);
        if (role == PharmaRoles.NONE) return;
        IAccessManager manager = IAccessManager(authority());
        if (a.status == ActorStatus.Active) {
            manager.grantRole(role, account, 0);
        } else {
            manager.revokeRole(role, account);
        }
    }

    function _validateProfile(StorageProfile calldata s) internal pure {
        if (s.storageClass == StorageClass.Unset) revert InvalidStorageProfile("CLASS_UNSET");
        if (s.minTempCx100 >= s.maxTempCx100) revert InvalidStorageProfile("TEMP_RANGE");
        if (s.minExcursionTempCx100 > s.minTempCx100 || s.maxExcursionTempCx100 < s.maxTempCx100) {
            revert InvalidStorageProfile("EXCURSION_RANGE");
        }
        if (s.minRhBp > s.maxRhBp || s.maxRhBp > MAX_RH_BP) revert InvalidStorageProfile("RH_RANGE");
        if (s.handlingFlags & Flags.HANDLING_HAS_MKT_LIMIT != 0 && s.deltaHJPerMol == 0) {
            revert InvalidStorageProfile("MKT_DELTA_H");
        }
    }
}
