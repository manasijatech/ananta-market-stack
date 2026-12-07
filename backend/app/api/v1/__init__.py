from fastapi import APIRouter, Depends
from starlette.requests import HTTPConnection

from app.deps import verified_member_id

from app.api.v1 import (
    alert_channels,
    alert_notifications,
    alert_presets,
    alert_runtime,
    alert_templates,
    alert_universes,
    alert_workflow_chat,
    alert_workflows,
    alpha_ws,
    broker_chat,
    broker_accounts,
    broker_data_config,
    broker_ops,
    deployment,
    desktop_audio,
    desktop_releases,
    health,
    live_streams,
    llm_usage,
    market_calendar,
    meta,
    notifications,
    rbac,
    system_config,
    users,
    watchlists,
    adaptive_workspace,
)

# These endpoints are public metadata or have their own pairing/device/provider
# credential. All other v1 HTTP endpoints require a trusted member assertion.
_NON_MEMBER_ENDPOINTS = {
    health.health,
    health.health_redis,
    deployment.deployment_update_status,
    meta.get_features,
    meta.brokers_supported,
    market_calendar.market_status,
    rbac.signup_status,
    desktop_releases.available_downloads,
    desktop_releases.signed_channel,
    desktop_releases.installer,
    desktop_audio.complete_pairing,
    desktop_audio.disconnect_current,
    desktop_audio.current_pending,
    desktop_audio.current_history,
    desktop_audio.current_device_event,
    desktop_audio.get_audio,
    broker_accounts.upstox_notifier,
}


def require_api_member(connection: HTTPConnection) -> None:
    if connection.scope["type"] == "http" and connection.scope.get("endpoint") not in _NON_MEMBER_ENDPOINTS:
        verified_member_id(connection)


api_router = APIRouter(dependencies=[Depends(require_api_member)])
api_router.include_router(health.router, tags=["health"])
api_router.include_router(deployment.router, tags=["deployment"])
api_router.include_router(meta.router, tags=["meta"])
api_router.include_router(
    market_calendar.router, prefix="/market", tags=["market-calendar"]
)
api_router.include_router(users.router, prefix="/users", tags=["users"])
api_router.include_router(
    notifications.router, prefix="/notifications", tags=["notifications"]
)
api_router.include_router(
    alert_notifications.router, prefix="/alert-notifications", tags=["alert-notifications"]
)
api_router.include_router(
    alert_workflows.router, prefix="/alert-workflows", tags=["alert-workflows"]
)
api_router.include_router(
    alert_workflow_chat.router, prefix="/alert-workflow-chat", tags=["alert-workflow-chat"]
)
api_router.include_router(
    alert_templates.router, prefix="/alert-templates", tags=["alert-templates"]
)
api_router.include_router(
    alert_universes.router, prefix="/alert-universes", tags=["alert-universes"]
)
api_router.include_router(
    alert_presets.router, prefix="/alert-presets", tags=["alert-presets"]
)
api_router.include_router(
    alert_runtime.router, prefix="/alert-runtime", tags=["alert-runtime"]
)
api_router.include_router(
    alert_channels.router, prefix="/alert-channels", tags=["alert-channels"]
)
api_router.include_router(
    desktop_audio.router, prefix="/desktop-audio", tags=["desktop-audio"]
)
api_router.include_router(
    live_streams.router, prefix="/live-streams", tags=["live-streams"]
)
api_router.include_router(
    alpha_ws.router, prefix="/alpha", tags=["alpha-websocket"]
)
api_router.include_router(
    watchlists.router, prefix="/watchlists", tags=["watchlists"]
)
api_router.include_router(
    broker_accounts.router, prefix="/broker-accounts", tags=["broker-accounts"]
)
api_router.include_router(
    broker_data_config.router, prefix="/broker-data", tags=["broker-data"]
)
api_router.include_router(
    broker_chat.router, prefix="/broker-chat", tags=["broker-chat"]
)
api_router.include_router(
    adaptive_workspace.router, prefix="/adaptive-workspace", tags=["adaptive-workspace"]
)
api_router.include_router(
    system_config.router, prefix="/system-config", tags=["system-config"]
)
api_router.include_router(
    llm_usage.router, prefix="/llm-usage", tags=["llm-usage"]
)
api_router.include_router(
    broker_ops.router, prefix="/broker-accounts", tags=["broker-operations"]
)
api_router.include_router(
    rbac.router, prefix="/rbac", tags=["rbac"]
)
