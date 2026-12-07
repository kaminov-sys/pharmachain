// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ActorType, ProductStatus, StorageProfile} from "../PharmaTypes.sol";

/// @notice Read interface of PharmaRegistry used by other PharmaChain contracts.
interface IPharmaRegistry {
    function isActive(address account) external view returns (bool);
    function actorTypeOf(address account) external view returns (ActorType);
    function capabilitiesOf(address account) external view returns (uint32);
    function productCore(uint64 gtin) external view returns (address manufacturer, ProductStatus status);
    function storageProfileOf(uint64 gtin) external view returns (StorageProfile memory);
    function requiredCapabilities(uint64 gtin) external view returns (uint32);
}
