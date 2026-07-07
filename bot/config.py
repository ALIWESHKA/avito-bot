import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _int_env(key: str, default: str = "0") -> int:
    try:
        return int(os.getenv(key, default))
    except (ValueError, TypeError):
        return 0


@dataclass
class Config:
    BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")
    ADMIN_ID: int = field(default_factory=lambda: _int_env("ADMIN_ID"))
    PROXY_URL: str = os.getenv("PROXY_URL", "")


config = Config()
