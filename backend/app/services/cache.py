"""Cache em memória com TTL. Thread-safe para uso em asyncio."""
from __future__ import annotations

import time
from typing import Any, Optional


class TTLCache:
    """Dicionário com expiração por chave. Não usa threads — seguro em asyncio."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[Any, float]] = {}

    def get(self, key: str, ttl: float) -> Optional[Any]:
        """Retorna o valor se existir e não tiver expirado; caso contrário None."""
        entry = self._store.get(key)
        if entry is None:
            return None
        value, ts = entry
        if time.monotonic() - ts > ttl:
            del self._store[key]
            return None
        return value

    def set(self, key: str, value: Any) -> None:
        """Armazena o valor com timestamp atual."""
        self._store[key] = (value, time.monotonic())

    def delete(self, key: str) -> None:
        self._store.pop(key, None)

    def clear(self) -> None:
        self._store.clear()

    def __len__(self) -> int:
        return len(self._store)


# Instância global compartilhada entre serviços
cache = TTLCache()
