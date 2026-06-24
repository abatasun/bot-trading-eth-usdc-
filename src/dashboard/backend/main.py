"""Trading Dashboard — FastAPI backend entry point."""

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from src.dashboard.backend.config import AppConfig
from src.dashboard.backend.routers.alerts import router as alerts_router
from src.dashboard.backend.routers.bots import router as bots_router
from src.dashboard.backend.routers.candles import router as candles_router
from src.dashboard.backend.routers.health import router as health_router
from src.dashboard.backend.routers.pnl import router as pnl_router
from src.dashboard.backend.routers.signals import router as signals_router
from src.dashboard.backend.routers.trades import router as trades_router
from src.dashboard.backend.services.bot_manager import BotManager
from src.dashboard.backend.services.price_service import get_price_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def create_app(config: AppConfig | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    if config is None:
        config = AppConfig()

    # --- Services (created before app so lifespan can reference them) ---
    price_service = get_price_service()
    bot_manager = BotManager()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """Manage startup and shutdown of background services."""
        logger.info("Starting background services...")
        await price_service.start()
        await bot_manager.start()
        logger.info("All background services started.")
        yield
        logger.info("Stopping background services...")
        await price_service.stop()
        await bot_manager.stop()
        logger.info("All background services stopped.")

    app = FastAPI(
        title="Trading Dashboard API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    # Store services on app.state for access from routers/tests
    app.state.price_service = price_service
    app.state.bot_manager = bot_manager

    # CORS middleware with configurable origin
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[config.dashboard_cors_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    # --- REST Routers ---
    app.include_router(health_router)
    app.include_router(candles_router)
    app.include_router(bots_router)
    app.include_router(trades_router)
    app.include_router(alerts_router)
    app.include_router(signals_router)
    app.include_router(pnl_router)

    # --- WebSocket Endpoints ---
    @app.websocket("/ws/price")
    async def ws_price(ws: WebSocket) -> None:
        """WebSocket endpoint for real-time price streaming.

        Delegates to PriceService for subscription management.
        """
        await ws.accept()
        await price_service.subscribe(ws)
        try:
            while True:
                # Keep connection alive — wait for client messages (ping/pong/close)
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            await price_service.unsubscribe(ws)

    @app.websocket("/ws/bots")
    async def ws_bots(ws: WebSocket) -> None:
        """WebSocket endpoint for bot status updates.

        Delegates entirely to BotManager.subscribe_status which handles
        accept, initial send, and receive loop.
        """
        await bot_manager.subscribe_status(ws)

    return app


app = create_app()


if __name__ == "__main__":
    # Validation happens inside AppConfig.__init__ via the field_validator.
    # If port is invalid, sys.exit(1) is called before reaching uvicorn.run.
    config = AppConfig()
    logger.info(
        "Starting Trading Dashboard on port %d (CORS origin: %s)",
        config.dashboard_port,
        config.dashboard_cors_origin,
    )
    uvicorn.run(
        "src.dashboard.backend.main:app",
        host="127.0.0.1",
        port=config.dashboard_port,
        reload=False,
    )
