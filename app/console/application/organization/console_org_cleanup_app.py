"""Best-effort Orchestration DB cleanup for unlocked DAG runs, collab rows, and discussions."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, create_async_engine

_DAG_CHILD_DELETE_STATEMENTS: tuple[str, ...] = (
    "DELETE FROM mcp_write_intents WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_run_write_fences WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_run_member_preference_overrides WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_run_escalations WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_run_runtime_policies WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_run_driver_leases WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_edge_prompt_receipts WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_convergence_rounds WHERE dag_run_id = :dag_run_id",
    "DELETE FROM dag_convergence_specs WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_criterion_observations WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_acceptance_criteria WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_events WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_excluded_models WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_execution_plans WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_members WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_organization_bindings WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_verdicts WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_verification_panel_seats WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_run_verification_panels WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_org_dag_run_staffing_members WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_org_dag_run_staffing WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_org_collab_team_runs WHERE dag_run_id = :dag_run_id",
    "DELETE FROM ops_dag_runs WHERE dag_run_id = :dag_run_id",
)

_DISCUSSION_CHILD_DELETE_STATEMENTS: tuple[str, ...] = (
    "DELETE FROM discussion_turns WHERE session_id = :session_id",
    "DELETE FROM discussion_epoch_completions WHERE session_id = :session_id",
    "DELETE FROM discussion_interventions WHERE session_id = :session_id",
    "DELETE FROM discussion_plan_history WHERE session_id = :session_id",
    "DELETE FROM discussion_step_identities WHERE session_id = :session_id",
    "DELETE FROM discussion_assistant_attempts WHERE session_id = :session_id",
    "DELETE FROM discussion_sessions WHERE session_id = :session_id",
)


def _derive_orchestration_db_url(*, session: AsyncSession) -> URL | None:
    """Derive sibling heterarchy_orchestration URL only when connected to live heterarchy_console.

    Args:
        session: Active Console database AsyncSession.
    Return:
        Sibling PostgreSQL URL for heterarchy_orchestration, or None for test/isolated schemas.
    """
    bind = session.bind
    if isinstance(bind, AsyncEngine):
        url = bind.url
    elif isinstance(bind, AsyncConnection):
        url = bind.engine.url
    else:
        return None
    if url.database != "heterarchy_console":
        return None
    if "search_path" in url.query:
        return None
    return url.set(database="heterarchy_orchestration")


async def _collect_unlocked_team_dag_run_bytes(
    *,
    conn: AsyncConnection,
    team_bytes: bytes,
    extra_dag_run_ids: tuple[UUID, ...],
) -> list[bytes]:
    """Find team-bound DAG run bytea IDs not referenced by immutable mission evidence.

    Args:
        conn: Open AsyncConnection to heterarchy_orchestration.
        team_bytes: 16-byte canonical team UUID representation.
        extra_dag_run_ids: Additional DAG-run UUIDs observed via Orchestration HTTP API.
    Return:
        List of unlocked 16-byte dag_run_id values safe to cascade-delete.
    """
    candidate_ids: set[bytes] = {item.bytes for item in extra_dag_run_ids}
    queries = (
        "SELECT dag_run_id FROM ops_dag_run_organization_bindings WHERE team_id = :team_id",
        "SELECT dag_run_id FROM ops_org_dag_run_staffing WHERE team_id = :team_id",
        "SELECT dag_run_id FROM ops_org_collab_team_runs WHERE team_id = :team_id",
    )
    for sql in queries:
        try:
            rows = (await conn.execute(text(sql), {"team_id": team_bytes})).scalars().all()
            for raw in rows:
                if isinstance(raw, (bytes, bytearray)):
                    candidate_ids.add(bytes(raw))
        except SQLAlchemyError:
            continue
    if not candidate_ids:
        return []
    locked: set[bytes] = set()
    try:
        locked_rows = (
            (
                await conn.execute(
                    text(
                        "SELECT DISTINCT dag_run_id FROM ops_org_mission_candidate_evidence "
                        "WHERE dag_run_id IS NOT NULL"
                    )
                )
            )
            .scalars()
            .all()
        )
        for raw in locked_rows:
            if isinstance(raw, (bytes, bytearray)):
                locked.add(bytes(raw))
    except SQLAlchemyError:
        pass
    return [run_bytes for run_bytes in candidate_ids if run_bytes not in locked]


async def purge_unlocked_orchestration_team_rows(
    *,
    session: AsyncSession,
    team_id: UUID,
    dag_run_ids: tuple[UUID, ...],
    discussion_session_ids: tuple[str, ...],
) -> None:
    """Best-effort delete unlocked ops_dag_runs, ops_org_collab_*, and discussion_sessions rows.

    Preserves any row locked by immutable mission evidence foreign keys via per-entity savepoints.

    Args:
        session: Open Console AsyncSession used to derive the live sibling PostgreSQL target.
        team_id: Deleted Organization Team UUID.
        dag_run_ids: Team DAG-run UUIDs observed prior to deletion.
        discussion_session_ids: Team-bound Discussion session identifiers to remove.
    Return:
        None.
    """
    orch_url = _derive_orchestration_db_url(session=session)
    if orch_url is None:
        return
    engine = create_async_engine(orch_url, pool_size=1, max_overflow=0, pool_pre_ping=True)
    team_bytes = team_id.bytes
    try:
        async with engine.begin() as conn:
            unlocked_runs = await _collect_unlocked_team_dag_run_bytes(
                conn=conn,
                team_bytes=team_bytes,
                extra_dag_run_ids=dag_run_ids,
            )
            for run_bytes in unlocked_runs:
                try:
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "DELETE FROM ops_org_collab_packets "
                                "WHERE source_dag_run_id = :dag_run_id"
                            ),
                            {"dag_run_id": run_bytes},
                        )
                        for stmt in _DAG_CHILD_DELETE_STATEMENTS:
                            await conn.execute(text(stmt), {"dag_run_id": run_bytes})
                except SQLAlchemyError:
                    continue

            try:
                async with conn.begin_nested():
                    await conn.execute(
                        text(
                            "DELETE FROM ops_org_collab_packets "
                            "WHERE from_team_id = :team_id OR to_team_id = :team_id"
                        ),
                        {"team_id": team_bytes},
                    )
                    await conn.execute(
                        text("DELETE FROM ops_org_collab_team_runs WHERE team_id = :team_id"),
                        {"team_id": team_bytes},
                    )
                    await conn.execute(
                        text(
                            "DELETE FROM ops_org_collab_delegation_receipts "
                            "WHERE collab_session_id IN ("
                            "  SELECT s.collab_session_id FROM ops_org_collab_sessions s "
                            "  WHERE NOT EXISTS ("
                            "    SELECT 1 FROM ops_org_collab_team_runs r "
                            "    WHERE r.collab_session_id = s.collab_session_id"
                            "  )"
                            ")"
                        )
                    )
                    await conn.execute(
                        text(
                            "DELETE FROM ops_org_collab_packets "
                            "WHERE collab_session_id IN ("
                            "  SELECT s.collab_session_id FROM ops_org_collab_sessions s "
                            "  WHERE NOT EXISTS ("
                            "    SELECT 1 FROM ops_org_collab_team_runs r "
                            "    WHERE r.collab_session_id = s.collab_session_id"
                            "  )"
                            ")"
                        )
                    )
                    await conn.execute(
                        text(
                            "DELETE FROM ops_org_collab_sessions s "
                            "WHERE NOT EXISTS ("
                            "  SELECT 1 FROM ops_org_collab_team_runs r "
                            "  WHERE r.collab_session_id = s.collab_session_id"
                            ")"
                        )
                    )
            except SQLAlchemyError:
                pass

            for discussion_id in discussion_session_ids:
                try:
                    async with conn.begin_nested():
                        for stmt in _DISCUSSION_CHILD_DELETE_STATEMENTS:
                            await conn.execute(text(stmt), {"session_id": discussion_id})
                except SQLAlchemyError:
                    continue
    except SQLAlchemyError, OSError:
        return
    finally:
        await engine.dispose()
