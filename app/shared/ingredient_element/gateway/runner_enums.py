"""Closed classification enum for heterarchy-runner cancel exchange outcomes."""

from enum import StrEnum


class RunnerCancelOutcomeEnum(StrEnum):
    """Closed classification of Runner POST /v1/runs/{run_id}/cancel results.

    ``RUN_TERMINATION_CONFIRMED`` is reserved for stronger process-reclamation proof
    (e.g. protected-run receipts) and is intentionally never emitted by this decoder.
    """

    CANCEL_SIGNAL_ACCEPTED = "cancel_signal_accepted"
    RUN_TERMINATION_CONFIRMED = "run_termination_confirmed"
    CANCEL_UNCONFIRMED = "cancel_unconfirmed"
