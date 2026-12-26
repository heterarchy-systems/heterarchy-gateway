"""Closed Forge command and wire vocabularies observed from Forge Rust source."""

from enum import StrEnum


class ForgeCommandOpEnum(StrEnum):
    """Forge command names exposed through the command HTTP endpoint."""

    LOCATION_LIST = "location.list"
    LOCATION_REGISTER = "location.register"
    LOCATION_REMOVE = "location.remove"
    WORKSPACE_SCOPE_SNAPSHOT = "workspace.scope_snapshot"
    WORKSPACE_INVENTORY = "workspace.inventory"
    WORKSPACE_FIND = "workspace.find"
    WORKSPACE_REGISTRATION_PROBE = "workspace.registration_probe"
    WORKSPACE_REGISTER = "workspace.register"


class ForgeErrorCodeEnum(StrEnum):
    """Stable uppercase error codes returned in Forge failure envelopes."""

    FORGE_UNAVAILABLE = "FORGE_UNAVAILABLE"
    AUTH_FAILED = "AUTH_FAILED"
    WORKSPACE_CONFINEMENT_DENIED = "WORKSPACE_CONFINEMENT_DENIED"
    WORKSPACE_SCOPE_OVERLAP = "WORKSPACE_SCOPE_OVERLAP"
    WORKSPACE_ROOT_CONFLICT = "WORKSPACE_ROOT_CONFLICT"
    WORKSPACE_IDENTITY_CONFLICT = "WORKSPACE_IDENTITY_CONFLICT"
    WORKSPACE_NOT_REGISTERED = "WORKSPACE_NOT_REGISTERED"
    WORKSPACE_REMOVAL_BLOCKED = "WORKSPACE_REMOVAL_BLOCKED"
    INVALID_PATH_KIND = "INVALID_PATH_KIND"
    STALE_REVISION = "STALE_REVISION"
    LEASE_CONFLICT = "LEASE_CONFLICT"
    SOURCE_CONFLICT = "SOURCE_CONFLICT"
    PLANNING_CONFLICT = "PLANNING_CONFLICT"
    RESYNC_REQUIRED = "RESYNC_REQUIRED"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"
    INVALID_INPUT = "INVALID_INPUT"
    CAPACITY_EXCEEDED = "CAPACITY_EXCEEDED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"


class LocationStateEnum(StrEnum):
    """Lifecycle states for registered Forge Locations."""

    ENABLED = "enabled"
    DISABLED = "disabled"


class ForgeLocationRemovalModeKindEnum(StrEnum):
    """Closed removal mode tags accepted by Forge location.remove."""

    LIST_ONLY = "list_only"


class ForgeLocationRemovalCleanupEnum(StrEnum):
    """Closed cleanup outcomes reported by Forge location.remove."""

    LISTING_ONLY = "listing_only"


class WorkspaceInventoryEntryStatusEnum(StrEnum):
    """Tagged entry status returned by Forge workspace.inventory."""

    REGISTERED = "registered"
    UNAVAILABLE = "unavailable"
