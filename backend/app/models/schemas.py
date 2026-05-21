"""Pydantic schemas para todas as respostas da API."""
from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field


# ─── Ticker ──────────────────────────────────────────────────────────────────

class TickerResponse(BaseModel):
    symbol: str
    price: float
    change_pct: float
    high_24h: Optional[float] = None
    low_24h: Optional[float] = None
    volume: Optional[float] = None
    source: str
    timestamp: str


# ─── Indicadores ─────────────────────────────────────────────────────────────

class MACDData(BaseModel):
    value: float
    signal: float
    histogram: float
    series: dict[str, list[float]] = Field(
        description="Séries para gráfico: macd, signal, histogram (últimos 60 candles)"
    )


class BBData(BaseModel):
    upper: float
    middle: float
    lower: float
    width: float = Field(description="Largura normalizada (2*mult*std/sma)")


class ChartSeries(BaseModel):
    labels: list[str]
    close: list[float]
    rsi: list[float]
    ema9: list[float]
    ema21: list[float]
    ema50: list[float]


class TimeframeAnalysis(BaseModel):
    interval: str
    price: float
    rsi: float
    ema9: Optional[float] = None
    ema21: Optional[float] = None
    ema50: Optional[float] = None
    macd: Optional[MACDData] = None
    bb: Optional[BBData] = None
    atr: Optional[float] = None
    atr_pct: float = 0.0
    signal: str = Field(description="LONG | SHORT | NEUTRO")
    score: int = Field(ge=0, le=100)
    series: ChartSeries


# ─── Recomendação de alavancagem ─────────────────────────────────────────────

class TradeSetup(BaseModel):
    entry: float
    stop_loss: float
    tp1: float
    tp2: float
    sl_pct: float
    tp1_pct: float
    tp2_pct: float
    risk_reward: str


class Recommendation(BaseModel):
    direction: str = Field(description="LONG | SHORT | FLAT")
    leverage: int = Field(ge=1, le=25)
    confidence: str = Field(description="ALTA | MÉDIA | BAIXA")
    composite_score: float
    atr_pct: float
    horizon: str
    dominant_tf: str
    setup: Optional[TradeSetup] = None
    reasons: list[str]


# ─── Análise completa ─────────────────────────────────────────────────────────

class AnalysisResponse(BaseModel):
    symbol: str
    timeframes: dict[str, TimeframeAnalysis]
    recommendation: Recommendation
    timestamp: str


# ─── Klines raw ──────────────────────────────────────────────────────────────

class KlinesResponse(BaseModel):
    symbol: str
    interval: str
    count: int
    klines: list[list[Any]]


# ─── Health ──────────────────────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status: str
    binance_credentials: bool
    version: str = "1.0.0"
