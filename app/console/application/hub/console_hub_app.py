"""Console hub ORM persistence and orchestration for Skill Packages and Item Metadata."""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_broker_app import load_broker_settings
from app.console.application.governance.console_governance_app import load_governance
from app.console.application.hub.console_schedule_app import (
    ConsoleScheduleApplication,
    create_schedule_entry,
    delete_schedule_entry,
    load_console_item_metadata,
    load_schedules,
    read_schedule_items,
    run_schedule_now_entry,
    toggle_schedule_entry,
    upsert_console_item_metadata,
    upsert_item_metadata_checked,
)
from app.console.application.inner_dto.console_chat_dto import ConsoleLiveStatus
from app.console.database.console_hub_orm import SkillPackageORM
from app.console.exceptions.console_exceptions import console_bad_request_error
from app.console.schema.hub.console_hub_schema import (
    ConsoleItemMetaListResponse,
    SkillPackageItem,
    SkillPackagesResponse,
    UpsertConsoleItemMetaRequest,
    UpsertSkillPackageRequest,
)
from app.console.utils.skill_scan_utils import (
    antigravity_skills_roots,
    codex_skills_root,
    read_antigravity_skills,
    read_codex_skills,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.shared.ingredient_element.gateway.console_governance_enums import (
    ElectionStateEnum,
    ProposalStateEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import BrokerTopologyModeEnum

__all__ = [
    "ConsoleHubApplication",
    "ConsoleScheduleApplication",
    "build_console_live_status",
    "build_skill_packages_response",
    "create_schedule_entry",
    "delete_schedule_entry",
    "delete_skill_package_and_list",
    "delete_skill_package_db",
    "list_skill_packages_response",
    "load_console_item_metadata",
    "load_schedules",
    "load_skill_packages",
    "read_schedule_items",
    "read_skill_package_items",
    "run_schedule_now_entry",
    "toggle_schedule_entry",
    "upsert_console_item_metadata",
    "upsert_item_metadata_checked",
    "upsert_skill_package_db",
    "upsert_skill_package_from_request",
]


async def load_skill_packages(*, session: AsyncSession) -> list[SkillPackageItem]:
    """Load persisted Skill Packages ordered by updated_at_ms DESC.

    Args:
        session: Open async console database session.
    Return:
        List of SkillPackageItem entries.
    """
    stmt = select(SkillPackageORM).order_by(
        SkillPackageORM.updated_at_ms.desc(),
        SkillPackageORM.package_id.asc(),
    )
    rows = await session.scalars(stmt)
    result = [
        SkillPackageItem(
            package_id=row.package_id,
            display_name=row.display_name,
            description=row.description,
            skill_ids=list(row.skill_ids),
            updated_at_ms=row.updated_at_ms,
        )
        for row in rows
    ]
    return result


async def upsert_skill_package_db(
    *,
    session: AsyncSession,
    item: SkillPackageItem,
) -> list[SkillPackageItem]:
    """Insert or update a SkillPackageORM row and return the refreshed list.

    Args:
        session: Open async console database session.
        item: Validated SkillPackageItem to persist.
    Return:
        Updated list of SkillPackageItem objects.
    """
    existing = await session.get(SkillPackageORM, item.package_id)
    if existing is None:
        session.add(
            SkillPackageORM(
                package_id=item.package_id,
                display_name=item.display_name,
                description=item.description,
                skill_ids=list(item.skill_ids),
                updated_at_ms=item.updated_at_ms,
            )
        )
    else:
        existing.display_name = item.display_name
        existing.description = item.description
        existing.skill_ids = list(item.skill_ids)
        existing.updated_at_ms = item.updated_at_ms
    await session.commit()
    result = await load_skill_packages(session=session)
    return result


async def delete_skill_package_db(
    *,
    session: AsyncSession,
    package_id: str,
) -> list[SkillPackageItem]:
    """Delete a Skill Package by ID and return remaining packages.

    Args:
        session: Open async console database session.
        package_id: Package identifier to delete.
    Return:
        Remaining list of SkillPackageItem objects.
    """
    cleaned = package_id.strip().lstrip("$")
    existing = await session.get(SkillPackageORM, cleaned)
    if existing is not None:
        await session.delete(existing)
        await session.commit()
    result = await load_skill_packages(session=session)
    return result


def build_skill_packages_response(
    *,
    packages: list[SkillPackageItem],
    storage_target: str,
) -> SkillPackagesResponse:
    """Build SkillPackagesResponse with PostgreSQL display target and Codex/AGY skill inventories.

    Args:
        packages: Current list of persisted SkillPackageItem entries.
        storage_target: Redacted database URL string for diagnostics.
    Return:
        Populated SkillPackagesResponse.
    """
    agy_roots_str = " · ".join(str(p) for p in antigravity_skills_roots())
    result = SkillPackagesResponse(
        packages=packages,
        storage_db_path=storage_target,
        codex_skills_path=str(codex_skills_root()),
        antigravity_skills_path=agy_roots_str,
        codex_skills=read_codex_skills(),
        antigravity_skills=read_antigravity_skills(),
    )
    return result


async def list_skill_packages_response(
    *,
    session: AsyncSession,
    storage_target: str,
) -> SkillPackagesResponse:
    """Load Skill Packages from PostgreSQL and merge local filesystem skill inventories.

    Args:
        session: Open async console database session.
        storage_target: Redacted database URL string for diagnostics.
    Return:
        SkillPackagesResponse.
    """
    packages = await load_skill_packages(session=session)
    result = await asyncio.to_thread(
        build_skill_packages_response,
        packages=packages,
        storage_target=storage_target,
    )
    return result


async def upsert_skill_package_from_request(
    *,
    session: AsyncSession,
    payload: UpsertSkillPackageRequest,
    storage_target: str,
) -> SkillPackagesResponse:
    """Validate package_id slug, persist the skill package, and return full inventory.

    Args:
        session: Open async console database session.
        payload: Skill package creation or update request.
        storage_target: Redacted database URL string for diagnostics.
    Return:
        Updated SkillPackagesResponse.
    Raises:
        HTTPException: Normalized package_id is empty.
    """
    cleaned_id = payload.package_id.strip().lstrip("$").lstrip("/").replace(" ", "_").lower()
    if not cleaned_id:
        raise console_bad_request_error(message="package_id must not be empty")
    existing = await load_skill_packages(session=session)
    updated_at_ms = next_monotonic_epoch_ms(
        base_ms=now_epoch_ms(),
        existing_timestamps=[pkg.updated_at_ms for pkg in existing if pkg.package_id != cleaned_id],
    )
    new_item = SkillPackageItem(
        package_id=cleaned_id,
        display_name=payload.display_name.strip(),
        description=payload.description.strip(),
        skill_ids=[s.strip() for s in payload.skill_ids if s.strip()],
        updated_at_ms=updated_at_ms,
    )
    updated = await upsert_skill_package_db(session=session, item=new_item)
    result = await asyncio.to_thread(
        build_skill_packages_response,
        packages=updated,
        storage_target=storage_target,
    )
    return result


async def delete_skill_package_and_list(
    *,
    session: AsyncSession,
    package_id: str,
    storage_target: str,
) -> SkillPackagesResponse:
    """Delete a skill package by ID and return the refreshed response.

    Args:
        session: Open async console database session.
        package_id: Target skill package identifier.
        storage_target: Redacted database URL string for diagnostics.
    Return:
        Updated SkillPackagesResponse.
    """
    updated = await delete_skill_package_db(session=session, package_id=package_id)
    result = await asyncio.to_thread(
        build_skill_packages_response,
        packages=updated,
        storage_target=storage_target,
    )
    return result


async def read_skill_package_items(*, session: AsyncSession) -> list[SkillPackageItem]:
    """Public reader of persisted Skill Packages.

    Args:
        session: Open async console database session.
    Return:
        SkillPackageItem list.
    """
    result = await load_skill_packages(session=session)
    return result


async def build_console_live_status(
    *,
    session: AsyncSession,
    workspace_id: str,
) -> ConsoleLiveStatus:
    """Collect live Heterarchy counts from PostgreSQL for chat replies and MCP tools.

    Args:
        session: Open async console database session.
        workspace_id: Workspace whose governance state is summarized.
    Return:
        ConsoleLiveStatus snapshot.
    """
    governance = await load_governance(session=session, workspace_id=workspace_id)
    schedules = await load_schedules(session=session)
    broker = await load_broker_settings(session=session)
    packages = await load_skill_packages(session=session)
    broker_address = (
        ", ".join(node.broker_address for node in broker.cluster_nodes)
        if broker.mode == BrokerTopologyModeEnum.CLUSTER.value
        else broker.broker_address
    )
    result = ConsoleLiveStatus(
        teams_count=len(governance.teams),
        leader_names=tuple(
            f"{team.name}: {team.leader_agent_name}"
            for team in governance.teams
            if team.leader_agent_name
        ),
        open_elections_count=sum(
            1 for e in governance.elections if e.state == ElectionStateEnum.OPEN.value
        ),
        open_proposals_count=sum(
            1 for p in governance.proposals if p.state == ProposalStateEnum.OPEN.value
        ),
        schedules_count=len(schedules),
        enabled_schedules_count=sum(1 for item in schedules if item.enabled),
        skill_package_ids=tuple(pkg.package_id for pkg in packages),
        broker_mode=broker.mode,
        broker_address=broker_address,
    )
    return result


class ConsoleHubApplication:
    """Coordinate Skill Package persistence and Console item metadata operations."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the request-scoped database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

    async def list_skill_packages(self, *, storage_target: str) -> SkillPackagesResponse:
        """Load Skill Packages from PostgreSQL and merge local filesystem skill inventories.

        Args:
            storage_target: Redacted database URL string for diagnostics.
        Return:
            SkillPackagesResponse.
        """
        result = await list_skill_packages_response(
            session=self._session,
            storage_target=storage_target,
        )
        return result

    async def upsert_skill_package(
        self,
        *,
        payload: UpsertSkillPackageRequest,
        storage_target: str,
    ) -> SkillPackagesResponse:
        """Validate package_id slug, persist the skill package, and return full inventory.

        Args:
            payload: Validated skill package creation or update request.
            storage_target: Redacted database URL string for diagnostics.
        Return:
            Updated SkillPackagesResponse.
        """
        result = await upsert_skill_package_from_request(
            session=self._session,
            payload=payload,
            storage_target=storage_target,
        )
        return result

    async def delete_skill_package(
        self,
        *,
        package_id: str,
        storage_target: str,
    ) -> SkillPackagesResponse:
        """Delete a skill package by identifier and return the refreshed inventory.

        Args:
            package_id: Target skill package identifier.
            storage_target: Redacted database URL string for diagnostics.
        Return:
            Updated SkillPackagesResponse.
        """
        result = await delete_skill_package_and_list(
            session=self._session,
            package_id=package_id,
            storage_target=storage_target,
        )
        return result

    async def list_item_metadata(self) -> ConsoleItemMetaListResponse:
        """Read all persisted item rename, favorite, and deletion records.

        Args:
            None.
        Return:
            ConsoleItemMetaListResponse.
        """
        items = await load_console_item_metadata(session=self._session)
        result = ConsoleItemMetaListResponse(items=items)
        return result

    async def upsert_item_metadata(
        self,
        *,
        payload: UpsertConsoleItemMetaRequest,
    ) -> ConsoleItemMetaListResponse:
        """Validate item_kind, persist metadata, and return the refreshed list.

        Args:
            payload: Validated item metadata upsert request.
        Return:
            ConsoleItemMetaListResponse.
        """
        result = await upsert_item_metadata_checked(session=self._session, payload=payload)
        return result
