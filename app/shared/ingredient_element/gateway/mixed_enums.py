"""Closed vocabulary for Gateway mixed-composition responses and filters."""

from enum import IntEnum, StrEnum


class MixedBackendEnum(StrEnum):
    """Backend owning one Mixed dependency result."""

    FORGE = "forge"
    GATEWAY = "gateway"


class MixedDependencyFailureTagEnum(StrEnum):
    """Discriminator for the typed dependency failure contracts."""

    FORGE_SOURCE = "forge_source"
    FORGE_GATEWAY = "forge_gateway"
    MIXED_GATEWAY_TIMEOUT = "mixed_gateway_timeout"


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
