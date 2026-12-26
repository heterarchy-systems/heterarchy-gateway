"""Immutable wire DTOs for common Forge command envelope values."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import JsonValue

from app.forge.application.inner_dto.types.forge_envelope_types import (
    ForgeCommandEnvelopeDict,
    ForgeCommandOutcomeDict,
    ForgeCommandResponseDict,
    ForgeDagRunSettlementReadbackDict,
    ForgeDagRunWorkspaceReadbackDict,
    ForgeDirectTokenPrincipalDict,
    ForgeErrorDtoDict,
    ForgeErrorReadbackDict,
    ForgeFailureEnvelopeDict,
    ForgeLocatorDict,
    ForgeOAuthGrantPrincipalDict,
    ForgeSessionActorDict,
    ForgeSuccessEnvelopeDict,
    ForgeTrustedStdioPrincipalDict,
    ForgeWireErrorDict,
    ForgeWorkspaceScopeDict,
)
from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
    ForgeReadbackKindEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeLocatorDto:
    """Immutable Source locator value."""

    location_id: UUID
    expected_revision: Int64
    relative_root: str

    def to_dict(self) -> ForgeLocatorDict:
        """Serialize locator fields using their exact Forge wire names.

        Args:
            None.
        Return:
            Typed locator object.
        """
        result: ForgeLocatorDict = ForgeLocatorDict(
            location_id=str(self.location_id),
            expected_revision=self.expected_revision,
            relative_root=self.relative_root,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunWorkspaceReadbackDto:
    """Immutable DAG-run workspace readback identity."""

    workspace_id: UUID
    dag_run_id: UUID
    member_id: UUID

    def to_dict(self) -> ForgeDagRunWorkspaceReadbackDict:
        """Serialize the exact DAG-run workspace readback tag and identity.

        Args:
            None.
        Return:
            Typed DAG-run workspace readback key.
        """
        result: ForgeDagRunWorkspaceReadbackDict = ForgeDagRunWorkspaceReadbackDict(
            kind=ForgeReadbackKindEnum.DAG_RUN_WORKSPACE,
            workspace_id=self.workspace_id,
            dag_run_id=self.dag_run_id,
            member_id=self.member_id,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDagRunSettlementReadbackDto:
    """Immutable DAG-run settlement readback identity."""

    workspace_id: UUID
    dag_run_id: UUID
    settlement_id: UUID

    def to_dict(self) -> ForgeDagRunSettlementReadbackDict:
        """Serialize the exact DAG-run settlement readback tag and identity.

        Args:
            None.
        Return:
            Typed DAG-run settlement readback key.
        """
        result: ForgeDagRunSettlementReadbackDict = ForgeDagRunSettlementReadbackDict(
            kind=ForgeReadbackKindEnum.DAG_RUN_SETTLEMENT,
            workspace_id=self.workspace_id,
            dag_run_id=self.dag_run_id,
            settlement_id=self.settlement_id,
        )
        return result


type ForgeErrorReadbackDto = ForgeDagRunWorkspaceReadbackDto | ForgeDagRunSettlementReadbackDto


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWireErrorDto:
    """Immutable sanitized failure details from Forge."""

    code: ForgeErrorCodeEnum
    message: str
    category: str
    retryable: bool
    recovery_action: str
    recovery_hint: str
    readback: ForgeErrorReadbackDto | None

    def to_dict(self) -> ForgeErrorDtoDict:
        """Serialize the complete Forge error contract.

        Args:
            None.
        Return:
            Typed Forge error details.
        """
        readback = _readback_to_dict(readback=self.readback)
        result: ForgeErrorDtoDict = ForgeWireErrorDict(
            code=self.code,
            message=self.message,
            category=self.category,
            retryable=self.retryable,
            recovery_action=self.recovery_action,
            recovery_hint=self.recovery_hint,
            readback=readback,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWorkspaceScopeDto:
    """Immutable resolved Workspace scope DTO."""

    workspace_id: UUID
    workspace_revision: Int64
    locator: ForgeLocatorDto

    def to_dict(self) -> ForgeWorkspaceScopeDict:
        """Serialize the exact Forge scope object.

        Args:
            None.
        Return:
            Typed Workspace scope object.
        """
        result: ForgeWorkspaceScopeDict = ForgeWorkspaceScopeDict(
            workspace_id=str(self.workspace_id),
            workspace_revision=self.workspace_revision,
            locator=self.locator.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeTrustedStdioPrincipalDto:
    """Immutable trusted stdio principal DTO omitting token_id and grant_id."""

    def to_dict(self) -> ForgeTrustedStdioPrincipalDict:
        """Serialize trusted_stdio principal matching Forge deny_unknown_fields.

        Args:
            None.
        Return:
            Typed trusted_stdio principal dictionary.
        """
        result: ForgeTrustedStdioPrincipalDict = ForgeTrustedStdioPrincipalDict(
            kind="trusted_stdio",
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeDirectTokenPrincipalDto:
    """Immutable direct token principal DTO carrying only token_id."""

    token_id: UUID

    def to_dict(self) -> ForgeDirectTokenPrincipalDict:
        """Serialize direct_token principal matching Forge deny_unknown_fields.

        Args:
            None.
        Return:
            Typed direct_token principal dictionary.
        """
        result: ForgeDirectTokenPrincipalDict = ForgeDirectTokenPrincipalDict(
            kind="direct_token",
            token_id=str(self.token_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeOAuthGrantPrincipalDto:
    """Immutable OAuth grant principal DTO carrying only grant_id."""

    grant_id: UUID

    def to_dict(self) -> ForgeOAuthGrantPrincipalDict:
        """Serialize oauth_grant principal matching Forge deny_unknown_fields.

        Args:
            None.
        Return:
            Typed oauth_grant principal dictionary.
        """
        result: ForgeOAuthGrantPrincipalDict = ForgeOAuthGrantPrincipalDict(
            kind="oauth_grant",
            grant_id=str(self.grant_id),
        )
        return result


type ForgePrincipalDto = (
    ForgeTrustedStdioPrincipalDto | ForgeDirectTokenPrincipalDto | ForgeOAuthGrantPrincipalDto
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeSessionActorDto:
    """Immutable caller identity DTO for mutating Forge operations."""

    session_id: UUID
    principal: ForgePrincipalDto
    workspace_id: UUID

    def to_dict(self) -> ForgeSessionActorDict:
        """Serialize the actor fields used by Forge's strict payload parsers.

        Args:
            None.
        Return:
            Typed session actor object.
        """
        result: ForgeSessionActorDict = ForgeSessionActorDict(
            session_id=str(self.session_id),
            principal=self.principal.to_dict(),
            workspace_id=str(self.workspace_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandEnvelopeDto:
    """Immutable versioned Forge request envelope."""

    forge_api: int
    request_id: UUID
    op: ForgeCommandOpEnum
    payload: JsonValue

    def to_dict(self) -> ForgeCommandEnvelopeDict:
        """Serialize a command envelope without regenerating its identity.

        Args:
            None.
        Return:
            Complete typed Forge request envelope.
        """
        result: ForgeCommandEnvelopeDict = ForgeCommandEnvelopeDict(
            forge_api=self.forge_api,
            request_id=str(self.request_id),
            op=self.op.value,
            payload=self.payload,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandSuccessEnvelopeDto[ResultDictT]:
    """Immutable success envelope around an operation-specific result DTO."""

    forge_api: int
    request_id: UUID
    result: ResultDictT

    def to_dict(self) -> ForgeSuccessEnvelopeDict[ResultDictT]:
        """Serialize the common successful Forge response envelope.

        Args:
            None.
        Return:
            Typed successful response envelope.
        """
        result: ForgeSuccessEnvelopeDict[ResultDictT] = ForgeSuccessEnvelopeDict(
            forge_api=self.forge_api,
            request_id=self.request_id,
            ok=True,
            result=self.result,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandFailureEnvelopeDto:
    """Immutable failure envelope preserving Source status and request identity."""

    forge_api: int
    request_id: UUID
    error: ForgeWireErrorDto

    def to_dict(self) -> ForgeFailureEnvelopeDict:
        """Serialize the common failed Forge response envelope.

        Args:
            None.
        Return:
            Typed failed response envelope.
        """
        result: ForgeFailureEnvelopeDict = ForgeFailureEnvelopeDict(
            forge_api=self.forge_api,
            request_id=self.request_id,
            ok=False,
            error=self.error.to_dict(),
        )
        return result


type ForgeCommandBodyDto[ResultDictT] = (
    ForgeCommandSuccessEnvelopeDto[ResultDictT] | ForgeCommandFailureEnvelopeDto
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandOutcomeDto[ResultDictT]:
    """Immutable HTTP status and typed Forge response envelope."""

    status_code: int
    response: ForgeCommandBodyDto[ResultDictT]

    def to_dict(self) -> ForgeCommandOutcomeDict[ResultDictT]:
        """Serialize the status and nested response envelope for the route.

        Args:
            None.
        Return:
            Typed status and JSON response payload.
        """
        if isinstance(self.response, ForgeCommandSuccessEnvelopeDto):
            response: ForgeCommandResponseDict[ResultDictT] = self.response.to_dict()
        else:
            response = self.response.to_dict()
        result: ForgeCommandOutcomeDict[ResultDictT] = ForgeCommandOutcomeDict(
            status_code=self.status_code,
            response=response,
        )
        return result


def _readback_to_dict(
    readback: ForgeErrorReadbackDto | None,
) -> ForgeErrorReadbackDict | None:
    """Serialize a source-omitted readback identity when present."""
    if isinstance(readback, ForgeDagRunWorkspaceReadbackDto):
        result: ForgeErrorReadbackDict | None = readback.to_dict()
    elif isinstance(readback, ForgeDagRunSettlementReadbackDto):
        result = readback.to_dict()
    else:
        result = None
    return result
