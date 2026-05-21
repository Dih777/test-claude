"""
Rotas REST do mercado.

GET /api/ticker/{symbol}          → Ticker 24h (preço, variação, volume)
GET /api/klines/{symbol}/{interval}  → Velas OHLCV raw da Binance
GET /api/analysis/{symbol}         → Análise técnica completa (todos os TFs)
GET /api/health                    → Status do sistema
"""
from __future__ import annotations

import logging
import re

from fastapi import APIRouter, HTTPException, Query

from app.models.schemas import AnalysisResponse, HealthResponse, KlinesResponse, TickerResponse
from app.services import binance_http as bhttp
from app.services.analysis import full_analysis
from config import settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["market"])

# Regex de validação de símbolo (ex: BTCUSDT, 0GUSDC)
_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}$")

# Intervals suportados
_VALID_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w"}


def _validate_symbol(symbol: str) -> str:
    s = symbol.upper().strip()
    if not _SYMBOL_RE.match(s):
        raise HTTPException(400, detail=f"Símbolo inválido: '{symbol}'. Use apenas letras e números (ex: BTCUSDT).")
    return s


def _validate_interval(interval: str) -> str:
    if interval not in _VALID_INTERVALS:
        raise HTTPException(400, detail=f"Interval inválido: '{interval}'. Use: {sorted(_VALID_INTERVALS)}")
    return interval


# ─── Health ──────────────────────────────────────────────────────────────────

@router.get("/health", response_model=HealthResponse, summary="Status do sistema")
async def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        binance_credentials=settings.has_credentials,
    )


# ─── Ticker ──────────────────────────────────────────────────────────────────

@router.get(
    "/ticker/{symbol}",
    response_model=TickerResponse,
    summary="Ticker 24h",
    description="Retorna preço atual e variação 24h. Cache de 10s por padrão.",
)
async def get_ticker(symbol: str) -> TickerResponse:
    sym = _validate_symbol(symbol)
    try:
        data = await bhttp.fetch_ticker(sym)
        return TickerResponse(**data)
    except RuntimeError as exc:
        logger.error("Ticker %s: %s", sym, exc)
        raise HTTPException(503, detail=str(exc))
    except Exception as exc:
        logger.exception("Erro inesperado em ticker %s", sym)
        raise HTTPException(500, detail="Erro interno ao buscar ticker.")


# ─── Klines ──────────────────────────────────────────────────────────────────

@router.get(
    "/klines/{symbol}/{interval}",
    response_model=KlinesResponse,
    summary="Velas OHLCV",
    description="Retorna velas no formato Binance. Cache de 30s por padrão.",
)
async def get_klines(
    symbol: str,
    interval: str,
    limit: int = Query(default=200, ge=10, le=1000),
) -> KlinesResponse:
    sym = _validate_symbol(symbol)
    ivl = _validate_interval(interval)
    try:
        klines = await bhttp.fetch_klines(sym, ivl, limit)
        return KlinesResponse(symbol=sym, interval=ivl, count=len(klines), klines=klines)
    except RuntimeError as exc:
        logger.error("Klines %s/%s: %s", sym, ivl, exc)
        raise HTTPException(503, detail=str(exc))
    except Exception as exc:
        logger.exception("Erro inesperado em klines %s/%s", sym, ivl)
        raise HTTPException(500, detail="Erro interno ao buscar klines.")


# ─── Análise completa ─────────────────────────────────────────────────────────

@router.get(
    "/analysis/{symbol}",
    response_model=AnalysisResponse,
    summary="Análise técnica completa",
    description=(
        "Calcula RSI, EMA(9/21/50), MACD, Bollinger Bands e ATR para "
        "os timeframes 5m, 15m, 1h e 4h. Inclui recomendação de alavancagem."
    ),
)
async def get_analysis(
    symbol: str,
    max_lev: int = Query(default=10, ge=1, le=25, description="Alavancagem máxima considerada"),
) -> AnalysisResponse:
    sym = _validate_symbol(symbol)
    try:
        return await full_analysis(sym, max_lev)
    except RuntimeError as exc:
        logger.error("Análise %s: %s", sym, exc)
        raise HTTPException(503, detail=str(exc))
    except Exception as exc:
        logger.exception("Erro inesperado na análise de %s", sym)
        raise HTTPException(500, detail="Erro interno ao calcular análise.")
