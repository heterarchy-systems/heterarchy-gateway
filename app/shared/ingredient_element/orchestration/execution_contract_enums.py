"""Closed execution contract vocabulary shared across Gateway, Orchestration, and Console."""

from enum import StrEnum


class StaffingPolicyKindEnum(StrEnum):
    """Closed staffing policy kinds persisted for DAG runs."""

    AUTO = "AUTO"
    MANUAL = "MANUAL"
