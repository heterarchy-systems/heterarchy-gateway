"""Compose the Orchestration schema-factory HTTP surface."""

from fastapi import APIRouter, Security
from fastapi.security import HTTPBearer

from app.orchestration.routers.autonomy.orchestration_autonomy_routers import (
    router as autonomy_router,
)
from app.orchestration.routers.dag_run.orchestration_dag_run_driver_routers import (
    router as dag_run_driver_router,
)
from app.orchestration.routers.dag_run.orchestration_dag_run_event_routers import (
    router as dag_run_event_router,
)
from app.orchestration.routers.dag_run.orchestration_dag_run_run_routers import (
    router as dag_run_router,
)
from app.orchestration.routers.dag_run.orchestration_dag_run_turn_routers import (
    router as dag_run_turn_router,
)
from app.orchestration.routers.forge_bridge.orchestration_forge_bridge_routers import (
    router as forge_bridge_router,
)
from app.orchestration.routers.forge_dashboard.orchestration_forge_dashboard_routers import (
    router as forge_dashboard_router,
)
from app.orchestration.routers.organization.orchestration_native_organization_routers import (
    router as native_organization_router,
)
from app.orchestration.routers.organization.orchestration_organization_collab_routers import (
    router as organization_collab_router,
)
from app.orchestration.routers.organization.orchestration_organization_governance_routers import (
    router as organization_governance_router,
)
from app.orchestration.routers.organization.orchestration_organization_mission_routers import (
    router as organization_mission_router,
)
from app.orchestration.routers.organization.orchestration_organization_orchestrator_governance_routers import (
    router as organization_orchestrator_governance_router,
)
from app.orchestration.routers.organization.orchestration_organization_routers import (
    router as organization_router,
)
from app.orchestration.routers.organization.orchestration_owner_decision_inbox_routers import (
    router as owner_decision_inbox_router,
)
from app.orchestration.routers.organization.orchestration_project_organization_routers import (
    router as project_organization_router,
)
from app.orchestration.routers.profile.orchestration_profile_routers import router as profile_router
from app.orchestration.routers.realtime.orchestration_realtime_routers import (
    router as realtime_router,
)

router = APIRouter(
    prefix="/orchestrations",
    tags=["orchestration"],
    dependencies=[Security(HTTPBearer(auto_error=False, scheme_name="OrchestrationBearer"))],
)
router.include_router(profile_router)
router.include_router(autonomy_router)
router.include_router(organization_router)
router.include_router(native_organization_router)
router.include_router(organization_collab_router)
router.include_router(project_organization_router)
router.include_router(organization_mission_router)
router.include_router(organization_governance_router)
router.include_router(organization_orchestrator_governance_router)
router.include_router(owner_decision_inbox_router)
router.include_router(dag_run_router)
router.include_router(dag_run_driver_router)
router.include_router(dag_run_turn_router)
router.include_router(dag_run_event_router)

router.include_router(forge_bridge_router)
router.include_router(forge_dashboard_router)
router.include_router(realtime_router)
