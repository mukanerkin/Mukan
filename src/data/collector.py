"""
Binance WebSocket Collector
aggTrade + bookTicker stream'lerinden anlık veri toplar.

Her sembol için iki stream:
  - <symbol>@aggTrade   → large trade tespiti, CVD hesabı
  - <symbol>@bookTicker → best bid/ask → OB imbalance

Çıktı CSV'leri:
  data/collector/<symbol>/aggtrade_<date>.csv
  data/collector/<symbol>/depth_<date>.csv

Günde bir kez rotate edilir (yeni dosya açılır).
"""

import asyncio
import json
import os
import signal
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import websockets
from loguru import logger

COLLECTOR_DIR = Path(os.getenv("CSV_DIR", "/opt/mukan/data/csv")).parent / "collector"

# Büyük işlem eşiği — USDT
LARGE_TRADE_THRESHOLD = float(os.getenv("LARGE_TRADE_THRESHOLD", "50000"))

# Her N işlemde bir CVD + depth snapshot yaz
FLUSH_INTERVAL = int(os.getenv("COLLECTOR_FLUSH_INTERVAL", "100"))

_running = True


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _sym_dir(symbol: str) -> Path:
    slug = symbol.replace("/", "-").replace(":", "-")
    d = COLLECTOR_DIR / slug
    d.mkdir(parents=True, exist_ok=True)
    return d


def _append_rows(path: Path, rows: list[dict]):
    if not rows:
        return
    df = pd.DataFrame(rows)
    if path.exists():
        df.to_csv(path, mode="a", header=False, index=False)
    else:
        df.to_csv(path, index=False)


class SymbolCollector:
    """Tek bir sembolün aggTrade + bookTicker verisini toplar."""

    def __init__(self, symbol: str):
        self.symbol = symbol
        self.slug   = symbol.replace("/", "").replace(":", "").lower()

        # CVD state
        self._cvd: float = 0.0
        self._trade_buf: list[dict] = []
        self._trade_count: int = 0

        # Depth state
        self._best_bid: float = 0.0
        self._best_ask: float = 0.0
        self._bid_qty:  float = 0.0
        self._ask_qty:  float = 0.0
        self._depth_buf: list[dict] = []

    def on_agg_trade(self, msg: dict):
        price  = float(msg["p"])
        qty    = float(msg["q"])
        is_buy = not msg["m"]          # m=True → maker satış, yani taker alış=False
        notional = price * qty

        delta = notional if is_buy else -notional
        self._cvd += delta

        ts = datetime.fromtimestamp(msg["T"] / 1000, tz=timezone.utc)

        row = {
            "ts":       ts.isoformat(),
            "price":    price,
            "qty":      qty,
            "notional": round(notional, 2),
            "side":     "buy" if is_buy else "sell",
            "cvd":      round(self._cvd, 2),
            "large":    1 if notional >= LARGE_TRADE_THRESHOLD else 0,
        }
        self._trade_buf.append(row)
        self._trade_count += 1

        if self._trade_count % FLUSH_INTERVAL == 0:
            self._flush_trades()

    def on_book_ticker(self, msg: dict):
        self._best_bid = float(msg["b"])
        self._best_ask = float(msg["a"])
        self._bid_qty  = float(msg["B"])
        self._ask_qty  = float(msg["A"])

        spread    = self._best_ask - self._best_bid
        mid_price = (self._best_bid + self._best_ask) / 2
        total_qty = self._bid_qty + self._ask_qty
        imbalance = (self._bid_qty - self._ask_qty) / total_qty if total_qty > 0 else 0.0

        ts = datetime.now(timezone.utc)
        self._depth_buf.append({
            "ts":        ts.isoformat(),
            "bid":       self._best_bid,
            "ask":       self._best_ask,
            "bid_qty":   self._bid_qty,
            "ask_qty":   self._ask_qty,
            "spread":    round(spread, 8),
            "mid":       round(mid_price, 8),
            "imbalance": round(imbalance, 4),
        })

        if len(self._depth_buf) >= FLUSH_INTERVAL:
            self._flush_depth()

    def _flush_trades(self):
        if not self._trade_buf:
            return
        path = _sym_dir(self.symbol) / f"aggtrade_{_today()}.csv"
        _append_rows(path, self._trade_buf)
        self._trade_buf = []

    def _flush_depth(self):
        if not self._depth_buf:
            return
        path = _sym_dir(self.symbol) / f"depth_{_today()}.csv"
        _append_rows(path, self._depth_buf)
        self._depth_buf = []

    def flush_all(self):
        self._flush_trades()
        self._flush_depth()


async def _stream_symbol(symbol: str):
    """Tek sembol için combined stream — otomatik yeniden bağlanır."""
    slug = symbol.replace("/", "").replace(":", "").lower()
    stream = f"{slug}@aggTrade/{slug}@bookTicker"
    url    = f"wss://stream.binance.com:9443/stream?streams={stream}"

    collector = SymbolCollector(symbol)
    reconnect_delay = 2.0

    while _running:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=10) as ws:
                logger.info(f"[{symbol}] WS bağlandı")
                reconnect_delay = 2.0
                async for raw in ws:
                    if not _running:
                        break
                    msg  = json.loads(raw)
                    data = msg.get("data", msg)
                    ev   = data.get("e", "")
                    if ev == "aggTrade":
                        collector.on_agg_trade(data)
                    elif ev == "bookTicker":
                        collector.on_book_ticker(data)

        except (websockets.ConnectionClosed, OSError) as e:
            collector.flush_all()
            if not _running:
                break
            logger.warning(f"[{symbol}] WS koptu: {e} — {reconnect_delay:.0f}s sonra yeniden bağlanıyor")
            await asyncio.sleep(reconnect_delay)
            reconnect_delay = min(reconnect_delay * 2, 60)
        except Exception as e:
            collector.flush_all()
            if not _running:
                break
            logger.error(f"[{symbol}] Beklenmedik hata: {e}")
            await asyncio.sleep(reconnect_delay)
            reconnect_delay = min(reconnect_delay * 2, 60)

    collector.flush_all()
    logger.info(f"[{symbol}] stream kapatıldı")


async def run_collector(symbols: list[str]):
    """Verilen semboller için tüm stream'leri başlatır."""
    global _running
    _running = True

    # Binance combined stream max 1024 stream destekler, ama bağlantı başına
    # sembol sayısını sınırlayalım (her sembol = 2 stream)
    MAX_PER_CONN = 50  # 50 sembol × 2 stream = 100 stream/bağlantı
    chunks = [symbols[i:i+MAX_PER_CONN] for i in range(0, len(symbols), MAX_PER_CONN)]

    logger.info(f"Collector başlatılıyor: {len(symbols)} sembol, {len(chunks)} bağlantı")

    def _handle_stop():
        global _running
        logger.info("Collector durduruluyor...")
        _running = False

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _handle_stop)

    tasks = [asyncio.create_task(_stream_symbol(sym)) for sym in symbols]
    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        pass
    finally:
        for t in tasks:
            t.cancel()
        logger.info("Collector tamamen kapatıldı")
