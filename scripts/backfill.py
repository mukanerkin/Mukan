"""
Tüm USDT spot sembollerinin OHLCV verisini CSV olarak çeker.
Kullanım: python scripts/backfill.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
load_dotenv("/opt/mukan/.env")

from src.data.fetcher import backfill_all, fetch_all_usdt_symbols, make_exchange


async def main():
    exchange = make_exchange()
    symbols  = await fetch_all_usdt_symbols(exchange)
    await exchange.close()
    print(f"{len(symbols)} sembol bulundu, backfill başlıyor...")
    await backfill_all(symbols, days=1825)
    print("BACKFILL TAMAMLANDI")


asyncio.run(main())
