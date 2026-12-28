"""Orchestration contract for the AI call budget of one schedule."""

from typing import Annotated

from pydantic import Field

from app.shared.base_schema import StrictSchemaModel


class ScheduleCallBudgetResponse(StrictSchemaModel):
    """Orchestration's answer whether a schedule may start more AI calls."""

    calls_used: Annotated[
        int,
        Field(alias="callsUsed", ge=0, description="Recent AI calls Orchestration counted."),
    ]
    call_limit: Annotated[
        int,
        Field(alias="callLimit", ge=0, description="Limit Orchestration applies to one schedule."),
    ]
    allowed: Annotated[bool, Field(description="Whether the schedule may start another tick.")]
