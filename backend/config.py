from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )

    # Binance credentials (usadas em endpoints autenticados futuros)
    BINANCE_API_KEY: str = ""
    BINANCE_API_SECRET: str = ""

    # Servidor
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    LOG_LEVEL: str = "info"

    # CORS
    CORS_ORIGINS: list[str] = ["*"]

    # Cache TTL em segundos
    TICKER_CACHE_TTL: int = 10
    KLINES_CACHE_TTL: int = 30

    @property
    def has_credentials(self) -> bool:
        return bool(self.BINANCE_API_KEY and self.BINANCE_API_SECRET)


settings = Settings()
