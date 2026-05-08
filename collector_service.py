"""
Mukan Collector Servisi — giriş noktası.
Ayarlardan aktif sembolleri okur, collector'ı başlatır.
"""

import asyncio
import json
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

load_dotenv("/opt/mukan/.env")

from src.data.collector import run_collector

SETTINGS_PATH = Path("/opt/mukan/data/settings.json")
LOG_PATH       = Path("/opt/mukan/logs/collector.log")

logger.add(LOG_PATH, rotation="1 day", retention="7 days", level="INFO")


def _load_symbols() -> list[str]:
    if not SETTINGS_PATH.exists():
        logger.warning("settings.json bulunamadı, varsayılan semboller kullanılıyor")
        return ["BTC/USDT", "ETH/USDT"]

    s = json.loads(SETTINGS_PATH.read_text())
    watchlist = s.get("watchlist", [])
    if not watchlist:
        return ["BTC/USDT", "ETH/USDT"]

    symbols = []
    for sym in watchlist:
        if "/" not in sym:
            sym = sym + "/USDT"
        symbols.append(sym)
    return symbols


if __name__ == "__main__":
    symbols = _load_symbols()
    logger.info(f"Takip edilecek semboller: {symbols}")
    asyncio.run(run_collector(symbols))
