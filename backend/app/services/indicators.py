"""
Cálculo de indicadores técnicos em Python puro.

Todos os algoritmos usam os métodos canônicos:
- RSI: suavização de Wilder (não SMA simples)
- EMA: fator k = 2/(period+1), semente = SMA dos primeiros `period` valores
- MACD: EMA(fast) - EMA(slow), signal = EMA(MACD, signal_period)
- Bollinger Bands: variância populacional (÷ N, não ÷ N-1)
- ATR: suavização de Wilder, semente = SMA dos primeiros `period` TRs
"""
from __future__ import annotations

import math
from typing import Optional


# ─── EMA ─────────────────────────────────────────────────────────────────────

def ema_series(values: list[float], period: int) -> list[Optional[float]]:
    """
    Retorna série EMA alinhada com `values` (None onde indisponível).
    Os primeiros (period-1) índices são None; o índice (period-1) é a SMA semente.
    """
    n = len(values)
    if n < period:
        return [None] * n

    k = 2.0 / (period + 1)
    result: list[Optional[float]] = [None] * (period - 1)

    # Semente: SMA dos primeiros `period` valores
    ema = sum(values[:period]) / period
    result.append(ema)

    for i in range(period, n):
        ema = values[i] * k + ema * (1.0 - k)
        result.append(ema)

    return result


def ema_last(values: list[float], period: int) -> Optional[float]:
    """Retorna apenas o último valor EMA calculado."""
    if len(values) < period:
        return None
    series = ema_series(values, period)
    # Retorna o último valor não-None (sempre o último elemento quando len >= period)
    return series[-1]


# ─── RSI ─────────────────────────────────────────────────────────────────────

def rsi_series(closes: list[float], period: int = 14) -> list[Optional[float]]:
    """
    Retorna série RSI alinhada com `closes` usando suavização de Wilder.
    Os primeiros `period` índices são None (sem dados suficientes).
    """
    n = len(closes)
    if n < period + 1:
        return [None] * n

    result: list[Optional[float]] = [None] * period

    # Acumulação inicial (closes[0..period])
    avg_gain = avg_loss = 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        avg_gain += max(diff, 0.0)
        avg_loss += max(-diff, 0.0)
    avg_gain /= period
    avg_loss /= period

    def _rsi_val(ag: float, al: float) -> float:
        if al == 0.0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + ag / al)

    result.append(_rsi_val(avg_gain, avg_loss))

    # Suavização de Wilder para índices restantes
    for i in range(period + 1, n):
        diff = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(diff, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-diff, 0.0)) / period
        result.append(_rsi_val(avg_gain, avg_loss))

    return result


def rsi_last(closes: list[float], period: int = 14) -> float:
    """Retorna o último valor RSI. Retorna 50.0 se dados insuficientes."""
    if len(closes) < period + 1:
        return 50.0
    series = rsi_series(closes, period)
    # O último elemento sempre tem valor quando len(closes) >= period+1
    val = series[-1]
    return val if val is not None else 50.0


# ─── MACD ─────────────────────────────────────────────────────────────────────

def macd_full(
    closes: list[float],
    fast: int = 12,
    slow: int = 26,
    signal_period: int = 9,
) -> Optional[dict]:
    """
    Calcula MACD completo.

    Retorna:
        {value, signal, histogram, series: {macd, signal, histogram}}

    Alinhamento da série de gráfico:
        signal_values[j] corresponde a valid_macd[j + signal_period - 1]
        → para os últimos chart_n valores de signal, usamos valid_macd[-chart_n:]
    """
    n = len(closes)
    if n < slow + signal_period:
        return None

    ef = ema_series(closes, fast)   # primeiro (fast-1) são None
    es = ema_series(closes, slow)   # primeiro (slow-1) são None

    # Linha MACD: definida apenas onde ambas as EMAs existem (a partir de slow-1)
    macd_line: list[Optional[float]] = [
        (ef[i] - es[i]) if ef[i] is not None and es[i] is not None else None  # type: ignore[operator]
        for i in range(n)
    ]

    # Valores válidos da linha MACD para calcular a linha de sinal
    valid_macd = [v for v in macd_line if v is not None]
    if len(valid_macd) < signal_period:
        return None

    # Linha de sinal: EMA(valid_macd, signal_period)
    k = 2.0 / (signal_period + 1)
    sig_val = sum(valid_macd[:signal_period]) / signal_period
    signal_values = [sig_val]
    for v in valid_macd[signal_period:]:
        sig_val = v * k + sig_val * (1.0 - k)
        signal_values.append(sig_val)

    last_macd = valid_macd[-1]
    last_signal = signal_values[-1]
    last_hist = last_macd - last_signal

    # Série para gráfico: últimos chart_n valores (signal e macd alinhados)
    # signal_values[j] ↔ valid_macd[signal_period - 1 + j]
    # Logo: valid_macd[-chart_n:] ↔ signal_values[-chart_n:]
    chart_n = min(60, len(signal_values))
    chart_macd = valid_macd[-chart_n:]
    chart_signal = signal_values[-chart_n:]
    chart_hist = [m - s for m, s in zip(chart_macd, chart_signal)]

    return {
        "value": last_macd,
        "signal": last_signal,
        "histogram": last_hist,
        "series": {
            "macd": chart_macd,
            "signal": chart_signal,
            "histogram": chart_hist,
        },
    }


# ─── Bollinger Bands ──────────────────────────────────────────────────────────

def bollinger_bands(closes: list[float], period: int = 20, mult: float = 2.0) -> Optional[dict]:
    """
    Bandas de Bollinger usando variância populacional (÷ N).
    Retorna None se dados insuficientes.
    """
    if len(closes) < period:
        return None

    recent = closes[-period:]
    sma = sum(recent) / period
    # Variância populacional
    variance = sum((x - sma) ** 2 for x in recent) / period
    std = math.sqrt(variance)

    upper = sma + mult * std
    lower = sma - mult * std
    width = (mult * 2.0 * std) / sma if sma != 0.0 else 0.0

    return {"upper": upper, "middle": sma, "lower": lower, "width": width}


# ─── ATR ─────────────────────────────────────────────────────────────────────

def atr_last(klines: list[list], period: int = 14) -> Optional[float]:
    """
    Average True Range usando suavização de Wilder.
    `klines` no formato Binance: [openTime, open, high, low, close, ...]
    Retorna None se klines insuficientes.
    """
    n = len(klines)
    if n < period + 1:
        return None

    true_ranges: list[float] = []
    for i in range(1, n):
        high = float(klines[i][2])
        low = float(klines[i][3])
        prev_close = float(klines[i - 1][4])
        tr = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close),
        )
        true_ranges.append(tr)

    # Semente: SMA dos primeiros `period` TRs
    atr = sum(true_ranges[:period]) / period
    # Suavização de Wilder
    for tr in true_ranges[period:]:
        atr = (atr * (period - 1) + tr) / period

    return atr


# ─── Score e sinal ───────────────────────────────────────────────────────────

def score_signal(
    price: float,
    rsi: float,
    ema9: Optional[float],
    ema21: Optional[float],
    ema50: Optional[float],
    macd: Optional[dict],
    bb: Optional[dict],
) -> tuple[int, str]:
    """
    Calcula score bull/bear (0-100) e sinal (LONG/SHORT/NEUTRO).

    Pesos:
        RSI posição:          20 pts
        EMA9 vs EMA21:        20 pts
        EMA21 vs EMA50:       15 pts
        Preço vs EMA9:         8 pts
        Preço vs EMA21:        7 pts
        MACD linha vs sinal:  20 pts
        MACD histograma dir.: 10 pts
        BB posição:            5 pts
        Total máximo:        105 pts (varia conforme indicadores disponíveis)
    """
    bull = 0
    bear = 0

    # ── RSI ──────────────────────────────────────────────────────────────────
    if 50.0 < rsi < 70.0:
        bull += 20          # Impulso bullish, não sobrecomprado
    elif rsi >= 70.0:
        bear += 10          # Sobrecomprado → pressão de venda
    elif rsi <= 30.0:
        bull += 10          # Sobrevendido → potencial reversão alta
    else:                   # 30 < rsi <= 50
        bear += 20          # Impulso bearish

    # ── EMA 9/21 (cruzamento rápido) ─────────────────────────────────────────
    if ema9 is not None and ema21 is not None:
        if ema9 > ema21:
            bull += 20
        else:
            bear += 20

    # ── EMA 21/50 (tendência de médio prazo) ─────────────────────────────────
    if ema21 is not None and ema50 is not None:
        if ema21 > ema50:
            bull += 15
        else:
            bear += 15

    # ── Preço vs EMA9 ────────────────────────────────────────────────────────
    if ema9 is not None:
        if price > ema9:
            bull += 8
        else:
            bear += 8

    # ── Preço vs EMA21 ───────────────────────────────────────────────────────
    if ema21 is not None:
        if price > ema21:
            bull += 7
        else:
            bear += 7

    # ── MACD linha vs sinal ──────────────────────────────────────────────────
    if macd is not None:
        if macd["value"] > macd["signal"]:
            bull += 20
        else:
            bear += 20

        # Histograma: direção do momentum
        if macd["histogram"] > 0:
            bull += 10
        else:
            bear += 10

    # ── Bollinger Bands (posição do preço) ───────────────────────────────────
    if bb is not None:
        bb_range = bb["upper"] - bb["lower"]
        if bb_range > 1e-12:
            bb_pos = (price - bb["lower"]) / bb_range
            if bb_pos < 0.2:
                bull += 5   # Próximo da banda inferior → potencial alta
            elif bb_pos > 0.8:
                bear += 5   # Próximo da banda superior → potencial queda

    total = bull + bear
    score = round(bull / total * 100) if total > 0 else 50

    if score >= 65:
        signal = "LONG"
    elif score <= 35:
        signal = "SHORT"
    else:
        signal = "NEUTRO"

    return score, signal
