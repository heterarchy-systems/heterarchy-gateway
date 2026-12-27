"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from typing_extensions import TypedDict

from app.shared.ingredient_element.orchestration.principal_enums import PrincipalKindEnum
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum


class ExecutionPreferenceDict(TypedDict, total=True, closed=True):
    """Source wire fields for a reusable CLI execution preference."""

    cliEngine: str
    preferredModel: str
    preferredReasoning: str | None
    capabilities: list[str]
    rolePromptDigestHex: str | None


class ExecutionPreferenceResultDict(TypedDict, total=True, closed=True):
    """Typed Profile result fields retaining the validated CLI enum."""

    cliEngine: CliEngineEnum
    preferredModel: str
    preferredReasoning: str | None
    capabilities: list[str]
    rolePromptDigestHex: str | None


class PrincipalIdentityResultDict(TypedDict, total=True, closed=True):
    """Typed result fields retaining the validated principal enum."""

    kind: PrincipalKindEnum
    id: str


class ExecutionPermissionsDict(TypedDict, total=True, closed=True):
    """Source wire fields for execution permission flags."""

    allowWorkspaceWrite: bool
    allowLocalShell: bool
    allowNetwork: bool
