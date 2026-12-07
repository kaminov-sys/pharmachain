// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ConditionReport} from "../PharmaTypes.sol";

/// @notice Subset of PharmaBatch used by PharmaLogistics.
interface IPharmaBatch {
    function balanceOf(address account, uint256 id) external view returns (uint256);
    function availableOf(address holder, uint256 batchId) external view returns (uint256);
    function gtinOf(uint256 batchId) external view returns (uint64);
    function checkTransfer(address from, address to, uint256 batchId, uint256 amount)
        external
        view
        returns (bool ok, bytes32 reason);
    function reserve(address holder, uint256 batchId, uint256 amount) external;
    function release(address holder, uint256 batchId, uint256 amount) external;
    function logisticsTransfer(address from, address to, uint256 batchId, uint256 amount) external;
    function recordTransitCondition(uint256 batchId, address holder, ConditionReport calldata report, bool custodyGap)
        external;
}
