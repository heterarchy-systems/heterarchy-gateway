"""Authoritative SQL hard-delete helpers for Console item metadata and schedule references."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_hub_orm import (
    ConsoleItemMetaORM,
    ScheduledOccurrenceORM,
)
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleItemKindEnum


async def hard_delete_console_items(
    *,
    session: AsyncSession,
    items: Sequence[tuple[str, str]],
) -> None:
    """Hard-delete matching rows from console_item_metadata (caller commits).

    Args:
        session: Open async console database session.
        items: Sequence of ``(item_kind, item_id)`` primary-key pairs to delete.
    Return:
        None.
    """
    unique_pairs = list(dict.fromkeys(items))
    if not unique_pairs:
        return
    await session.execute(
        delete(ConsoleItemMetaORM).where(
            tuple_(ConsoleItemMetaORM.item_kind, ConsoleItemMetaORM.item_id).in_(unique_pairs)
        )
    )


async def hard_delete_console_dag_run_rows(
    *,
    session: AsyncSession,
    dag_run_ids: Sequence[UUID | str],
) -> None:
    """Hard-delete console_item_metadata rows and clear ScheduledOccurrenceORM refs for DAG runs.

    Removes ``(dag, id)``, ``(dag, dag-run-{id})``, and ``(thread, exec-{id})`` metadata rows
    and clears ``scheduled_occurrences.execution_id`` references pointing to the deleted runs.

    Args:
        session: Open async console database session.
        dag_run_ids: Deleted DAG-run UUIDs or canonical UUID strings.
    Return:
        None.
    """
    run_id_strs = list(
        dict.fromkeys(str(item).strip() for item in dag_run_ids if str(item).strip())
    )
    if not run_id_strs:
        return
    meta_pairs: list[tuple[str, str]] = []
    for run_id in run_id_strs:
        meta_pairs.append((ConsoleItemKindEnum.DAG.value, run_id))
        meta_pairs.append((ConsoleItemKindEnum.DAG.value, f"dag-run-{run_id}"))
        meta_pairs.append((ConsoleItemKindEnum.THREAD.value, f"exec-{run_id}"))
    await hard_delete_console_items(session=session, items=meta_pairs)
    await session.execute(
        update(ScheduledOccurrenceORM)
        .where(ScheduledOccurrenceORM.execution_id.in_(run_id_strs))
        .values(execution_id=None)
        .execution_options(synchronize_session=False)
    )


async def hard_delete_console_discussion_rows(
    *,
    session: AsyncSession,
    session_ids: Sequence[str],
) -> None:
    """Hard-delete console_item_metadata rows and clear occurrence refs for Discussions.

    Args:
        session: Open async console database session.
        session_ids: Deleted Discussion session identifiers.
    Return:
        None.
    """
    cleaned = list(dict.fromkeys(item.strip() for item in session_ids if item.strip()))
    if not cleaned:
        return
    await hard_delete_console_items(
        session=session,
        items=[(ConsoleItemKindEnum.DISCUSSION.value, item) for item in cleaned],
    )
    await session.execute(
        update(ScheduledOccurrenceORM)
        .where(ScheduledOccurrenceORM.execution_id.in_(cleaned))
        .values(execution_id=None)
        .execution_options(synchronize_session=False)
    )
