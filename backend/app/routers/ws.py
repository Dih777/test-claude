"""
WebSocket endpoint para preço ao vivo.

Fluxo:
  1. Browser conecta em ws://localhost:8000/ws/{symbol}
  2. Backend conecta no stream Binance para esse símbolo (se ainda não estiver)
  3. Cada tick do Binance é enviado para todos os browsers inscritos
  4. Quando último browser desconecta, a tarefa Binance encerra

O pool de conexões Binance é global e reutiliza streams já abertos.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone

import websockets
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)
router = APIRouter(tags=["websocket"])

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}$")

# ─── Gerenciador de clientes browser ────────────────────────────────────────

class ClientManager:
    """Mantém conexões WebSocket dos browsers agrupadas por símbolo."""

    def __init__(self) -> None:
        self._clients: dict[str, set[WebSocket]] = {}

    async def connect(self, ws: WebSocket, symbol: str) -> None:
        await ws.accept()
        self._clients.setdefault(symbol, set()).add(ws)
        logger.info("WS cliente conectado: %s (total: %d)", symbol, self.count(symbol))

    def disconnect(self, ws: WebSocket, symbol: str) -> None:
        if symbol in self._clients:
            self._clients[symbol].discard(ws)
        logger.info("WS cliente desconectado: %s (restantes: %d)", symbol, self.count(symbol))

    async def broadcast(self, symbol: str, data: dict) -> None:
        """Envia mensagem para todos os clientes do símbolo. Remove conexões mortas."""
        clients = list(self._clients.get(symbol, set()))
        if not clients:
            return
        message = json.dumps(data)
        dead: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients[symbol].discard(ws)

    def count(self, symbol: str) -> int:
        return len(self._clients.get(symbol, set()))


# ─── Pool de streams Binance ─────────────────────────────────────────────────

class BinanceStreamPool:
    """
    Gerencia conexões WebSocket ao Binance por símbolo.
    Cada símbolo tem no máximo uma task rodando.
    """

    def __init__(self, manager: ClientManager) -> None:
        self._manager = manager
        self._tasks: dict[str, asyncio.Task] = {}

    def ensure_stream(self, symbol: str) -> None:
        """Garante que o stream para o símbolo está rodando."""
        if symbol not in self._tasks or self._tasks[symbol].done():
            self._tasks[symbol] = asyncio.create_task(
                self._listen(symbol),
                name=f"binance-ws-{symbol}",
            )
            logger.info("Stream Binance iniciado: %s", symbol)

    def cancel_stream(self, symbol: str) -> None:
        """Cancela o stream se existir."""
        task = self._tasks.pop(symbol, None)
        if task and not task.done():
            task.cancel()
            logger.info("Stream Binance cancelado: %s", symbol)

    @staticmethod
    def _ws_url(symbol: str) -> str:
        is_futures = symbol.upper().endswith("USDT")
        base = "wss://fstream.binance.com/ws" if is_futures else "wss://stream.binance.com:9443/ws"
        # miniTicker: e=24hrMiniTicker, c=closePrice, o=open, h=high, l=low, v=volume
        return f"{base}/{symbol.lower()}@miniTicker"

    async def _listen(self, symbol: str) -> None:
        """
        Loop de escuta com reconexão exponencial.
        Para automaticamente quando não há clientes.
        """
        url = self._ws_url(symbol)
        backoff = 1.0
        max_backoff = 60.0

        while True:
            # Encerra se não há clientes para esse símbolo
            if self._manager.count(symbol) == 0:
                logger.info("Sem clientes para %s — stream encerrado.", symbol)
                self._tasks.pop(symbol, None)
                return

            try:
                logger.debug("Conectando ao stream Binance: %s", url)
                async with websockets.connect(
                    url,
                    ping_interval=20,
                    ping_timeout=30,
                    close_timeout=5,
                ) as ws:
                    backoff = 1.0  # Reset após conexão bem-sucedida
                    async for raw in ws:
                        if self._manager.count(symbol) == 0:
                            logger.info("Sem clientes para %s — encerrando stream.", symbol)
                            return

                        try:
                            data = json.loads(raw)
                            processed = _process_miniticker(data, symbol)
                            if processed:
                                await self._manager.broadcast(symbol, processed)
                        except (json.JSONDecodeError, KeyError) as exc:
                            logger.debug("Mensagem inválida do stream %s: %s", symbol, exc)

            except asyncio.CancelledError:
                logger.info("Stream %s cancelado.", symbol)
                return

            except Exception as exc:
                logger.warning(
                    "Stream %s desconectado: %s. Reconectando em %.0fs.",
                    symbol, exc, backoff,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, max_backoff)


def _process_miniticker(data: dict, symbol: str) -> dict | None:
    """Converte mensagem miniTicker do Binance para formato do frontend."""
    event = data.get("e")
    if event not in ("24hrMiniTicker", "miniTicker"):
        return None

    try:
        close = float(data["c"])
        open_ = float(data["o"])
        change_pct = ((close - open_) / open_ * 100.0) if open_ != 0 else 0.0

        return {
            "type": "ticker",
            "symbol": symbol,
            "price": close,
            "change_pct": round(change_pct, 3),
            "high": float(data["h"]),
            "low": float(data["l"]),
            "volume": float(data["v"]),
            "source": "BINANCE LIVE",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    except (KeyError, ValueError, ZeroDivisionError) as exc:
        logger.debug("Erro ao processar miniTicker: %s", exc)
        return None


# ─── Instâncias globais ───────────────────────────────────────────────────────

client_manager = ClientManager()
stream_pool = BinanceStreamPool(client_manager)


# ─── Endpoint WebSocket ──────────────────────────────────────────────────────

@router.websocket("/ws/{symbol}")
async def websocket_endpoint(ws: WebSocket, symbol: str) -> None:
    """
    Endpoint WebSocket para receber ticks de preço ao vivo.

    Mensagem enviada ao cliente (JSON):
        {
          "type": "ticker",
          "symbol": "BTCUSDT",
          "price": 47500.12,
          "change_pct": 2.45,
          "high": 48000.0,
          "low": 46500.0,
          "volume": 15234.56,
          "source": "BINANCE LIVE",
          "timestamp": "2024-01-15T10:30:00+00:00"
        }
    """
    sym = symbol.upper().strip()

    if not _SYMBOL_RE.match(sym):
        await ws.close(code=1008, reason=f"Símbolo inválido: {symbol}")
        return

    await client_manager.connect(ws, sym)
    stream_pool.ensure_stream(sym)

    try:
        # Mantém a conexão aberta aguardando mensagens do cliente (ou desconexão)
        while True:
            try:
                # Aguarda mensagem do cliente com timeout para detectar conexões mortas
                await asyncio.wait_for(ws.receive_text(), timeout=30.0)
            except asyncio.TimeoutError:
                # Envia ping para manter a conexão viva
                try:
                    await ws.send_text(json.dumps({"type": "ping"}))
                except Exception:
                    break
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("WS %s encerrado com erro: %s", sym, exc)
    finally:
        client_manager.disconnect(ws, sym)
        # Cancela o stream Binance se não houver mais clientes
        if client_manager.count(sym) == 0:
            stream_pool.cancel_stream(sym)
