"""Compose all Console feature routers into the formal Console module."""

from dishka.integrations.fastapi import DishkaRoute
from fastapi import APIRouter

from app.console.routers.broker.console_broker_routers import router as broker_router
from app.console.routers.chat.console_chat_routers import router as chat_router
from app.console.routers.cli.console_cli_routers import router as cli_router
from app.console.routers.dag_run.console_dag_run_routers import router as dag_run_router
from app.console.routers.discussion.console_discussion_handoff_routers import (
    router as discussion_handoff_router,
)
from app.console.routers.discussion.console_discussion_persona_routers import (
    router as discussion_persona_router,
)
from app.console.routers.discussion.console_discussion_routers import router as discussion_router
from app.console.routers.hub.console_hub_routers import router as hub_router
from app.console.routers.hub.console_item_folder_routers import router as item_folder_router
from app.console.routers.hub.console_org_control_routers import router as org_control_router
from app.console.routers.hub.console_org_preset_routers import router as org_preset_router
from app.console.routers.hub.console_team_preset_routers import router as team_preset_router
from app.console.routers.mcp_registry.console_mcp_registry_routers import (
    router as mcp_registry_router,
)
from app.console.routers.media.console_media_routers import router as media_router
from app.console.routers.memory.console_memory_routers import router as memory_router
from app.console.routers.model_catalog.console_model_catalog_routers import (
    router as model_catalog_router,
)
from app.console.routers.notifications.console_notification_routers import (
    router as notification_router,
)
from app.console.routers.oauth_mcp.console_oauth_mcp_routers import router as oauth_mcp_router
from app.console.routers.system_health.console_system_health_routers import (
    router as system_health_router,
)

router = APIRouter(tags=["console"], route_class=DishkaRoute)
router.include_router(hub_router)
router.include_router(item_folder_router)
router.include_router(org_control_router)
router.include_router(org_preset_router)
router.include_router(team_preset_router)
router.include_router(chat_router)
router.include_router(media_router)
router.include_router(model_catalog_router)
router.include_router(broker_router)
router.include_router(cli_router)
router.include_router(discussion_router)
router.include_router(discussion_persona_router)
router.include_router(discussion_handoff_router)
router.include_router(notification_router)
router.include_router(oauth_mcp_router)
router.include_router(mcp_registry_router)
router.include_router(memory_router)
router.include_router(dag_run_router)
router.include_router(system_health_router)
