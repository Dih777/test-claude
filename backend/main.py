"""
CycleTrader Pro — Backend

Serve como proxy da API Binance (resolve CORS), calcula indicadores técnicos
server-side e disponibiliza preço ao vivo via WebSocket.

Inicialização:
    cd backend
    cp .env.example .env     # edite suas credenciais
    pip install -r requirements.txt
    python main.py

Ou via uvicorn diretamente:
    uvicorn main:app --host 127.0.0.1 --port 8000 --reload
"""
from __future__ import annotations

import logging
import pathlib
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.routers import market, ws as ws_router
from app.services.binance_http import close_http_client
from config import settings

# ─── Logging ─────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("cycletrader")


# ─── Lifespan (startup / shutdown) ───────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("═══ CycleTrader Pro API iniciando ═══")
    if settings.has_credentials:
        logger.info("✓ Credenciais Binance carregadas.")
    else:
        logger.warning("⚠ Sem credenciais Binance — usando apenas endpoints públicos.")
    yield
    logger.info("═══ CycleTrader Pro API encerrando ═══")
    await close_http_client()


# ─── App ─────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="CycleTrader Pro API",
    description=(
        "Proxy da Binance sem CORS + análise técnica completa "
        "(RSI, EMA, MACD, Bollinger Bands, ATR) + WebSocket para preço ao vivo."
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ── CORS ─────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# ── Routers ──────────────────────────────────────────────────────────────────
app.include_router(market.router, prefix="/api")
app.include_router(ws_router.router)


# ─── Frontend estático ────────────────────────────────────────────────────────

_FRONTEND_FILE = pathlib.Path(__file__).parent.parent / "cycletrader-pro.html"


@app.get("/", include_in_schema=False)
async def serve_frontend() -> FileResponse:
    """Serve o dashboard HTML diretamente do backend."""
    if _FRONTEND_FILE.exists():
        return FileResponse(_FRONTEND_FILE, media_type="text/html")
    return JSONResponse(
        status_code=404,
        content={"detail": "Frontend não encontrado. Certifique-se que cycletrader-pro.html está na pasta raiz."},
    )


# ─── Rota raiz da API ─────────────────────────────────────────────────────────

@app.get("/api", include_in_schema=False)
async def api_root() -> dict:
    return {
        "name": "CycleTrader Pro API",
        "version": "1.0.0",
        "docs": "/docs",
        "endpoints": {
            "health": "/api/health",
            "ticker": "/api/ticker/{symbol}",
            "klines": "/api/klines/{symbol}/{interval}",
            "analysis": "/api/analysis/{symbol}",
            "websocket": "ws://localhost:{port}/ws/{symbol}",
        },
    }


# ─── Entry point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        log_level=settings.LOG_LEVEL.lower(),
        reload=False,
    )
