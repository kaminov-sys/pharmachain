// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {AccessManager} from "@openzeppelin/contracts/access/manager/AccessManager.sol";
import {PharmaRegistry} from "../src/PharmaRegistry.sol";
import {PharmaBatch} from "../src/PharmaBatch.sol";
import {IPharmaRegistry} from "../src/interfaces/IPharmaRegistry.sol";
import {PharmaRoles} from "../src/PharmaTypes.sol";

/// @notice Deploys and wires PharmaChain phase-1 contracts. Shared by the deploy script and the tests.
/// @dev Internal library functions execute in the caller's context, so `admin` must be the caller.
library PharmaSetup {
    struct Deployment {
        AccessManager manager;
        PharmaRegistry registry;
        PharmaBatch batch;
    }

    bytes32 internal constant SERVICE_BATCH = keccak256("PHARMA_BATCH");
    bytes32 internal constant SERVICE_ACCESS_MANAGER = keccak256("PHARMA_ACCESS_MANAGER");

    function deploy(address admin) internal returns (Deployment memory d) {
        d.manager = new AccessManager(admin);
        d.registry = new PharmaRegistry(address(d.manager));
        d.batch = new PharmaBatch(address(d.manager), IPharmaRegistry(address(d.registry)));
    }

    /// @param regulator account receiving the REGULATOR and QUALITY roles
    function configure(Deployment memory d, address regulator) internal {
        AccessManager m = d.manager;

        m.labelRole(PharmaRoles.REGULATOR, "REGULATOR");
        m.labelRole(PharmaRoles.REGISTRAR, "REGISTRAR");
        m.labelRole(PharmaRoles.MANUFACTURER, "MANUFACTURER");
        m.labelRole(PharmaRoles.QUALITY, "QUALITY");
        m.labelRole(PharmaRoles.CUSTOMS, "CUSTOMS");
        m.labelRole(PharmaRoles.DISPENSER, "DISPENSER");
        m.labelRole(PharmaRoles.DISPOSAL, "DISPOSAL");

        // Regulator powers (granted before role administration moves to the registry).
        m.grantRole(PharmaRoles.REGULATOR, regulator, 0);
        m.grantRole(PharmaRoles.QUALITY, regulator, 0);
        m.grantRole(PharmaRoles.REGISTRAR, address(d.registry), 0);

        // Operational roles can only be granted/revoked by the registry, i.e. through licensing.
        m.setRoleAdmin(PharmaRoles.MANUFACTURER, PharmaRoles.REGISTRAR);
        m.setRoleAdmin(PharmaRoles.QUALITY, PharmaRoles.REGISTRAR);
        m.setRoleAdmin(PharmaRoles.CUSTOMS, PharmaRoles.REGISTRAR);
        m.setRoleAdmin(PharmaRoles.DISPENSER, PharmaRoles.REGISTRAR);
        m.setRoleAdmin(PharmaRoles.DISPOSAL, PharmaRoles.REGISTRAR);

        _configureRegistry(m, d.registry);
        _configureBatch(m, d.batch);

        d.registry.setService(SERVICE_BATCH, address(d.batch));
        d.registry.setService(SERVICE_ACCESS_MANAGER, address(m));
    }

    function _configureRegistry(AccessManager m, PharmaRegistry r) private {
        bytes4[] memory reg = new bytes4[](7);
        reg[0] = PharmaRegistry.approveActor.selector;
        reg[1] = PharmaRegistry.registerActor.selector;
        reg[2] = PharmaRegistry.setActorStatus.selector;
        reg[3] = PharmaRegistry.setCapabilities.selector;
        reg[4] = PharmaRegistry.renewLicence.selector;
        reg[5] = PharmaRegistry.approveProduct.selector;
        reg[6] = PharmaRegistry.setProductStatus.selector;
        m.setTargetFunctionRole(address(r), reg, PharmaRoles.REGULATOR);

        bytes4[] memory mf = new bytes4[](1);
        mf[0] = PharmaRegistry.registerProduct.selector;
        m.setTargetFunctionRole(address(r), mf, PharmaRoles.MANUFACTURER);
        // setService stays ADMIN-only (default for unmapped selectors).
    }

    function _configureBatch(AccessManager m, PharmaBatch b) private {
        bytes4[] memory mf = new bytes4[](1);
        mf[0] = PharmaBatch.createBatch.selector;
        m.setTargetFunctionRole(address(b), mf, PharmaRoles.MANUFACTURER);

        bytes4[] memory q = new bytes4[](3);
        q[0] = PharmaBatch.qcDecision.selector;
        q[1] = PharmaBatch.quarantine.selector;
        q[2] = PharmaBatch.clearConditionBreach.selector;
        m.setTargetFunctionRole(address(b), q, PharmaRoles.QUALITY);

        bytes4[] memory c = new bytes4[](1);
        c[0] = PharmaBatch.customsClear.selector;
        m.setTargetFunctionRole(address(b), c, PharmaRoles.CUSTOMS);

        bytes4[] memory reg = new bytes4[](4);
        reg[0] = PharmaBatch.recall.selector;
        reg[1] = PharmaBatch.setRuleMask.selector;
        reg[2] = PharmaBatch.addModule.selector;
        reg[3] = PharmaBatch.removeModule.selector;
        m.setTargetFunctionRole(address(b), reg, PharmaRoles.REGULATOR);

        bytes4[] memory disp = new bytes4[](2);
        disp[0] = PharmaBatch.dispense.selector;
        disp[1] = PharmaBatch.dispenseBulk.selector;
        m.setTargetFunctionRole(address(b), disp, PharmaRoles.DISPENSER);

        bytes4[] memory dsp = new bytes4[](1);
        dsp[0] = PharmaBatch.destroy.selector;
        m.setTargetFunctionRole(address(b), dsp, PharmaRoles.DISPOSAL);
        // setRegistry stays ADMIN-only.
    }
}
