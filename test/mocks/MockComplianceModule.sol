// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {IPharmaComplianceModule} from "../../src/interfaces/IPharmaComplianceModule.sol";

/// @notice Example pluggable rule: per-receiver cap on units received of a batch per call
///         (stand-in for a narcotics quota module).
contract MockComplianceModule is IPharmaComplianceModule {
    uint256 public immutable maxPerTransfer;

    constructor(uint256 maxPerTransfer_) {
        maxPerTransfer = maxPerTransfer_;
    }

    function check(address, address, address, uint256, uint256 amount) external view returns (bool, bytes32) {
        if (amount > maxPerTransfer) return (false, "QUOTA_EXCEEDED");
        return (true, bytes32(0));
    }
}
