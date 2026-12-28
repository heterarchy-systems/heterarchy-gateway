"""Authoritative SQL hard-delete helpers for Console item metadata and schedule references."""

from collections.abc import Mapping, Sequence
from uuid import UUID

from sqlalchemy import String, and_, any_, cast, delete, or_, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_hub_orm import (
    ConsoleItemMetaORM,
    ScheduledOccurrenceORM,
)
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleItemKindEnum


async def hard_delete_console_items(
    *,
    session: AsyncSession,
    items: Mapping[ConsoleItemKindEnum, list[str]],
) -> None:
    """Hard-delete matching rows from console_item_metadata (caller commits).

    Args:
        session: Open async console database session.
        items: Exact item IDs grouped by their metadata kind.
    """
    if not items:
        return
    # PostgreSQL expands long lists of composite keys into a deeply nested OR expression.
    matches = [
        and_(
            ConsoleItemMetaORM.item_kind == kind.value,
            ConsoleItemMetaORM.item_id == any_(cast(ids, ARRAY(String))),
        )
        for kind, ids in items.items()
    ]
    await session.execute(delete(ConsoleItemMetaORM).where(or_(*matches)))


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
    """
    run_id_strs = list(
        dict.fromkeys(str(item).strip() for item in dag_run_ids if str(item).strip())
    )
    if not run_id_strs:
        return
    await hard_delete_console_items(
        session=session,
        items={
            ConsoleItemKindEnum.DAG: run_id_strs + [f"dag-run-{key}" for key in run_id_strs],
            ConsoleItemKindEnum.THREAD: [f"exec-{key}" for key in run_id_strs],
        },
    )
    await session.execute(
        update(ScheduledOccurrenceORM)
        .where(ScheduledOccurrenceORM.execution_id == any_(cast(run_id_strs, ARRAY(String))))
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
    """
    cleaned = list(dict.fromkeys(item.strip() for item in session_ids if item.strip()))
    if not cleaned:
        return
    await hard_delete_console_items(
        session=session,
        items={ConsoleItemKindEnum.DISCUSSION: cleaned},
    )
    await session.execute(
        update(ScheduledOccurrenceORM)
        .where(ScheduledOccurrenceORM.execution_id == any_(cast(cleaned, ARRAY(String))))
        .values(execution_id=None)
        .execution_options(synchronize_session=False)
    )
