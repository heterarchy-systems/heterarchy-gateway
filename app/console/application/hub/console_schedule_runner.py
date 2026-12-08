"""Lifespan-owned daemon admitting and executing durable local schedule occurrences."""

import asyncio
import logging
from collections.abc import Callable
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_scheduled_run_app import admit_due_schedule_occurrences
from app.console.application.hub.schedule.console_schedule_executor import (
    drain_pending_schedule_occurrences,
    reconcile_interrupted_schedule_occurrences,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleBudgetEnum
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings

_LOGGER = logging.getLogger(__name__)


async def _wait_for_next_tick(*, wake_event: asyncio.Event, interval_seconds: float) -> None:
    """Sleep until the runner interval elapses or an explicit wake signal arrives."""
    try:
        await asyncio.wait_for(wake_event.wait(), timeout=interval_seconds)
    except TimeoutError:
        return


async def _admit_due_once(*, database: ConsoleDatabase) -> None:
    """Open and close one short DB session around a bounded due scan."""
    session = database.create_session()
    try:
        admitted = await admit_due_schedule_occurrences(
            session=session,
            now_ms=now_epoch_ms(),
            limit=int(ScheduleBudgetEnum.DUE_SCHEDULE_LIMIT),
        )
        if admitted:
            _LOGGER.info("Admitted %s due local schedule occurrence(s)", admitted)
    except asyncio.CancelledError:
        raise
    except SQLAlchemyError, ValueError, RuntimeError, OSError:
        await session.rollback()
        _LOGGER.exception("Schedule timer could not admit due occurrences")
    finally:
        await session.close()


class ConsoleScheduleRunner:
    """Own the Gateway lifespan timer that admits and executes due local schedules."""

    def __init__(
        self,
        *,
        database: ConsoleDatabase,
        runtime_settings: GatewayRuntimeSettings | None = None,
        runner_calling: RunnerCalling | None = None,
        lock_registry: KeyedProjectLockRegistry | None = None,
        forge_caller_factory: Callable[[], ForgeCalling] | None = None,
        orchestration_caller_factory: Callable[[], OrchestrationCalling] | None = None,
    ) -> None:
        """Bind application persistence and backend execution callers.

        Args:
            database: Application-scoped owner for short schedule transactions.
            runtime_settings: Optional runtime policy enabling daemon execution.
            runner_calling: Optional pooled heterarchy-runner caller for Chat schedules.
            lock_registry: Optional canonical lock registry for write-enabled DAG runs.
            forge_caller_factory: Optional factory producing local-auth Forge callers.
            orchestration_caller_factory: Optional factory producing local-auth Orchestration callers.
        Return:
            None.
        """
        self._database = database
        self._runtime_settings = runtime_settings
        self._runner_calling = runner_calling
        self._lock_registry = lock_registry
        self._forge_caller_factory = forge_caller_factory
        self._orchestration_caller_factory = orchestration_caller_factory
        self._executor_id = uuid4()
        self._wake_event = asyncio.Event()
        self._reconciled = False
        self._task: asyncio.Task[None] | None = None

    def wake(self) -> None:
        """Trigger an immediate due-admission and pending-execution scan.

        Args:
            None.
        Return:
            None.
        """
        self._wake_event.set()

    def start(self) -> None:
        """Start one application-owned timer task.

        Args:
            None.
        Return:
            None.
        """
        if self._task is not None:
            raise RuntimeError("Console schedule runner was already started")
        self._task = asyncio.create_task(self._run(), name="console-schedule-runner")

    async def aclose(self) -> None:
        """Cancel and join the owned timer task before database shutdown.

        Args:
            None.
        Return:
            None.
        """
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _run(self) -> None:
        """Poll due schedules, reconcile startup leftovers, and execute pending runs.

        Args:
            None.
        Return:
            None after the owned task is cancelled.
        """
        interval_seconds = int(ScheduleBudgetEnum.RUNNER_INTERVAL_MS) / 1000
        while True:
            self._wake_event.clear()
            try:
                await self._run_tick()
            except asyncio.CancelledError:
                raise
            except SQLAlchemyError, ValueError, RuntimeError, OSError:
                _LOGGER.exception("Schedule runner tick encountered a recoverable error")
            await _wait_for_next_tick(
                wake_event=self._wake_event,
                interval_seconds=interval_seconds,
            )

    async def _run_tick(self) -> None:
        """Ensure schema, reconcile startup state once, admit due schedules, and execute pending.

        Args:
            None.
        Return:
            None.
        """
        await self._database.ensure_schema()
        if not self._reconciled:
            await reconcile_interrupted_schedule_occurrences(
                database=self._database,
                orchestration_caller_factory=self._orchestration_caller_factory,
            )
            self._reconciled = True
        await _admit_due_once(database=self._database)
        settings = self._runtime_settings
        if settings is not None and settings.schedule_daemon_execution_enabled:
            await drain_pending_schedule_occurrences(
                database=self._database,
                daemon_executor_id=self._executor_id,
                runtime_settings=settings,
                runner_calling=self._runner_calling,
                lock_registry=self._lock_registry,
                forge_caller_factory=self._forge_caller_factory,
                orchestration_caller_factory=self._orchestration_caller_factory,
            )
