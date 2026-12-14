"""Strict filter, request, and receipt contracts for U2 Console notification triage."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, model_validator

from app.console.schema.types.console_notification_types import (
    WireNotificationCategory,
    WireNotificationTriageAction,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationTriageActionEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_TRIAGE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("notificationIds", None),
    ("category", None),
    ("projectId", None),
)


def _validate_triage_selectors(
    *,
    notification_ids: list[str] | None,
    category: ConsoleNotificationCategoryEnum | None,
    project_id: str | None,
) -> None:
    """Require at least one valid triage scope selector and reject blank IDs.

    Args:
        notification_ids: Optional list of explicit notification IDs to triage.
        category: Optional notification category scope.
        project_id: Optional Console project/workspace scope.
    Return:
        None when selectors are valid.
    """
    if notification_ids is not None:
        if not notification_ids:
            raise ValueError("notificationIds must not be empty when provided")
        if any(not entry.strip() for entry in notification_ids):
            raise ValueError("notificationIds entries must not be blank")
    clean_project = project_id.strip() if project_id is not None else ""
    if notification_ids is None and category is None and not clean_project:
        raise ValueError("Triage requires at least one of notificationIds, category, or projectId")


class ConsoleNotificationListFilter(BaseFilter):
    """Optional GET query filter for U2 notification category, unread, archive, and project triage."""

    category: Annotated[
        ConsoleNotificationCategoryEnum | None,
        Field(description="Optional category filter (discussion, dag, schedule, system, etc.)."),
    ] = None
    unread_only: Annotated[
        bool | None,
        Field(
            alias="unreadOnly",
            description="When true, return only unread notifications.",
        ),
    ] = None
    include_archived: Annotated[
        bool | None,
        Field(
            alias="includeArchived",
            description="When true, include notifications archived during triage.",
        ),
    ] = None
    project_id: Annotated[
        str | None,
        Field(
            alias="projectId",
            description="Optional Console project or workspace ID filter.",
            max_length=128,
        ),
    ] = None


class ConsoleNotificationTriageRequest(StrictSchemaModel):
    """Strict request contract for U2 batch notification mark-read, mark-unread, and archive."""

    action: Annotated[
        WireNotificationTriageAction,
        Field(description="Batch triage action (mark_read, mark_unread, or archive)."),
    ]
    notification_ids: Annotated[
        list[str] | None,
        Field(
            alias="notificationIds",
            max_length=int(ConsoleNotificationBudgetEnum.MAX_TRIAGE_BATCH_IDS),
            description="Optional explicit notification IDs to triage (at most 100).",
        ),
    ]
    category: Annotated[
        WireNotificationCategory | None,
        Field(description="Optional category selector scoping the triage operation."),
    ]
    project_id: Annotated[
        str | None,
        Field(
            alias="projectId",
            max_length=128,
            description="Optional project/workspace selector scoping the triage operation.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for omitted optional triage selector keys.

        Args:
            value: Unvalidated triage request JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_TRIAGE_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_selectors(self) -> Self:
        """Require at least one non-empty selector to prevent unintentional global mutations.

        Args:
            None.
        Return:
            Validated ConsoleNotificationTriageRequest instance.
        """
        _validate_triage_selectors(
            notification_ids=self.notification_ids,
            category=self.category,
            project_id=self.project_id,
        )
        result = self
        return result


class ConsoleNotificationTriageResponse(StrictSchemaModel):
    """Structured receipt returned after an atomic U2 batch notification triage operation."""

    ok: Annotated[
        bool,
        Field(description="True when the batch triage operation completed cleanly."),
    ]
    action: Annotated[
        ConsoleNotificationTriageActionEnum,
        Field(description="Executed batch triage action."),
    ]
    redis_connected: Annotated[
        bool,
        Field(
            alias="redisConnected",
            description="True when Redis processed the atomic triage transaction.",
        ),
    ]
    affected_count: Annotated[
        int,
        Field(
            alias="affectedCount",
            description="Number of notifications whose read or archive state changed.",
            ge=0,
        ),
    ]
    affected_ids: Annotated[
        list[str],
        Field(
            alias="affectedIds",
            description="Ordered notification identifiers updated by this triage call.",
        ),
    ]
    unread_count: Annotated[
        int,
        Field(
            alias="unreadCount",
            description="Remaining active unread notification count after triage.",
            ge=0,
        ),
    ]
    revision: Annotated[
        int,
        Field(
            description="Durable recipient notification revision observed after triage.",
            ge=0,
        ),
    ]
