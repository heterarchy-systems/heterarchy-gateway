"""Immutable DTOs for shared Orchestration execution wire values."""

from dataclasses import dataclass

from app.orchestration.application.inner_dto.types.orchestration_execution_types import (
    ExecutionPermissionsDict,
    ExecutionPreferenceDict,
    ExecutionPreferenceResultDict,
    PrincipalIdentityResultDict,
)
from app.shared.ingredient_element.orchestration.principal_enums import PrincipalKindEnum
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionPreferenceDto:
    """Immutable CLI execution preference value."""

    cli_engine: CliEngineEnum
    preferred_model: str
    preferred_reasoning: str | None
    capabilities: tuple[str, ...]
    role_prompt_digest_hex: str | None

    def to_dict(self) -> ExecutionPreferenceDict:
        """Serialize the execution preference to Orchestration wire names.

        Args:
            None.
        Return:
            Complete execution preference wire dictionary.
        """
        result = ExecutionPreferenceDict(
            cliEngine=self.cli_engine.value,
            preferredModel=self.preferred_model,
            preferredReasoning=self.preferred_reasoning,
            capabilities=list(self.capabilities),
            rolePromptDigestHex=self.role_prompt_digest_hex,
        )
        return result

    def to_schema_dict(self) -> ExecutionPreferenceResultDict:
        """Serialize a validated preference while retaining its enum value.

        Args:
            None.
        Return:
            Complete typed execution preference result.
        """
        result = ExecutionPreferenceResultDict(
            cliEngine=self.cli_engine,
            preferredModel=self.preferred_model,
            preferredReasoning=self.preferred_reasoning,
            capabilities=list(self.capabilities),
            rolePromptDigestHex=self.role_prompt_digest_hex,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class PrincipalIdentityDto:
    """Immutable principal discriminator and identifier."""

    kind: PrincipalKindEnum
    id: str

    def to_schema_dict(self) -> PrincipalIdentityResultDict:
        """Serialize a validated identity while retaining its principal enum.

        Args:
            None.
        Return:
            Complete typed principal identity result.
        """
        result = PrincipalIdentityResultDict(kind=self.kind, id=self.id)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionPermissionsDto:
    """Immutable sandbox permission flags."""

    allow_workspace_write: bool
    allow_local_shell: bool
    allow_network: bool

    def to_dict(self) -> ExecutionPermissionsDict:
        """Serialize execution permission flags to Orchestration wire names.

        Args:
            None.
        Return:
            Complete execution permissions wire dictionary.
        """
        result = ExecutionPermissionsDict(
            allowWorkspaceWrite=self.allow_workspace_write,
            allowLocalShell=self.allow_local_shell,
            allowNetwork=self.allow_network,
        )
        return result
