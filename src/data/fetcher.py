import asyncio
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ccxt.async_support as ccxt
import pandas as pd
from loguru import logger

TIMEFRAMES = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d", "1w"]

# Backfill ve collector için kullanılan varsayılan alt küme
TIMEFRAMES_DEFAULT = ["1m", "5m", "15m", "1h", "4h", "1d"]

TF_SECONDS = {
    "1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1_800,
    "1h": 3_600, "2h": 7_200, "4h": 14_400, "6h": 21_600,
    "12h": 43_200, "1d": 86_400, "1w": 604_800,
}

CSV_DIR = Path(os.getenv("CSV_DIR", "/opt/mukan/data/csv"))

_TF_CONCURRENCY = 4
_SYMBOL_DELAY   = 0.3


def make_exchange(testnet: bool = False) -> ccxt.binance:
    if testnet:
        ex = ccxt.binance({
            "apiKey": os.getenv("BINANCE_TESTNET_API_KEY"),
            "secret": os.getenv("BINANCE_TESTNET_API_SECRET"),
            "options": {"defaultType": "spot"},
        })
        ex.set_sandbox_mode(True)
    else:
        ex = ccxt.binance({
            "apiKey": os.getenv("BINANCE_API_KEY"),
            "secret": os.getenv("BINANCE_API_SECRET"),
            "options": {"defaultType": "spot"},
        })
    return ex


async def fetch_all_usdt_symbols(exchange: ccxt.binance) -> list[str]:
    markets = await exchange.load_markets()
    symbols = sorted(
        s for s, m in markets.items()
        if m.get("quote") == "USDT"
        and m.get("type") == "spot"
        and m.get("active", False)
    )
    logger.info(f"{len(symbols)} adet USDT spot paritesi bulundu")
    return symbols


def csv_path(symbol: str, timeframe: str) -> Path:
    slug = symbol.replace("/", "-")
    return CSV_DIR / timeframe / f"{slug}.csv"


def load_candles_csv(symbol: str, timeframe: str) -> pd.DataFrame:
    path = csv_path(symbol, timeframe)
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_csv(path, parse_dates=["open_time"])
    return df.sort_values("open_time").reset_index(drop=True)


async def _fetch_with_retry(
    exchange: ccxt.binance,
    symbol: str,
    timeframe: str,
    since_ms: int,
    limit: int = 1000,
    max_retries: int = 5,
) -> list:
    delay = 2.0
    for attempt in range(max_retries):
        try:
            return await exchange.fetch_ohlcv(symbol, timeframe, since=since_ms, limit=limit)
        except ccxt.RateLimitExceeded:
            logger.warning(f"Rate limit [{symbol} {timeframe}] — {delay:.0f}s bekleniyor")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
        except (ccxt.NetworkError, ccxt.ExchangeError) as e:
            if attempt == max_retries - 1:
                logger.error(f"Kalıcı hata [{symbol} {timeframe}]: {e}")
                raise
            logger.warning(f"Geçici hata [{symbol} {timeframe}]: {e} — {delay:.0f}s sonra tekrar")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
    return []


def _ms_to_dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).replace(tzinfo=None)


async def backfill_symbol(
    exchange: ccxt.binance,
    symbol: str,
    timeframe: str,
    days: int = None,
):
    path = csv_path(symbol, timeframe)
    path.parent.mkdir(parents=True, exist_ok=True)

    # days=None → Binance'ın o çift/TF için sunduğu en eski mumdan başla (since_ms=0)
    since_ms = 0 if days is None else int((datetime.utcnow() - timedelta(days=days)).timestamp() * 1000)
    if path.exists():
        existing = pd.read_csv(path, usecols=["open_time"], parse_dates=["open_time"])
        if not existing.empty:
            last_ts = existing["open_time"].max()
            since_ms = int(last_ts.timestamp() * 1000) + TF_SECONDS.get(timeframe, 3600) * 1000

    tf_ms   = TF_SECONDS.get(timeframe, 3_600) * 1000
    now_ms  = int(time.time() * 1000)
    rows    = []
    total   = 0

    while since_ms < now_ms:
        try:
            ohlcv = await _fetch_with_retry(exchange, symbol, timeframe, since_ms)
        except Exception:
            break

        if not ohlcv:
            break

        closed = [bar for bar in ohlcv if bar[0] + tf_ms <= now_ms]
        for bar in closed:
            rows.append({
                "open_time":  _ms_to_dt(bar[0]),
                "open":  bar[1], "high": bar[2],
                "low":   bar[3], "close": bar[4],
                "volume": bar[5],
            })

        total   += len(closed)
        since_ms = ohlcv[-1][0] + tf_ms

        # Son batch 1000'den azsa (veya hiç kapanmış bar kalmadıysa) bitir
        if len(ohlcv) < 1000:
            break

        await asyncio.sleep(0.08)

    if rows:
        new_df = pd.DataFrame(rows)
        if path.exists():
            old_df = pd.read_csv(path, parse_dates=["open_time"])
            df = pd.concat([old_df, new_df]).drop_duplicates("open_time").sort_values("open_time")
        else:
            df = new_df
        df.to_csv(path, index=False)

    logger.debug(f"{symbol} {timeframe}: {total} mum yazıldı → {path}")


async def backfill_all(symbols: list[str], timeframes: list[str] = None, days: int = None):
    timeframes = timeframes or TIMEFRAMES_DEFAULT
    exchange = make_exchange()
    try:
        for i, symbol in enumerate(symbols):
            logger.info(f"[{i+1}/{len(symbols)}] Backfill: {symbol}")
            sem = asyncio.Semaphore(_TF_CONCURRENCY)

            async def _fetch_tf(tf, _sem=sem):
                async with _sem:
                    await backfill_symbol(exchange, symbol, tf, days)

            await asyncio.gather(*[_fetch_tf(tf) for tf in timeframes])
            await asyncio.sleep(_SYMBOL_DELAY)
    finally:
        await exchange.close()
