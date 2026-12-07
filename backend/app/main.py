from contextlib import asynccontextmanager
import asyncio
import logging
import threading
from threading import Thread

from fastapi import FastAPI
from fastapi import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.v1 import api_router
from app.config import get_settings
from app.logging_config import configure_logging
from app.request_audit import RequestAuditMiddleware
from app.services.alert_runtime import create_alert_worker_service
from app.services.alpha_websocket import run_alpha_websocket_worker
from app.services.alert_workflow_chat.worker_service import run_alert_workflow_chat_worker
from app.services.broker_chat_worker_service import run_broker_chat_worker
from app.services.broker_sessions import maintenance_loop
from app.services.llm_telemetry import configure_llm_telemetry
from app.services.watchlist_preset_worker import run_watchlist_preset_worker
from broker.core.redis_cache import ping_redis
from db.session import engine, init_db

debug_log_path = configure_logging()
logger = logging.getLogger(__name__)
if debug_log_path:
    logger.info("Ananta Market Stack backend debug logs are being written to %s", debug_log_path)
BACKGROUND_RESTART_DELAY_SECONDS = 5.0


async def _wait_for_stop(stop_event: asyncio.Event, timeout: float) -> bool:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=timeout)
        return True
    except asyncio.TimeoutError:
        return False


class BackgroundAsyncLoopThread:
    def __init__(self, name: str, target) -> None:
        self.name = name
        self.target = target
        self.thread: Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.stop_event: asyncio.Event | None = None
        self.ready = threading.Event()

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        logger.info("%s starting", self.name)

        def runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            stop_event = asyncio.Event()
            self.loop = loop
            self.stop_event = stop_event
            self.ready.set()
            logger.info("%s started", self.name)
            try:
                while not stop_event.is_set():
                    try:
                        loop.run_until_complete(self.target(stop_event))
                        break
                    except asyncio.CancelledError:
                        if stop_event.is_set():
                            break
                        raise
                    except Exception:
                        logger.exception("%s crashed; restarting in %.1fs", self.name, BACKGROUND_RESTART_DELAY_SECONDS)
                        if stop_event.is_set():
                            break
                        if not loop.run_until_complete(_wait_for_stop(stop_event, BACKGROUND_RESTART_DELAY_SECONDS)):
                            continue
                        break
            finally:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.close()
                logger.info("%s stopped", self.name)

        self.ready.clear()
        self.thread = Thread(target=runner, name=self.name, daemon=True)
        self.thread.start()
        self.ready.wait(timeout=2)

    def stop(self, timeout: float = 5.0) -> None:
        logger.info("%s stopping", self.name)
        if self.loop and self.stop_event:
            try:
                self.loop.call_soon_threadsafe(self.stop_event.set)
            except RuntimeError:
                pass
        if self.thread:
            self.thread.join(timeout=timeout)
        self.thread = None
        self.loop = None
        self.stop_event = None


async def _log_code_sandbox_ping() -> None:
    """Ping the code runner when code mode is configured. Missing sockets stay quiet for direct mode."""
    from app.execution_planes.code_sandbox_client import sandbox_status

    reason = "socket_missing"
    ok = False
    for _ in range(20):
        ok, reason = await sandbox_status()
        if ok:
            break
        await asyncio.sleep(0.5)
    # uvicorn owns the stderr handler used for startup lines. The app logger
    # has no stream handler unless file logging is on, so this is what shows up.
    message = "code sandbox reachable (ping)" if ok else f"code sandbox not reachable (ping): {reason}"
    logger.info(message)
    logging.getLogger("uvicorn.error").info(message)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_llm_telemetry()
    # Before init_db(): Alembic's ini fileConfig disables the uvicorn handlers,
    # so a later logger.info never reaches the container log.
    if settings.chat_tool_mode in {"code_mode", "hybrid"}:
        await _log_code_sandbox_ping()
    init_db()
    maintenance_service = _start_background_service("maintenance-loop", maintenance_loop)
    alert_worker_service = None
    if settings.enable_in_process_alert_workers:
        try:
            alert_worker_service = create_alert_worker_service()
            alert_worker_service.start()
        except Exception:
            logger.exception("alert-worker-service failed to start")
            alert_worker_service = None
    alpha_ws_worker_service = None
    if settings.enable_in_process_alpha_ws_worker:
        alpha_ws_worker_service = _start_background_service("alpha-ws-worker", run_alpha_websocket_worker)
    watchlist_preset_worker_service = None
    if settings.enable_in_process_watchlist_preset_worker:
        watchlist_preset_worker_service = _start_background_service(
            "watchlist-preset-worker",
            run_watchlist_preset_worker,
        )
    broker_chat_worker_service = _start_background_service("broker-chat-worker", run_broker_chat_worker)
    alert_workflow_chat_worker_service = _start_background_service(
        "alert-workflow-chat-worker",
        run_alert_workflow_chat_worker,
    )
    yield
    if maintenance_service:
        maintenance_service.stop()
    if alert_worker_service:
        alert_worker_service.stop()
    if alpha_ws_worker_service:
        alpha_ws_worker_service.stop()
    if watchlist_preset_worker_service:
        watchlist_preset_worker_service.stop()
    if broker_chat_worker_service:
        broker_chat_worker_service.stop()
    if alert_workflow_chat_worker_service:
        alert_workflow_chat_worker_service.stop()


def _start_background_service(name: str, target) -> BackgroundAsyncLoopThread | None:
    service = BackgroundAsyncLoopThread(name, target)
    try:
        service.start()
    except Exception:
        logger.exception("%s failed to start", name)
        return None
    return service


settings = get_settings()
app = FastAPI(
    title=settings.app_name,
    description="""
# Ananta Market Stack API
Modular trading/data platform for multi-broker account management.

### Key Features:
- **Multi-Broker CRUD**: Connect and manage multiple accounts for brokers like Zerodha, Upstox, Angel, etc.
- **Unified Operations**: Execute orders, fetch portfolios, and check funds using a consistent API across all brokers.
- **Automated Sessions**: Experimental and official session refresh flows for hands-free trading.
- **Quote Cache**: Direct access to real-time quotes with optional Redis write-through.

### Documentation for Frontend Integration:
- **Member authentication**: Use the same-origin frontend API with an active session. The private API validates signed identity assertions from the frontend.
- **Broker-Specific Flows**: See individual session endpoints for authentication redirects and token exchanges.
- **Extra Payload**: Use the `extra` field in order bodies for broker-specific parameters (e.g., `instrument_token`).

Refer to `AGENTS.md` in the repository for architectural details and implementation status.
""",
    version="1.0.0",
    lifespan=lifespan,
    contact={
        "name": "Ananta Market Stack Support",
    },
)

cors_origins = [origin.strip() for origin in settings.cors_allowed_origins.split(",") if origin.strip()]
if settings.app_public_base_url and settings.app_public_base_url not in cors_origins:
    cors_origins.append(settings.app_public_base_url)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=settings.cors_allow_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Last-Event-ID"],
)

app.add_middleware(RequestAuditMiddleware)
app.include_router(api_router, prefix="/api/v1")


@app.get("/health")
def root_health() -> dict:
    import os
    return {"status": "ok", "pid": os.getpid()}


@app.get("/ready")
def readiness() -> dict:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            journal_mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar() if engine.dialect.name == "sqlite" else None
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database is unavailable: {exc}") from exc
    redis_ok, redis_error = ping_redis()
    if not redis_ok:
        raise HTTPException(status_code=503, detail=f"Redis is unavailable: {redis_error}")
    return {
        "status": "ready",
        "database": "ok",
        "sqlite_journal_mode": journal_mode,
        "redis": "ok",
    }
