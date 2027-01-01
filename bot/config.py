from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Env(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = ""  # wajib MySQL, lihat require_mysql
    # tiga ini hanya dibaca sekali, untuk membuat koneksi LLM pertama (bot/llm_connections.py init_from_env)
    nanogpt_api_key: str = ""
    llm_base_url: str = "https://nano-gpt.com/api/v1/chat/completions"
    llm_model: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    mexc_base_url: str = "https://contract.mexc.com"
    mexc_ws_url: str = "wss://contract.mexc.com/edge"
    binance_base_url: str = "https://data-api.binance.vision"  # delta untuk AI Perencana
    taker_fee_pct: float = 0.02
    maker_fee_pct: float = 0.0
    slippage_pct: float = 0.02
    liq_buffer_pct: float = 0.2
    mmr_fallback: float = 0.004
    app_host: str = "127.0.0.1"
    app_port: int = 8001
    cookie_secure: bool = True  # False hanya di lokal: lewat HTTP cookie Secure tidak dikirim browser


def require_mysql(url: str) -> str:
    """Database bot selalu MySQL. (Replay dan tes membuat SQLite sementaranya sendiri.)"""
    if not url.startswith("mysql"):
        raise SystemExit("DATABASE_URL di .env harus MySQL: mysql+pymysql://user:password@host:3306/btc_ai_bot")
    return url


@lru_cache
def get_env() -> Env:
    return Env()
