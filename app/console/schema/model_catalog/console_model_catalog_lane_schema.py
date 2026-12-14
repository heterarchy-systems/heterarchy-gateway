"""Strict Wave 1 task-lane routing schemas for the Console model catalog."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, model_validator

from app.console.schema.model_catalog.console_model_catalog_invariants import (
    MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS,
    LaneValidationInput,
    validate_fallback_chain_entries,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import fill_optional_wire_keys, require_non_blank_str
from app.shared.utils.model_policy import is_valid_effect_key

_LANE_OVERRIDE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("COORDINATOR", None),
    ("LEADER_CANDIDATE", None),
    ("WORKER", None),
    ("VERIFIER", None),
    ("RESEARCHER", None),
    ("REVIEWER", None),
    ("SYNTHESIZER", None),
)
_LANE_SPEC_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("roleModels", None),
    ("roleEffects", None),
    ("fallbackChain", None),
    ("minSwitchCooldownSeconds", None),
)


class TaskLaneRoleOverridesSchema(StrictSchemaModel):
    """Optional per-role model or effect overrides inside one task-lane routing spec."""

    coordinator: Annotated[
        str | None,
        Field(
            alias="COORDINATOR", min_length=1, max_length=128, description="Coordinator override."
        ),
    ]
    leader_candidate: Annotated[
        str | None,
        Field(
            alias="LEADER_CANDIDATE",
            min_length=1,
            max_length=128,
            description="Leader candidate override.",
        ),
    ]
    worker: Annotated[
        str | None,
        Field(alias="WORKER", min_length=1, max_length=128, description="Worker override."),
    ]
    verifier: Annotated[
        str | None,
        Field(alias="VERIFIER", min_length=1, max_length=128, description="Verifier override."),
    ]
    researcher: Annotated[
        str | None,
        Field(alias="RESEARCHER", min_length=1, max_length=128, description="Researcher override."),
    ]
    reviewer: Annotated[
        str | None,
        Field(alias="REVIEWER", min_length=1, max_length=128, description="Reviewer override."),
    ]
    synthesizer: Annotated[
        str | None,
        Field(
            alias="SYNTHESIZER", min_length=1, max_length=128, description="Synthesizer override."
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_roles(cls, value: JsonValue) -> JsonValue:
        """Populate omitted per-role override keys as explicit None prior to validation.

        Args:
            value: Unvalidated role-override JSON object.
        Return:
            Normalized role-override payload.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=_LANE_OVERRIDE_OPTIONAL_KEYS,
        )
        return result

    @model_validator(mode="after")
    def validate_non_blank_overrides(self) -> Self:
        """Reject whitespace-only role override strings when supplied.

        Args:
            None.
        Return:
            Validated TaskLaneRoleOverridesSchema instance.
        """
        for role_name, role_value in self.role_pairs():
            if role_value is not None:
                require_non_blank_str(value=role_value, label=f"taskLaneOverride.{role_name}")
        result = self
        return result

    def role_pairs(self) -> tuple[tuple[str, str | None], ...]:
        """Return ordered ``(SCREAMING_SNAKE_ROLE, optional_value)`` pairs.

        Args:
            None.
        Return:
            Ordered 7-role tuple of wire role keys and optional override strings.
        """
        result: tuple[tuple[str, str | None], ...] = (
            ("COORDINATOR", self.coordinator),
            ("LEADER_CANDIDATE", self.leader_candidate),
            ("WORKER", self.worker),
            ("VERIFIER", self.verifier),
            ("RESEARCHER", self.researcher),
            ("REVIEWER", self.reviewer),
            ("SYNTHESIZER", self.synthesizer),
        )
        return result


class TaskLaneRoutingSpecSchema(StrictSchemaModel):
    """Authoritative per-task-lane routing policy mirrored from Orchestration SSOT."""

    lane_id: Annotated[
        str,
        Field(alias="laneId", min_length=1, max_length=32, description="Canonical task-lane slug."),
    ]
    title: Annotated[
        str,
        Field(min_length=1, max_length=160, description="Display label for the task lane."),
    ]
    default_model_id: Annotated[
        str,
        Field(
            alias="defaultModelId",
            min_length=1,
            max_length=128,
            description="Default model ID assigned to the lane.",
        ),
    ]
    default_effect: Annotated[
        str,
        Field(
            alias="defaultEffect",
            min_length=1,
            max_length=64,
            description="Default reasoning effect slug assigned to the lane.",
        ),
    ]
    role_models: Annotated[
        TaskLaneRoleOverridesSchema | None,
        Field(alias="roleModels", description="Optional per-role model overrides for the lane."),
    ]
    role_effects: Annotated[
        TaskLaneRoleOverridesSchema | None,
        Field(alias="roleEffects", description="Optional per-role effect overrides for the lane."),
    ]
    fallback_chain: Annotated[
        list[str] | None,
        Field(
            alias="fallbackChain",
            max_length=128,
            description="Ordered failover model chain specific to the lane.",
        ),
    ]
    min_switch_cooldown_seconds: Annotated[
        int | None,
        Field(
            alias="minSwitchCooldownSeconds",
            ge=1,
            le=MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS,
            description="Optional minimum switch cooldown override in seconds.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_lane_fields(cls, value: JsonValue) -> JsonValue:
        """Populate omitted optional task-lane wire fields as explicit None.

        Args:
            value: Unvalidated task-lane routing JSON object.
        Return:
            Normalized task-lane payload.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=_LANE_SPEC_OPTIONAL_KEYS,
        )
        return result

    @model_validator(mode="after")
    def validate_lane_spec_fields(self) -> Self:
        """Validate lane identifier grammar and non-blank text/fallback fields.

        Args:
            None.
        Return:
            Validated TaskLaneRoutingSpecSchema instance.
        """
        if not is_valid_effect_key(effect=self.lane_id):
            raise ValueError(f"lanes.{self.lane_id}.laneId must match ^[a-z][a-z0-9_]{{0,31}}$")
        require_non_blank_str(value=self.title, label=f"lanes.{self.lane_id}.title")
        require_non_blank_str(
            value=self.default_model_id,
            label=f"lanes.{self.lane_id}.defaultModelId",
        )
        require_non_blank_str(
            value=self.default_effect,
            label=f"lanes.{self.lane_id}.defaultEffect",
        )
        validate_fallback_chain_entries(
            ids=self.fallback_chain,
            label=f"lanes.{self.lane_id}.fallbackChain",
        )
        result = self
        return result

    def to_validation_input(self) -> LaneValidationInput:
        """Convert this lane schema into an immutable validation DTO.

        Args:
            None.
        Return:
            Immutable LaneValidationInput snapshot for catalog cross-checks.
        """
        result = LaneValidationInput(
            lane_id=self.lane_id,
            default_model_id=self.default_model_id,
            default_effect=self.default_effect,
            role_models=self.role_models.role_pairs() if self.role_models is not None else (),
            role_effects=self.role_effects.role_pairs() if self.role_effects is not None else (),
            fallback_chain=self.fallback_chain,
        )
        return result
