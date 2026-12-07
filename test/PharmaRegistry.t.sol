// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {IAccessManaged} from "@openzeppelin/contracts/access/manager/IAccessManaged.sol";
import {PharmaBase} from "./PharmaBase.t.sol";
import {PharmaRegistry} from "../src/PharmaRegistry.sol";
import {
    PharmaRoles,
    ActorType,
    ActorStatus,
    ProductStatus,
    StorageProfile,
    StorageClass,
    Segregation,
    Flags
} from "../src/PharmaTypes.sol";

contract PharmaRegistryTest is PharmaBase {
    function test_RegisterActor_grantsOperationalRole() public view {
        (bool isMember,) = manager.hasRole(PharmaRoles.MANUFACTURER, manufacturer);
        assertTrue(isMember);
        (isMember,) = manager.hasRole(PharmaRoles.QUALITY, qcLab);
        assertTrue(isMember);
        (isMember,) = manager.hasRole(PharmaRoles.DISPENSER, hospital);
        assertTrue(isMember);
        (isMember,) = manager.hasRole(PharmaRoles.DISPENSER, pharmacy);
        assertTrue(isMember);
        (isMember,) = manager.hasRole(PharmaRoles.DISPOSAL, disposal);
        assertTrue(isMember);
        // distributors and care units need no operational role, only an active licence
        (isMember,) = manager.hasRole(PharmaRoles.DISPENSER, distributor);
        assertFalse(isMember);
    }

    function test_SelfServiceRequest_thenApproval() public {
        address wholesaler = makeAddr("wholesaler");
        vm.prank(wholesaler);
        registry.requestRegistration(ActorType.Distributor, 6_110_000_000_099, "ipfs://profile");
        assertEq(uint8(registry.getActor(wholesaler).status), uint8(ActorStatus.Pending));
        assertFalse(registry.isActive(wholesaler));

        vm.prank(regulator);
        registry.approveActor(wholesaler, Flags.CAP_CONTROLLED_ROOM, licenceExpiry);
        assertTrue(registry.isActive(wholesaler));
        assertEq(registry.capabilitiesOf(wholesaler), Flags.CAP_CONTROLLED_ROOM);
    }

    function test_RequestRegistration_cannotSelfDeclareRegulator() public {
        vm.prank(outsider);
        vm.expectRevert(PharmaRegistry.InvalidActorType.selector);
        registry.requestRegistration(ActorType.Regulator, 1, "");
    }

    function test_RequestRegistration_cannotOverwriteExistingActor() public {
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaRegistry.AlreadyRegistered.selector, manufacturer));
        registry.requestRegistration(ActorType.Pharmacy, 1, "");
    }

    function test_Suspend_revokesRole_reactivate_restoresIt() public {
        vm.prank(regulator);
        registry.setActorStatus(pharmacy, ActorStatus.Suspended);
        (bool isMember,) = manager.hasRole(PharmaRoles.DISPENSER, pharmacy);
        assertFalse(isMember);
        assertFalse(registry.isActive(pharmacy));

        vm.prank(regulator);
        registry.setActorStatus(pharmacy, ActorStatus.Active);
        (isMember,) = manager.hasRole(PharmaRoles.DISPENSER, pharmacy);
        assertTrue(isMember);
    }

    function test_Revoked_isFinal() public {
        vm.startPrank(regulator);
        registry.setActorStatus(pharmacy, ActorStatus.Revoked);
        vm.expectRevert(
            abi.encodeWithSelector(
                PharmaRegistry.InvalidStatusTransition.selector, ActorStatus.Revoked, ActorStatus.Active
            )
        );
        registry.setActorStatus(pharmacy, ActorStatus.Active);
        vm.stopPrank();
    }

    function test_LicenceExpiry_makesActorInactive() public {
        assertTrue(registry.isActive(pharmacy));
        vm.warp(licenceExpiry);
        assertFalse(registry.isActive(pharmacy));
        vm.prank(regulator);
        registry.renewLicence(pharmacy, uint64(block.timestamp + 365 days));
        assertTrue(registry.isActive(pharmacy));
    }

    function test_OnlyRegulator_canRegisterActors() public {
        vm.prank(outsider);
        vm.expectRevert(abi.encodeWithSelector(IAccessManaged.AccessManagedUnauthorized.selector, outsider));
        registry.registerActor(outsider, ActorType.Pharmacy, 1, 0, licenceExpiry, "");
    }

    function test_Admin_cannotGrantOperationalRolesDirectly() public {
        // role administration belongs to the registry (licensing), not to the deployer
        vm.expectRevert();
        manager.grantRole(PharmaRoles.DISPENSER, outsider, 0);
    }

    function test_RegisterProduct_onlyManufacturerRole() public {
        vm.prank(distributor);
        vm.expectRevert(abi.encodeWithSelector(IAccessManaged.AccessManagedUnauthorized.selector, distributor));
        registry.registerProduct(42, "X", bytes32(0), paracetamolProfile(), "");
    }

    function test_RegisterProduct_rejectsInvalidProfiles() public {
        StorageProfile memory p = paracetamolProfile();
        p.storageClass = StorageClass.Unset;
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaRegistry.InvalidStorageProfile.selector, bytes32("CLASS_UNSET")));
        registry.registerProduct(42, "X", bytes32(0), p, "");

        p = paracetamolProfile();
        p.maxExcursionTempCx100 = p.maxTempCx100 - 1;
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaRegistry.InvalidStorageProfile.selector, bytes32("EXCURSION_RANGE")));
        registry.registerProduct(42, "X", bytes32(0), p, "");

        p = paracetamolProfile();
        p.maxRhBp = 10_001;
        vm.prank(manufacturer);
        vm.expectRevert(abi.encodeWithSelector(PharmaRegistry.InvalidStorageProfile.selector, bytes32("RH_RANGE")));
        registry.registerProduct(42, "X", bytes32(0), p, "");
    }

    function test_ProductLifecycle() public {
        vm.prank(manufacturer);
        registry.registerProduct(42, "New drug", keccak256("AMM-42"), paracetamolProfile(), "");
        (address mf, ProductStatus s) = registry.productCore(42);
        assertEq(mf, manufacturer);
        assertEq(uint8(s), uint8(ProductStatus.Pending));

        vm.startPrank(regulator);
        registry.approveProduct(42);
        registry.setProductStatus(42, ProductStatus.Suspended);
        registry.setProductStatus(42, ProductStatus.Withdrawn);
        vm.expectRevert(
            abi.encodeWithSelector(
                PharmaRegistry.InvalidProductStatusTransition.selector, ProductStatus.Withdrawn, ProductStatus.Approved
            )
        );
        registry.setProductStatus(42, ProductStatus.Approved);
        vm.stopPrank();
    }

    function test_RequiredCapabilities() public view {
        assertEq(
            registry.requiredCapabilities(GTIN_INSULIN), Flags.CAP_REFRIGERATED | Flags.CAP_LIGHT_PROTECTION
        );
        assertEq(
            registry.requiredCapabilities(GTIN_PARACETAMOL), Flags.CAP_CONTROLLED_ROOM | Flags.CAP_HUMIDITY_CONTROL
        );
        assertEq(registry.requiredCapabilities(GTIN_MORPHINE), Flags.CAP_CONTROLLED_ROOM | Flags.CAP_NARCOTICS);
    }

    function test_ServiceDirectory() public view {
        assertEq(registry.service(keccak256("PHARMA_BATCH")), address(batch));
        assertEq(registry.service(keccak256("PHARMA_ACCESS_MANAGER")), address(manager));
    }

    function testFuzz_RequiredCapabilities_alwaysIncludeStorageClass(uint8 cls, uint8 seg, uint16 flags) public {
        StorageProfile memory p = paracetamolProfile();
        p.storageClass = StorageClass(bound(cls, 1, 5));
        p.segregation = Segregation(bound(seg, 0, 4));
        p.handlingFlags = flags & ~Flags.HANDLING_HAS_MKT_LIMIT;
        vm.prank(manufacturer);
        registry.registerProduct(777, "Fuzz", bytes32(0), p, "");
        uint32 caps = registry.requiredCapabilities(777);
        uint32 classCap = uint32(1) << (uint8(p.storageClass) - 1);
        assertEq(caps & classCap, classCap);
    }
}

