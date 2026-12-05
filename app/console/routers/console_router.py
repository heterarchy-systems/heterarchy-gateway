"""Compose all Console feature routers into the formal Console module."""

from dishka.integrations.fastapi import DishkaRoute
from fastapi import APIRouter

from app.console.routers.broker.console_broker_routers import router as broker_router
from app.console.routers.chat.console_chat_routers import router as chat_router
from app.console.routers.cli.console_cli_routers import router as cli_router
from app.console.routers.discussion.console_discussion_handoff_routers import (
    router as discussion_handoff_router,
)
from app.console.routers.discussion.console_discussion_persona_routers import (
    router as discussion_persona_router,
)
from app.console.routers.discussion.console_discussion_routers import router as discussion_router
from app.console.routers.governance.console_governance_routers import router as governance_router
from app.console.routers.hub.console_hub_routers import router as hub_router
from app.console.routers.media.console_media_routers import router as media_router
from app.console.routers.model_catalog.console_model_catalog_routers import (
    router as model_catalog_router,
)
from app.console.routers.notifications.console_notification_routers import (
    router as notification_router,
)
from app.console.routers.oauth_mcp.console_oauth_mcp_routers import router as oauth_mcp_router
from app.console.routers.swarm.console_swarm_routers import router as swarm_router

router = APIRouter(tags=["console"], route_class=DishkaRoute)
router.include_router(hub_router)
router.include_router(chat_router)
router.include_router(media_router)
router.include_router(model_catalog_router)
router.include_router(broker_router)
router.include_router(cli_router)
router.include_router(discussion_router)
router.include_router(discussion_persona_router)
router.include_router(discussion_handoff_router)
router.include_router(governance_router)
router.include_router(notification_router)
router.include_router(oauth_mcp_router)
router.include_router(swarm_router)
