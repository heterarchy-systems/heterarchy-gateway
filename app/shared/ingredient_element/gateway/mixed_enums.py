"""Closed vocabulary for Gateway mixed-composition responses and filters."""

from enum import IntEnum, StrEnum


class MixedBackendEnum(StrEnum):
    """Backend owning one Mixed dependency result."""

    FORGE = "forge"
    ORCHESTRATION = "orchestration"
    GATEWAY = "gateway"


class MixedDependencyFailureTagEnum(StrEnum):
    """Discriminator for the four typed dependency failure contracts."""

    FORGE_SOURCE = "forge_source"
    ORCHESTRATION_SOURCE = "orchestration_source"
    FORGE_GATEWAY = "forge_gateway"
    ORCHESTRATION_GATEWAY = "orchestration_gateway"
    MIXED_GATEWAY_TIMEOUT = "mixed_gateway_timeout"


class MixedOverviewQueryKeyEnum(StrEnum):
    """Exact snake-case query keys accepted by the DAG-run overview route."""

    FORGE_REQUEST_ID = "forge_request_id"
    WORKSPACE_REVISION = "workspace_revision"
    LOCATION_ID = "location_id"
    EXPECTED_REVISION = "expected_revision"
    RELATIVE_ROOT = "relative_root"
    RUN_STATE = "run_state"
    SETTLED_ONLY = "settled_only"


class WorkspaceSkillsQueryKeyEnum(StrEnum):
    """Exact camelCase query keys accepted by the workspace-skills route."""

    WORKSPACE_ID = "workspaceId"


class SkillScopeEnum(StrEnum):
    """Closed catalog origins for discovered local SKILL.md entries."""

    WORKSPACE = "workspace"
    GLOBAL = "global"
    PLUGIN = "plugin"


class MixedSkillsCacheBudgetEnum(IntEnum):
    """TTL and bounded stat-fingerprint budgets for workspace skill catalog caching."""

    CATALOG_CACHE_TTL_SECONDS = 45
    FINGERPRINT_MAX_ENTRIES = 2_048


class MixedCacheKeyPrefixEnum(StrEnum):
    """Logical Redis cache key prefixes owned by Mixed BFF read compositions."""

    WORKSPACE_SKILLS = "mixed:skills:"
