import asyncio
from datetime import datetime, time as dtime

from loguru import logger

from src.ai.agent import MukanAgent
from src.ai.environment import TradingEnv
from src.data.database import db
from src.data.fetcher import make_exchange, fetch_all_usdt_symbols
from src.execution.order_manager import OrderManager, OrderMode
from src.features.indicators import compute_all, normalize
from src.risk.manager import RiskManager


class LiveEngine:
    def __init__(self, notify_fn=None):
        self.notify_fn = notify_fn
        self.risk = RiskManager()
        self.order_manager = OrderManager(OrderMode.LIVE, self.risk)
        self.agent = MukanAgent()
        self.symbols: list[str] = []
        self.running = False
        self._scan_interval = 60
        self._min_confidence = 0.65

    async def start(self):
        logger.info("=== CANLI MOD BAŞLADI ===")
        self.agent.load()
        await self.order_manager.connect()

        exchange = make_exchange()
        self.symbols = await fetch_all_usdt_symbols(exchange)
        await exchange.close()
        logger.info(f"{len(self.symbols)} sembol izleniyor")

        if self.notify_fn:
            self.notify_fn(f"Mukan CANLI moda geçti. {len(self.symbols)} sembol izleniyor.")

        self.running = True
        await asyncio.gather(
            self._scan_loop(),
            self._daily_reset_loop(),
            self._portfolio_report_loop(),
        )

    async def stop(self):
        self.running = False
        await self.order_manager.close()
        logger.info("Canlı mod durduruldu")
        if self.notify_fn:
            self.notify_fn("Mukan durduruldu.")

    async def _scan_loop(self):
        while self.running:
            scan_start = datetime.utcnow()
            for symbol in self.symbols:
                if not self.running:
                    break
                try:
                    await self._process_symbol(symbol)
                except Exception as e:
                    logger.error(f"Sembol işleme hatası [{symbol}]: {e}")
            elapsed = (datetime.utcnow() - scan_start).total_seconds()
            await asyncio.sleep(max(0, self._scan_interval - elapsed))

    async def _process_symbol(self, symbol: str):
        df = db.load_candles(symbol, "1h", limit=300)
        if len(df) < 100:
            return

        df = compute_all(df)
        df = normalize(df)

        env = TradingEnv(df)
        obs = env._get_obs()
        action, confidence = self.agent.predict(obs)
        price = float(df["close"].iloc[-1])

        if action == 1 and confidence >= self._min_confidence:
            atr = float(df["atr_14"].iloc[-1]) * price
            sl = price - 2.0 * atr
            tp = price + 4.0 * atr
            result = await self.order_manager.place_buy(symbol, price, sl, tp, confidence)
            if result.success:
                msg = (
                    f"AL: {symbol}\n"
                    f"Fiyat: {price:.4f} USDT\n"
                    f"TP: {tp:.4f} | SL: {sl:.4f}\n"
                    f"Güven: {confidence:.1%}"
                )
                logger.info(msg)
                if self.notify_fn:
                    self.notify_fn(msg)

        elif action == 2 and symbol in self.risk._open_positions:
            result = await self.order_manager.place_sell(symbol, price)
            if result.success:
                msg = f"SAT: {symbol} @ {price:.4f}"
                logger.info(msg)
                if self.notify_fn:
                    self.notify_fn(msg)

    async def _daily_reset_loop(self):
        while self.running:
            now = datetime.utcnow()
            next_midnight = datetime.combine(now.date(), dtime.min).timestamp() + 86400
            await asyncio.sleep(next_midnight - now.timestamp())
            self.risk.reset_daily()
            logger.info("Günlük risk sayaçları sıfırlandı")

    async def _portfolio_report_loop(self):
        while self.running:
            await asyncio.sleep(6 * 3600)
            value = await self.order_manager.get_portfolio_value_usdt()
            status = self.risk.status
            msg = (
                f"Portföy raporu:\n"
                f"Değer: {value:.2f} USDT\n"
                f"Açık pozisyon: {status['open_positions']}\n"
                f"Günlük PnL: {status['daily_pnl']:+.2f} USDT"
            )
            logger.info(msg)
            if self.notify_fn:
                self.notify_fn(msg)
