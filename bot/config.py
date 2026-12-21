from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Env(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///data/bot.db"
    nanogpt_api_key: str = ""
    llm_base_url: str = "https://nano-gpt.com/api/v1/chat/completions"
    llm_model: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    mexc_base_url: str = "https://contract.mexc.com"
    mexc_ws_url: str = "wss://contract.mexc.com/edge"
    taker_fee_pct: float = 0.02
    maker_fee_pct: float = 0.0
    slippage_pct: float = 0.02
    liq_buffer_pct: float = 0.2
    mmr_fallback: float = 0.004
    app_host: str = "127.0.0.1"
    app_port: int = 8001
    cookie_secure: bool = False


@lru_cache
def get_env() -> Env:
    return Env()
