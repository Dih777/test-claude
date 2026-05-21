"""
Cliente HTTP assíncrono para a API pública da Binance.

Endpoints usados (sem autenticação):
  Spot:    https://api.binance.com/api/v3/
  Futures: https://fapi.binance.com/fapi/v1/

Recursos:
  - Seleção automática Spot/Futures com base no símbolo
  - Cache com TTL por endpoint
  - Retry com backoff exponencial (até 3 tentativas)
  - Tratamento de rate limit (HTTP 429)
  - Fallback CoinGecko para ticker quando Binance falha
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from config import settings
from app.services.cache import cache

logger = logging.getLogger(__name__)

# ─── Constantes ──────────────────────────────────────────────────────────────

SPOT_BASE = "https://api.binance.com/api/v3"
FUTURES_BASE = "https://fapi.binance.com/fapi/v1"

COINGECKO_BASE = "https://api.coingecko.com/api/v3"
COINGECKO_MAP: dict[str, str] = {
    "BTCUSDT": "bitcoin",    "BTCUSDC": "bitcoin",
    "ETHUSDT": "ethereum",   "ETHUSDC": "ethereum",
    "SOLUSDT": "solana",
    "BNBUSDT": "binancecoin",
    "XRPUSDT": "ripple",
    "DOGEUSDT": "dogecoin",
    "ADAUSDT": "cardano",
    "AVAXUSDT": "avalanche-2",
    "DOTUSDT": "polkadot",
    "LTCUSDT": "litecoin",
    "LINKUSDT": "chainlink",
    "ATOMUSDT": "cosmos",
    "MATICUSDT": "matic-network",
    "0GUSDT": "0g-protocol",
    "0GUSDC": "0g-protocol",
}

# Timeouts por tipo de operação (segundos)
TIMEOUT_TICKER = 8.0
TIMEOUT_KLINES = 12.0
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0  # segundos; dobra a cada tentativa

# ─── Helpers ─────────────────────────────────────────────────────────────────

def _is_futures(symbol: str) -> bool:
    """Pares USDT vão para Futures por padrão; USDC vão para Spot."""
    return symbol.upper().endswith("USDT")


def _base_url(symbol: str) -> str:
    return FUTURES_BASE if _is_futures(symbol) else SPOT_BASE


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _source_label(symbol: str) -> str:
    return "BINANCE FUTURES" if _is_futures(symbol) else "BINANCE SPOT"


# ─── Cliente HTTP compartilhado ───────────────────────────────────────────────

_http_client: Optional[httpx.AsyncClient] = None


async def get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(15.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            headers={"User-Agent": "CycleTraderPro/1.0"},
        )
    return _http_client


async def close_http_client() -> None:
    global _http_client
    if _http_client and not _http_client.is_closed:
        await _http_client.aclose()
        _http_client = None


# ─── Requisição com retry ─────────────────────────────────────────────────────

async def _get(url: str, params: dict | None = None, timeout: float = 10.0) -> Any:
    """
    GET com retry exponencial.
    Lança httpx.HTTPError se todas as tentativas falharem.
    """
    client = await get_http_client()
    last_exc: Exception = RuntimeError("Nenhuma tentativa realizada")

    for attempt in range(MAX_RETRIES):
        try:
            resp = await client.get(url, params=params, timeout=timeout)

            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", RETRY_BASE_DELAY * (2 ** attempt)))
                logger.warning("Rate limit (429) em %s. Aguardando %.1fs", url, retry_after)
                last_exc = RuntimeError(f"Rate limit Binance (HTTP 429) em {url}")
                await asyncio.sleep(retry_after)
                continue

            resp.raise_for_status()
            return resp.json()

        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            last_exc = exc
            delay = RETRY_BASE_DELAY * (2 ** attempt)
            logger.debug("Tentativa %d/%d falhou em %s: %s. Retry em %.1fs",
                         attempt + 1, MAX_RETRIES, url, exc, delay)
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(delay)

        except httpx.HTTPStatusError as exc:
            # Erros 4xx (exceto 429) não devem ser retentados
            raise exc

    raise last_exc


# ─── Ticker ──────────────────────────────────────────────────────────────────

async def fetch_ticker(symbol: str) -> dict:
    """
    Busca ticker 24h da Binance (Spot ou Futures).
    Usa cache com TTL configurável. Faz fallback para CoinGecko.
    """
    symbol = symbol.upper()
    cache_key = f"ticker:{symbol}"
    cached = cache.get(cache_key, settings.TICKER_CACHE_TTL)
    if cached is not None:
        return cached

    # ── 1. Tentar Binance ─────────────────────────────────────────────────────
    url = f"{_base_url(symbol)}/ticker/24hr"
    try:
        data = await _get(url, params={"symbol": symbol}, timeout=TIMEOUT_TICKER)
        price = float(data.get("lastPrice") or data.get("price") or 0)
        if price <= 0:
            raise ValueError("Preço inválido recebido da Binance")

        result = {
            "symbol": symbol,
            "price": price,
            "change_pct": float(data.get("priceChangePercent", 0)),
            "high_24h": float(data.get("highPrice", 0)) or None,
            "low_24h": float(data.get("lowPrice", 0)) or None,
            "volume": float(data.get("volume", 0)) or None,
            "source": _source_label(symbol),
            "timestamp": _now_iso(),
        }
        cache.set(cache_key, result)
        return result

    except Exception as exc:
        logger.warning("Binance ticker falhou para %s: %s. Tentando CoinGecko.", symbol, exc)

    # ── 2. Fallback CoinGecko ─────────────────────────────────────────────────
    cg_id = COINGECKO_MAP.get(symbol)
    if cg_id:
        try:
            url_cg = f"{COINGECKO_BASE}/simple/price"
            data = await _get(
                url_cg,
                params={"ids": cg_id, "vs_currencies": "usd", "include_24hr_change": "true"},
                timeout=TIMEOUT_TICKER + 3,
            )
            coin = data.get(cg_id, {})
            price = float(coin.get("usd", 0))
            if price <= 0:
                raise ValueError("Preço inválido do CoinGecko")

            result = {
                "symbol": symbol,
                "price": price,
                "change_pct": float(coin.get("usd_24h_change", 0)),
                "high_24h": None,
                "low_24h": None,
                "volume": None,
                "source": "COINGECKO",
                "timestamp": _now_iso(),
            }
            cache.set(cache_key, result)
            return result

        except Exception as exc:
            logger.error("CoinGecko fallback também falhou para %s: %s", symbol, exc)

    raise RuntimeError(f"Nenhuma fonte de dados disponível para {symbol}")


# ─── Klines ──────────────────────────────────────────────────────────────────

async def fetch_klines(symbol: str, interval: str, limit: int = 200) -> list[list]:
    """
    Busca velas OHLCV da Binance.
    Retorna lista no formato Binance: [[openTime, open, high, low, close, volume, ...], ...]
    """
    symbol = symbol.upper()
    cache_key = f"klines:{symbol}:{interval}:{limit}"
    cached = cache.get(cache_key, settings.KLINES_CACHE_TTL)
    if cached is not None:
        return cached

    url = f"{_base_url(symbol)}/klines"
    try:
        data = await _get(
            url,
            params={"symbol": symbol, "interval": interval, "limit": limit},
            timeout=TIMEOUT_KLINES,
        )

        if not isinstance(data, list) or len(data) < 10:
            raise ValueError(f"Resposta inválida de klines: {len(data) if isinstance(data, list) else type(data)}")

        cache.set(cache_key, data)
        return data

    except Exception as exc:
        logger.error("Falha ao buscar klines %s/%s: %s", symbol, interval, exc)
        raise RuntimeError(f"Klines indisponíveis para {symbol}/{interval}") from exc
