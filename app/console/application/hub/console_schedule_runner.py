"""Lifespan-owned daemon admitting and concurrently executing durable local schedule occurrences."""

import asyncio
import logging
import time
from collections.abc import Callable
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_scheduled_run_app import admit_due_schedule_occurrences
from app.console.application.hub.schedule.console_schedule_executor import (
    reconcile_interrupted_schedule_occurrences,
    spawn_pending_schedule_occurrences,
)
from app.console.application.hub.schedule.console_schedule_reconciler_app import (
    reattach_orphaned_running_schedule_occurrences,
)
from app.console.application.hub.schedule.liveness.console_schedule_liveness_app import (
    scan_deadman_switches,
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
    """Sleep until the runner interval elapses or an explicit wake signal arrives.

    Args:
        wake_event: Event triggered by schedule mutations or finishing occurrence tasks.
        interval_seconds: Maximum polling sleep interval in seconds.
    Return:
        None.
    """
    try:
        await asyncio.wait_for(wake_event.wait(), timeout=interval_seconds)
    except TimeoutError:
        return


async def _admit_due_once(*, database: ConsoleDatabase) -> None:
    """Open and close one short DB session around a bounded due scan.

    Args:
        database: Application-scoped ConsoleDatabase owner.
    Return:
        None.
    """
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


def _prune_finished_tasks(*, in_flight: dict[str, asyncio.Task[None]]) -> None:
    """Remove completed occurrence tasks and log any unexpected unhandled exception.

    Args:
        in_flight: Mutable map of occurrence_id to tracked asyncio.Task.
    Return:
        None.
    """
    for occurrence_id, task in list(in_flight.items()):
        if not task.done():
            continue
        in_flight.pop(occurrence_id, None)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                _LOGGER.error(
                    "Background schedule occurrence task %s failed: %s",
                    occurrence_id,
                    exc,
                )


def _register_tracked_tasks(
    *,
    in_flight: dict[str, asyncio.Task[None]],
    new_tasks: dict[str, asyncio.Task[None]],
    wake_event: asyncio.Event,
) -> None:
    """Track spawned occurrence tasks and wake the runner immediately upon completion.

    Args:
        in_flight: Mutable map of active occurrence tasks.
        new_tasks: Newly spawned or re-attached occurrence tasks.
        wake_event: Runner wake event signaled when any task finishes.
    Return:
        None.
    """
    for occurrence_id, task in new_tasks.items():
        in_flight[occurrence_id] = task
        task.add_done_callback(lambda _done: wake_event.set())


async def _cancel_and_join_all_tasks(
    *,
    timer_task: asyncio.Task[None] | None,
    in_flight: dict[str, asyncio.Task[None]],
) -> None:
    """Cancel and join the timer loop and all in-flight occurrence tasks on shutdown.

    Args:
        timer_task: Optional runner polling loop task.
        in_flight: Mutable map of in-flight occurrence tasks to cancel and drain.
    Return:
        None.
    """
    if timer_task is not None:
        timer_task.cancel()
        try:
            await timer_task
        except asyncio.CancelledError:
            pass
    active_tasks = list(in_flight.values())
    in_flight.clear()
    for task in active_tasks:
        task.cancel()
    for task in active_tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            _LOGGER.warning("Suppressed error while cancelling in-flight schedule task")


async def _scan_deadman_if_due(*, database: ConsoleDatabase, last_scan_mono: float) -> float:
    """Trigger throttled dead-man switch evaluation at most once per 30 seconds.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        last_scan_mono: Monotonic timestamp of the prior dead-man scan.
    Return:
        Updated monotonic timestamp after scanning, or previous value when throttled.
    """
    now_mono = time.monotonic()
    if now_mono - last_scan_mono < 30.0:
        return last_scan_mono
    await scan_deadman_switches(database=database, now_ms=now_epoch_ms())
    return now_mono


class ConsoleScheduleRunner:
    """Own the Gateway lifespan timer that admits and concurrently executes due schedules."""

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
        self._last_deadman_scan_mono = 0.0
        self._task: asyncio.Task[None] | None = None
        self._in_flight_tasks: dict[str, asyncio.Task[None]] = {}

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
        """Cancel and join the timer loop and all in-flight tasks before database shutdown.

        Args:
            None.
        Return:
            None.
        """
        timer_task = self._task
        self._task = None
        await _cancel_and_join_all_tasks(
            timer_task=timer_task,
            in_flight=self._in_flight_tasks,
        )

    async def _run(self) -> None:
        """Poll due schedules, reconcile startup leftovers, and spawn concurrent runs.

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
        """Ensure schema, reconcile startup state once, admit due schedules, and spawn tasks.

        Args:
            None.
        Return:
            None.
        """
        await self._database.ensure_schema()
        _prune_finished_tasks(in_flight=self._in_flight_tasks)
        settings = self._runtime_settings
        timeout_floor = settings.http_timeout_seconds if settings is not None else 10.0
        if not self._reconciled:
            reattached = await reconcile_interrupted_schedule_occurrences(
                database=self._database,
                orchestration_caller_factory=self._orchestration_caller_factory,
                timeout_floor_seconds=timeout_floor,
                spawn_reattached=True,
            )
            _register_tracked_tasks(
                in_flight=self._in_flight_tasks,
                new_tasks=reattached,
                wake_event=self._wake_event,
            )
            self._reconciled = True
        else:
            orphans = await reattach_orphaned_running_schedule_occurrences(
                database=self._database,
                orchestration_caller_factory=self._orchestration_caller_factory,
                active_occurrence_ids=set(self._in_flight_tasks.keys()),
                timeout_floor_seconds=timeout_floor,
            )
            _register_tracked_tasks(
                in_flight=self._in_flight_tasks,
                new_tasks=orphans,
                wake_event=self._wake_event,
            )
        await _admit_due_once(database=self._database)
        self._last_deadman_scan_mono = await _scan_deadman_if_due(
            database=self._database,
            last_scan_mono=self._last_deadman_scan_mono,
        )
        _prune_finished_tasks(in_flight=self._in_flight_tasks)
        if settings is not None and settings.schedule_daemon_execution_enabled:
            available = int(ScheduleBudgetEnum.MAX_CONCURRENT_EXECUTIONS) - len(
                self._in_flight_tasks
            )
            spawned = await spawn_pending_schedule_occurrences(
                database=self._database,
                daemon_executor_id=self._executor_id,
                runtime_settings=settings,
                runner_calling=self._runner_calling,
                lock_registry=self._lock_registry,
                forge_caller_factory=self._forge_caller_factory,
                orchestration_caller_factory=self._orchestration_caller_factory,
                max_to_claim=available,
                active_occurrence_ids=set(self._in_flight_tasks.keys()),
            )
            _register_tracked_tasks(
                in_flight=self._in_flight_tasks,
                new_tasks=spawned,
                wake_event=self._wake_event,
            )
