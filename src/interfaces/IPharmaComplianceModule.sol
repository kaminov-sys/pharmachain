// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

/// @notice Pluggable transfer rule for PharmaBatch (pattern inspired by ERC-3643 compliance modules).
/// @dev Called (as a view) for every batch transfer between two holders, after the built-in rules.
///      The regulator adds or removes modules at runtime without redeploying the token.
interface IPharmaComplianceModule {
    /// @return ok true if the transfer is allowed
    /// @return reason short machine-readable reason when not allowed (e.g. "NARCOTIC_QUOTA")
    function check(address operator, address from, address to, uint256 batchId, uint256 amount)
        external
        view
        returns (bool ok, bytes32 reason);
}
