"""
Motor de análise técnica e recomendação de alavancagem.

Fluxo:
  1. fetch_klines() para cada timeframe (paralelo)
  2. analyzeKlines() → indicadores + score + signal para cada TF
  3. build_recommendation() → leverage + setup de trade
  4. Retorna AnalysisResponse completo
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from app.models.schemas import (
    AnalysisResponse,
    BBData,
    ChartSeries,
    MACDData,
    Recommendation,
    TimeframeAnalysis,
    TradeSetup,
)
from app.services import binance_http as bhttp
from app.services.indicators import (
    atr_last,
    bollinger_bands,
    ema_last,
    ema_series,
    macd_full,
    rsi_last,
    rsi_series,
    score_signal,
)

logger = logging.getLogger(__name__)

# Timeframes suportados e seus pesos no score composto (TF maior = mais peso)
TIMEFRAMES = ["5m", "15m", "1h", "4h"]
TF_WEIGHTS = {"5m": 1.0, "15m": 1.5, "1h": 2.5, "4h": 3.0}

# Horizonte de tempo por TF dominante
TF_HORIZON = {
    "5m": "Scalp (5 – 30 min)",
    "15m": "Curto prazo (30 min – 2h)",
    "1h": "Swing (2h – 8h)",
    "4h": "Posição (8h – 48h)",
}


# ─── Formatação de tempo para labels de gráfico ──────────────────────────────

def _fmt_time(ts_ms: int) -> str:
    """Converte timestamp em ms para string HH:MM."""
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return dt.strftime("%H:%M")


# ─── Análise de um timeframe ─────────────────────────────────────────────────

def analyze_klines(klines: list[list], interval: str) -> TimeframeAnalysis:
    """
    Recebe klines no formato Binance e retorna análise completa com séries para gráfico.
    """
    if not klines:
        raise ValueError("klines vazio")

    closes = [float(k[4]) for k in klines]
    price = closes[-1]

    # ── Indicadores ──────────────────────────────────────────────────────────
    rsi = rsi_last(closes)
    e9 = ema_last(closes, 9)
    e21 = ema_last(closes, 21)
    e50 = ema_last(closes, 50)
    _macd = macd_full(closes)
    _bb = bollinger_bands(closes)
    _atr = atr_last(klines)
    atr_pct = (_atr / price * 100.0) if (_atr is not None and price > 0) else 0.0

    # ── Score e sinal ─────────────────────────────────────────────────────────
    score, signal = score_signal(price, rsi, e9, e21, e50, _macd, _bb)

    # ── Séries para gráficos (últimos 80 candles) ─────────────────────────────
    chart_n = min(80, len(closes))
    close_n = closes[-chart_n:]
    timestamps = [int(k[0]) for k in klines[-chart_n:]]
    labels = [_fmt_time(ts) for ts in timestamps]

    # Séries EMA alinhadas com closes_n (últimos chart_n)
    e9_full = ema_series(closes, 9)
    e21_full = ema_series(closes, 21)
    e50_full = ema_series(closes, 50)
    rsi_full = rsi_series(closes)

    # Substitui None por valor anterior (forward fill) para não quebrar gráficos.
    # Inicializa com o primeiro valor não-None da janela do gráfico para não
    # poluir RSI (0-100) com o preço do ativo nem EMA com preço atual.
    def _fill(series: list) -> list[float]:
        out: list[float] = []
        window = series[-chart_n:]
        last = next((float(v) for v in window if v is not None), 0.0)
        for v in window:
            if v is not None:
                last = float(v)
            out.append(last)
        return out

    series = ChartSeries(
        labels=labels,
        close=close_n,
        rsi=_fill(rsi_full),
        ema9=_fill(e9_full),
        ema21=_fill(e21_full),
        ema50=_fill(e50_full),
    )

    # ── Schemas de indicadores ───────────────────────────────────────────────
    macd_schema: Optional[MACDData] = None
    if _macd:
        macd_schema = MACDData(
            value=_macd["value"],
            signal=_macd["signal"],
            histogram=_macd["histogram"],
            series=_macd["series"],
        )

    bb_schema: Optional[BBData] = None
    if _bb:
        bb_schema = BBData(
            upper=_bb["upper"],
            middle=_bb["middle"],
            lower=_bb["lower"],
            width=_bb["width"],
        )

    return TimeframeAnalysis(
        interval=interval,
        price=price,
        rsi=rsi,
        ema9=e9,
        ema21=e21,
        ema50=e50,
        macd=macd_schema,
        bb=bb_schema,
        atr=_atr,
        atr_pct=round(atr_pct, 4),
        signal=signal,
        score=score,
        series=series,
    )


# ─── Recomendação de alavancagem ─────────────────────────────────────────────

def build_recommendation(
    analyses: dict[str, TimeframeAnalysis],
    price: float,
    max_lev: int = 10,
) -> Recommendation:
    """
    Constrói recomendação de alavancagem usando score ponderado por timeframe.

    Pesos: 5m=1, 15m=1.5, 1h=2.5, 4h=3 → TFs maiores têm mais influência.
    Volatilidade (ATR%) reduz alavancagem máxima considerada.
    """
    total_score = 0.0
    total_weight = 0.0
    reasons: list[str] = []
    tf_scores: dict[str, int] = {}

    for tf in TIMEFRAMES:
        a = analyses.get(tf)
        if a is None:
            continue
        w = TF_WEIGHTS[tf]
        total_score += a.score * w
        total_weight += w
        tf_scores[tf] = a.score

        # Constrói justificativas
        sig_emoji = "🟢" if a.signal == "LONG" else "🔴" if a.signal == "SHORT" else "🟡"
        ema_cross = (
            f"EMA9 {'>' if (a.ema9 or 0) > (a.ema21 or 0) else '<'} EMA21"
            if a.ema9 is not None and a.ema21 is not None
            else "EMA indisponível"
        )
        reasons.append(
            f"{sig_emoji} <strong>{tf}</strong>: {a.signal} "
            f"(score {a.score}/100) · RSI {a.rsi:.1f} · {ema_cross}"
        )

    if total_weight == 0:
        return Recommendation(
            direction="FLAT", leverage=1, confidence="BAIXA",
            composite_score=50.0, atr_pct=0.0,
            horizon="Indefinido", dominant_tf="—",
            setup=None, reasons=["⚠ Dados insuficientes para análise."],
        )

    composite = total_score / total_weight

    # ── Ajuste pela volatilidade ──────────────────────────────────────────────
    # Usamos ATR% do 1h ou 4h como referência de volatilidade
    ref = analyses.get("1h") or analyses.get("4h")
    atr_pct = ref.atr_pct if ref else 0.0

    effective_max = max_lev
    if atr_pct > 6.0:
        effective_max = min(3, max_lev)
        reasons.append(f"⚠ Volatilidade ATR% alta ({atr_pct:.2f}%) — alavancagem máxima reduzida para {effective_max}x")
    elif atr_pct > 4.0:
        effective_max = min(5, max_lev)
        reasons.append(f"⚠ Volatilidade ATR% moderada-alta ({atr_pct:.2f}%) — alavancagem limitada a {effective_max}x")
    elif atr_pct > 0:
        reasons.append(f"✓ Volatilidade ATR% aceitável ({atr_pct:.2f}%)")

    # ── Decisão de direção e leverage ────────────────────────────────────────
    direction: str
    leverage: int
    confidence: str

    if composite >= 72:
        direction, leverage = "LONG", effective_max
        confidence = "ALTA"
    elif composite >= 60:
        direction, leverage = "LONG", max(2, round(effective_max * 0.5))
        confidence = "MÉDIA"
    elif composite <= 28:
        direction, leverage = "SHORT", effective_max
        confidence = "ALTA"
    elif composite <= 40:
        direction, leverage = "SHORT", max(2, round(effective_max * 0.5))
        confidence = "MÉDIA"
    else:
        direction, leverage = "FLAT", 1
        confidence = "BAIXA"
        reasons.append("⚠ Score neutro — aguardar sinal mais claro antes de operar.")

    # ── Timeframe dominante (maior desvio do score 50) ────────────────────────
    dominant_tf = max(
        tf_scores.keys(),
        key=lambda tf: abs(tf_scores[tf] - 50),
        default="1h",
    )

    # ── Setup de trade ────────────────────────────────────────────────────────
    setup: Optional[TradeSetup] = None
    if direction != "FLAT" and price > 0 and ref is not None:
        atr = ref.atr or price * 0.02
        sl_pct = max(atr / price, 0.012)  # Mínimo 1.2% de SL

        if direction == "LONG":
            stop_loss = price * (1.0 - sl_pct)
            tp1 = price * (1.0 + sl_pct * 1.5)
            tp2 = price * (1.0 + sl_pct * 3.0)
        else:
            stop_loss = price * (1.0 + sl_pct)
            tp1 = price * (1.0 - sl_pct * 1.5)
            tp2 = price * (1.0 - sl_pct * 3.0)

        rr = round(abs(tp2 - price) / abs(price - stop_loss), 1) if price != stop_loss else 0.0
        tp1_pct = sl_pct * 1.5 * 100.0
        tp2_pct = sl_pct * 3.0 * 100.0

        setup = TradeSetup(
            entry=price,
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            sl_pct=round(sl_pct * 100.0, 3),
            tp1_pct=round(tp1_pct, 3),
            tp2_pct=round(tp2_pct, 3),
            risk_reward=f"1:{rr}",
        )

    return Recommendation(
        direction=direction,
        leverage=leverage,
        confidence=confidence,
        composite_score=round(composite, 2),
        atr_pct=round(atr_pct, 4),
        horizon=TF_HORIZON.get(dominant_tf, "Indefinido"),
        dominant_tf=dominant_tf,
        setup=setup,
        reasons=reasons,
    )


# ─── Ponto de entrada principal ──────────────────────────────────────────────

async def full_analysis(symbol: str, max_lev: int = 10) -> AnalysisResponse:
    """
    Busca klines para todos os timeframes em paralelo e retorna análise completa.
    Timeframes que falharem são ignorados (não falham toda a requisição).
    """
    symbol = symbol.upper()

    # Fetch paralelo de todos os timeframes
    tasks = {tf: bhttp.fetch_klines(symbol, tf) for tf in TIMEFRAMES}
    results = await asyncio.gather(*tasks.values(), return_exceptions=True)

    klines_by_tf: dict[str, list[list]] = {}
    for tf, result in zip(tasks.keys(), results):
        if isinstance(result, Exception):
            logger.warning("Klines %s/%s indisponível: %s", symbol, tf, result)
        else:
            klines_by_tf[tf] = result

    if not klines_by_tf:
        raise RuntimeError(f"Nenhum timeframe disponível para {symbol}")

    # Análise de cada timeframe
    analyses: dict[str, TimeframeAnalysis] = {}
    for tf, klines in klines_by_tf.items():
        try:
            analyses[tf] = analyze_klines(klines, tf)
        except Exception as exc:
            logger.error("Erro ao analisar klines %s/%s: %s", symbol, tf, exc)

    if not analyses:
        raise RuntimeError(f"Falha ao calcular indicadores para {symbol}")

    # Preço do TF de menor período disponível
    price = next(iter(analyses.values())).price

    recommendation = build_recommendation(analyses, price, max_lev)

    return AnalysisResponse(
        symbol=symbol,
        timeframes=analyses,
        recommendation=recommendation,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
