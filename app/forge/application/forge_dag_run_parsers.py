"""Source normalization and response parsers for Forge DAG-run commands."""

from uuid import UUID

from pydantic import JsonValue

from app.forge.application.inner_dto.forge_dag_run_result_dto import (
    ForgeDagRunMemberOutputInnerDto,
    ForgeDagRunWorkspaceGetInnerDto,
    ForgeDagRunWorkspaceReceiptInnerDto,
    converge_inner_dto,
)
from app.forge.application.inner_dto.forge_dag_run_settlement_dto import (
    ForgeDagRunPurgeInnerDto,
    ForgeDagRunSettleInnerDto,
    ForgeDagRunSettlementGetInnerDto,
)
from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunConvergenceResponseDict,
    ForgeDagRunMemberOutputResponseDict,
    ForgeDagRunPurgeResponseDict,
    ForgeDagRunSettlementGetResponseDict,
    ForgeDagRunSettleResponseDict,
    ForgeDagRunWorkspaceGetResponseDict,
    ForgeDagRunWorkspaceReceiptResponseDict,
)
from app.forge.schema.dag_run.capture.forge_dag_run_capture_schema import (
    ForgeDagRunMemberCaptureRequest,
    ForgeDagRunMemberCaptureResult,
)
from app.forge.schema.dag_run.convergence.forge_dag_run_convergence_schema import (
    ForgeDagRunConvergeRequest,
    ForgeDagRunConvergeResult,
)
from app.forge.schema.dag_run.identity.forge_dag_run_identity_schema import (
    ForgeDagRunIdentity,
    ForgeDagRunMemberIdentity,
    ForgeDagRunMemberModeIdentity,
    ForgeDagRunSettlementReceiptIdentity,
    ForgeDagRunWorkspaceIdentity,
    ForgeDagRunWorkspaceModeIdentity,
    ForgeDagRunWorkspaceRunIdentity,
)
from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettlementGetRequest,
    ForgeDagRunSettlementGetResult,
    ForgeDagRunSettlementReceiptResult,
    ForgeDagRunSettleRequest,
    ForgeDagRunSettleResult,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunPurgeRequest,
    ForgeDagRunPurgeResult,
    ForgeDagRunWorkspaceGetRequest,
    ForgeDagRunWorkspaceGetResult,
    ForgeDagRunWorkspaceProvisionRequest,
    ForgeDagRunWorkspaceReceiptResult,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.utils.wire_type_validation import normalize_omitted_wire_fields


def parse_workspace_provision(
    request: ForgeDagRunWorkspaceProvisionRequest,
    payload: JsonValue,
) -> ForgeDagRunWorkspaceReceiptResponseDict:
    """Normalize only Forge's omitted completion field, then validate the result.

    Args:
        request: Original DAG-run workspace provision request for echo verification.
        payload: Decoded Forge provision result.
    Return:
        Strict Gateway response rebuilt from the immutable result DTO.
    """
    normalized_payload = normalize_omitted_wire_fields(payload=payload, field_names=("completed",))
    response = ForgeDagRunWorkspaceReceiptResult.model_validate(normalized_payload)
    _require_echo(
        expected=ForgeDagRunMemberIdentity(
            dag_run_id=request.dag_run_id,
            member_id=request.member_id,
        ),
        observed=ForgeDagRunMemberIdentity(
            dag_run_id=response.dag_run_id,
            member_id=response.member_id,
        ),
        identity_name="dag_run workspace receipt member identity",
    )
    _require_echo(
        expected=ForgeDagRunWorkspaceModeIdentity(mode=request.mode),
        observed=ForgeDagRunWorkspaceModeIdentity(mode=response.mode),
        identity_name="dag_run workspace receipt mode",
    )
    completed = response.completed
    if completed is not None:
        _require_echo(
            expected=ForgeDagRunMemberModeIdentity(
                dag_run_id=response.dag_run_id,
                member_id=response.member_id,
                mode=response.mode,
            ),
            observed=ForgeDagRunMemberModeIdentity(
                dag_run_id=completed.dag_run_id,
                member_id=completed.member_id,
                mode=completed.mode,
            ),
            identity_name="completed DAG-run member identity",
        )
    result_dto = ForgeDagRunWorkspaceReceiptInnerDto.from_schema(response=response)
    result = result_dto.to_dict()
    return result


def parse_workspace_get(
    request: ForgeDagRunWorkspaceGetRequest,
    payload: JsonValue,
) -> ForgeDagRunWorkspaceGetResponseDict:
    """Normalize Forge's omitted receipt and completed fields, then validate.

    Args:
        request: Original DAG-run workspace lookup request for echo verification.
        payload: Decoded Forge workspace lookup result.
    Return:
        Strict Gateway response rebuilt from the immutable result DTO.
    """
    normalized_payload = normalize_omitted_wire_fields(payload=payload, field_names=("receipt",))
    if isinstance(normalized_payload, dict) and isinstance(normalized_payload["receipt"], dict):
        normalized_payload["receipt"] = normalize_omitted_wire_fields(
            payload=normalized_payload["receipt"],
            field_names=("completed",),
        )
    response = ForgeDagRunWorkspaceGetResult.model_validate(normalized_payload)
    expected_identity = ForgeDagRunWorkspaceIdentity(
        workspace_id=request.scope.workspace_id,
        dag_run_id=request.dag_run_id,
        member_id=request.member_id,
    )
    observed_identity = ForgeDagRunWorkspaceIdentity(
        workspace_id=response.workspace_id,
        dag_run_id=response.dag_run_id,
        member_id=response.member_id,
    )
    _require_echo(
        expected=expected_identity,
        observed=observed_identity,
        identity_name="dag_run workspace lookup identity",
    )
    if response.found != (response.receipt is not None):
        raise ValueError("Forge workspace lookup found flag does not match its receipt")
    receipt = response.receipt
    if receipt is not None:
        expected_member = ForgeDagRunMemberIdentity(
            dag_run_id=response.dag_run_id,
            member_id=response.member_id,
        )
        observed_member = ForgeDagRunMemberIdentity(
            dag_run_id=receipt.dag_run_id,
            member_id=receipt.member_id,
        )
        _require_echo(
            expected=expected_member,
            observed=observed_member,
            identity_name="nested DAG-run workspace receipt identity",
        )
        completed = receipt.completed
        if completed is not None:
            _require_echo(
                expected=ForgeDagRunMemberModeIdentity(
                    dag_run_id=receipt.dag_run_id,
                    member_id=receipt.member_id,
                    mode=receipt.mode,
                ),
                observed=ForgeDagRunMemberModeIdentity(
                    dag_run_id=completed.dag_run_id,
                    member_id=completed.member_id,
                    mode=completed.mode,
                ),
                identity_name="completed DAG-run member identity",
            )
    result_dto = ForgeDagRunWorkspaceGetInnerDto.from_schema(response=response)
    result = result_dto.to_dict()
    return result


def parse_member_capture(
    request: ForgeDagRunMemberCaptureRequest,
    payload: JsonValue,
) -> ForgeDagRunMemberOutputResponseDict:
    """Validate Forge's member output receipt and rebuild its result DTO.

    Args:
        request: Original DAG-run member capture request for echo verification.
        payload: Decoded Forge member capture result.
    Return:
        Strict Gateway response rebuilt from the immutable result DTO.
    """
    response = ForgeDagRunMemberCaptureResult.model_validate(payload)
    _require_echo(
        expected=ForgeDagRunMemberIdentity(
            dag_run_id=request.dag_run_id,
            member_id=request.member_id,
        ),
        observed=ForgeDagRunMemberIdentity(
            dag_run_id=response.dag_run_id,
            member_id=response.member_id,
        ),
        identity_name="captured DAG-run member identity",
    )
    result_dto = ForgeDagRunMemberOutputInnerDto.from_schema(response=response)
    result = result_dto.to_dict()
    return result


def parse_converge(
    request: ForgeDagRunConvergeRequest,
    payload: JsonValue,
) -> ForgeDagRunConvergenceResponseDict:
    """Validate tagged convergence output and rebuild its immutable result DTO.

    Args:
        request: Original DAG-run convergence request for echo verification.
        payload: Decoded Forge convergence result.
    Return:
        Strict Gateway response rebuilt from the result DTO.
    """
    response = ForgeDagRunConvergeResult.model_validate(payload)
    _require_echo(
        expected=ForgeDagRunIdentity(dag_run_id=request.dag_run_id),
        observed=ForgeDagRunIdentity(dag_run_id=response.root.dag_run_id),
        identity_name="convergence DAG-run identity",
    )
    result_dto = converge_inner_dto(response=response)
    result = result_dto.to_dict()
    return result


def parse_settle(
    request: ForgeDagRunSettleRequest,
    payload: JsonValue,
) -> ForgeDagRunSettleResponseDict:
    """Normalize Forge's omitted outbox sequence and validate the result.

    Args:
        request: Original DAG-run settlement request for echo verification.
        payload: Decoded Forge settlement result.
    Return:
        Strict Gateway response rebuilt from the result DTO.
    """
    normalized_payload = normalize_omitted_wire_fields(
        payload=payload, field_names=("outbox_sequence",)
    )
    response = ForgeDagRunSettleResult.model_validate(normalized_payload)
    _require_echo(
        expected=_expected_settlement_receipt_identity(
            settlement_id=request.settlement_id,
            dag_run_id=request.dag_run_id,
            converged_commit_oid=request.converged_commit_oid,
        ),
        observed=_observed_settlement_receipt_identity(receipt=response.receipt),
        identity_name="DAG-run settlement receipt identity",
    )
    result_dto = ForgeDagRunSettleInnerDto.from_schema(response=response)
    result = result_dto.to_dict()
    return result


def parse_settlement_get(
    request: ForgeDagRunSettlementGetRequest,
    payload: JsonValue,
) -> ForgeDagRunSettlementGetResponseDict:
    """Normalize omitted settlement fields and rebuild the result DTO.

    Args:
        request: Original settlement lookup request for echo verification.
        payload: Decoded Forge settlement lookup result.
    Return:
        Strict Gateway response rebuilt from the result DTO.
    """
    normalized_payload = normalize_omitted_wire_fields(
        payload=payload, field_names=("receipt", "outbox_entry")
    )
    response = ForgeDagRunSettlementGetResult.model_validate(normalized_payload)
    _require_echo(
        expected=ForgeDagRunWorkspaceRunIdentity(
            workspace_id=request.scope.workspace_id,
            dag_run_id=request.dag_run_id,
        ),
        observed=ForgeDagRunWorkspaceRunIdentity(
            workspace_id=response.workspace_id,
            dag_run_id=response.dag_run_id,
        ),
        identity_name="settlement lookup workspace and run identity",
    )
    receipt = response.receipt
    if receipt is not None:
        _require_echo(
            expected=ForgeDagRunIdentity(dag_run_id=request.dag_run_id),
            observed=ForgeDagRunIdentity(dag_run_id=receipt.dag_run_id),
            identity_name="nested settlement receipt run identity",
        )
    outbox_entry = response.outbox_entry
    if outbox_entry is not None:
        _require_echo(
            expected=ForgeDagRunWorkspaceRunIdentity(
                workspace_id=request.scope.workspace_id,
                dag_run_id=request.dag_run_id,
            ),
            observed=ForgeDagRunWorkspaceRunIdentity(
                workspace_id=outbox_entry.workspace_id,
                dag_run_id=outbox_entry.fact.dag_run_id,
            ),
            identity_name="settlement outbox workspace and run identity",
        )
        _require_echo(
            expected=ForgeDagRunWorkspaceRunIdentity(
                workspace_id=request.scope.workspace_id,
                dag_run_id=request.dag_run_id,
            ),
            observed=ForgeDagRunWorkspaceRunIdentity(
                workspace_id=outbox_entry.fact.workspace_id,
                dag_run_id=outbox_entry.fact.dag_run_id,
            ),
            identity_name="settled effect fact workspace and run identity",
        )
        if receipt is not None and str(outbox_entry.fact.settlement_id) != receipt.settlement_id:
            raise ValueError("settlement receipt and outbox fact identities do not match")
    result_dto = ForgeDagRunSettlementGetInnerDto.from_schema(response=response)
    result = result_dto.to_dict()
    return result


def parse_purge(
    request: ForgeDagRunPurgeRequest,
    payload: JsonValue,
) -> ForgeDagRunPurgeResponseDict:
    """Validate Forge's purge result and rebuild its immutable result DTO.

    Args:
        request: Original purge request for echo verification.
        payload: Decoded Forge purge result.
    Return:
        Strict Gateway response rebuilt from the result DTO.
    """
    response = ForgeDagRunPurgeResult.model_validate(payload)
    _require_echo(
        expected=ForgeDagRunWorkspaceRunIdentity(
            workspace_id=request.scope.workspace_id,
            dag_run_id=request.dag_run_id,
        ),
        observed=ForgeDagRunWorkspaceRunIdentity(
            workspace_id=response.workspace_id,
            dag_run_id=response.dag_run_id,
        ),
        identity_name="purge workspace and run identity",
    )
    if not response.purged:
        raise ValueError("Forge purge command did not confirm the requested purge")
    result_dto = ForgeDagRunPurgeInnerDto.from_schema(response=response)
    result = result_dto.to_dict()
    return result


def _require_echo[IdentitySchema: StrictSchemaModel](
    expected: IdentitySchema,
    observed: IdentitySchema,
    identity_name: str,
) -> None:
    """Reject Source result identity fields that differ from the admitted request.

    Args:
        expected: Concrete Source identity derived from the operation request.
        observed: Same concrete identity shape decoded from the operation result.
        identity_name: Sanitized identity label for the raised parse failure.
    Return:
        None.
    """
    if expected != observed:
        raise ValueError(f"Forge {identity_name} does not match the request")


def _expected_settlement_receipt_identity(
    settlement_id: UUID,
    dag_run_id: UUID,
    converged_commit_oid: str,
) -> ForgeDagRunSettlementReceiptIdentity:
    """Build the receipt fields the Rust client requires to echo.

    Args:
        settlement_id: Caller-selected durable settlement identity.
        dag_run_id: Caller-selected DAG-run identity.
        converged_commit_oid: Exact converged commit selected by the caller.
    Return:
        Strict identity projection for Source receipt equality.
    """
    result = ForgeDagRunSettlementReceiptIdentity(
        settlement_id=str(settlement_id),
        dag_run_id=dag_run_id,
        converged_commit_oid=converged_commit_oid,
    )
    return result


def _observed_settlement_receipt_identity(
    receipt: ForgeDagRunSettlementReceiptResult,
) -> ForgeDagRunSettlementReceiptIdentity:
    """Project the echoed settlement receipt identity fields.

    Args:
        receipt: Validated Forge settlement receipt result.
    Return:
        Strict identity projection decoded from the Forge response.
    """
    result = ForgeDagRunSettlementReceiptIdentity(
        settlement_id=receipt.settlement_id,
        dag_run_id=receipt.dag_run_id,
        converged_commit_oid=receipt.converged_commit_oid,
    )
    return result
