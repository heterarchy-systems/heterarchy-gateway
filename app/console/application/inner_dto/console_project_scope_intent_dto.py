"""Internal immutable DTOs for Console project scope provisioning intents and fences."""

from dataclasses import dataclass

from app.console.application.inner_dto.types.console_wire_types import (
    ScopeProvisionIntentWireDict,
)
from app.console.schema.hub.console_project_scope_intent_schema import (
    SCOPE_INTENT_SCHEMA_VERSION,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionIntentStatusEnum,
    ScopeProvisionStageEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScopeProvisionIntentDto:
    """Immutable internal DTO for one durable scope provisioning attempt."""

    project_id: str
    attempt_id: str
    status: ScopeProvisionIntentStatusEnum
    stage: ScopeProvisionStageEnum
    host_path: str
    input_digest: str
    location_id: str | None
    location_revision: int | None
    workspace_id: str | None
    workspace_revision: int | None
    locator: str | None
    orchestration_request_id: str | None
    expected_scope_revision: int | None
    scope_revision: int | None
    generation: int | None
    delete_requested: bool
    uncertain_reason: ScopeIntentUncertainReasonEnum | None
    created_at_ms: int
    updated_at_ms: int

    def to_dict(self) -> ScopeProvisionIntentWireDict:
        """Serialize this intent DTO into its closed versioned wire dictionary.

        Args:
            None.
        Return:
            Closed ScopeProvisionIntentWireDict ready for strict schema validation.
        """
        reason = self.uncertain_reason.value if self.uncertain_reason is not None else None
        result = ScopeProvisionIntentWireDict(
            schema_version=SCOPE_INTENT_SCHEMA_VERSION,
            project_id=self.project_id,
            attempt_id=self.attempt_id,
            status=self.status.value,
            stage=self.stage.value,
            host_path=self.host_path,
            input_digest=self.input_digest,
            location_id=self.location_id,
            location_revision=self.location_revision,
            workspace_id=self.workspace_id,
            workspace_revision=self.workspace_revision,
            locator=self.locator,
            orchestration_request_id=self.orchestration_request_id,
            expected_scope_revision=self.expected_scope_revision,
            scope_revision=self.scope_revision,
            generation=self.generation,
            delete_requested=self.delete_requested,
            uncertain_reason=reason,
            created_at_ms=self.created_at_ms,
            updated_at_ms=self.updated_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ScopeFenceSnapshotDto:
    """Immutable point-in-time DB fence observation collected via column-projection queries."""

    project_id: str
    project_exists: bool
    display_name: str | None
    host_path: str | None
    tombstoned_id: str | None
    delete_requested: bool
    adopted_workspace_id: str | None
