// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Script, console2} from "forge-std/Script.sol";
import {PharmaSetup} from "./PharmaSetup.sol";
import {ActorType} from "../src/PharmaTypes.sol";

/// @notice Deploys PharmaChain (AccessManager + PharmaRegistry + PharmaBatch + PharmaLogistics) and wires the roles.
/// Usage (keys stay in Foundry's encrypted keystore, never in plain text):
///   forge script script/Deploy.s.sol --rpc-url $SEPOLIA_RPC_URL --account deployer --broadcast --verify
/// Env (optional): REGULATOR (defaults to the deployer), REGULATOR_GLN.
contract Deploy is Script {
    function run() external returns (PharmaSetup.Deployment memory d) {
        vm.startBroadcast();
        (, address admin,) = vm.readCallers();
        address regulator = vm.envOr("REGULATOR", admin);

        d = PharmaSetup.deploy(admin);
        PharmaSetup.configure(d, regulator);

        // The regulator is also registered as an actor so its QC/quality actions pass the licence checks.
        if (regulator == admin) {
            d.registry.registerActor(
                regulator,
                ActorType.Regulator,
                uint64(vm.envOr("REGULATOR_GLN", uint256(0))),
                0,
                uint64(block.timestamp + 3650 days),
                ""
            );
        }
        vm.stopBroadcast();

        console2.log("AccessManager :", address(d.manager));
        console2.log("PharmaRegistry:", address(d.registry));
        console2.log("PharmaBatch   :", address(d.batch));
        console2.log("PharmaLogistics:", address(d.logistics));
        console2.log("Regulator     :", regulator);
    }
}
