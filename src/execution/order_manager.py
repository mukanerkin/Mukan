"""
Emir yönetimi — hem gerçek hem ghost (test) modları için.
Tüm emirler önce RiskManager'dan geçer, sonra buraya gelir.
"""

import os
import asyncio
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from loguru import logger

import ccxt.async_support as ccxt

from src.risk.manager import RiskManager


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderMode(str, Enum):
    LIVE = "live"
    TESTNET = "testnet"
    GHOST = "ghost"  # Emir gönderilmez, sadece simüle edilir


@dataclass
class OrderResult:
    success: bool
    symbol: str
    side: OrderSide
    price: float
    quantity: float
    order_id: str | None
    mode: OrderMode
    reason: str = ""


class OrderManager:
    def __init__(self, mode: OrderMode, risk: RiskManager):
        self.mode = mode
        self.risk = risk
        self._exchange: ccxt.binance | None = None
        self._ghost_orders: list[dict] = []

    async def connect(self):
        if self.mode == OrderMode.LIVE:
            self._exchange = ccxt.binance({
                "apiKey": os.getenv("BINANCE_API_KEY"),
                "secret": os.getenv("BINANCE_API_SECRET"),
                "options": {"defaultType": "spot"},
            })
        elif self.mode == OrderMode.TESTNET:
            self._exchange = ccxt.binance({
                "apiKey": os.getenv("BINANCE_TESTNET_API_KEY"),
                "secret": os.getenv("BINANCE_TESTNET_API_SECRET"),
                "options": {"defaultType": "spot"},
            })
            self._exchange.set_sandbox_mode(True)
        logger.info(f"OrderManager başlatıldı: {self.mode.value}")

    async def close(self):
        if self._exchange:
            await self._exchange.close()

    async def get_portfolio(self) -> dict:
        """Mevcut bakiyeyi döndürür (ghost modda simüle)."""
        if self.mode == OrderMode.GHOST:
            return {"USDT": {"free": 10000.0, "total": 10000.0}}

        balance = await self._exchange.fetch_balance()
        return {k: v for k, v in balance["total"].items() if v > 0}

    async def get_portfolio_value_usdt(self) -> float:
        """Toplam portföy değerini USDT cinsinden hesaplar."""
        if self.mode == OrderMode.GHOST:
            return 10000.0

        balance = await self._exchange.fetch_balance()
        total = balance["total"].get("USDT", 0)
        # Diğer coinleri USDT'ye çevir
        for asset, amount in balance["total"].items():
            if asset != "USDT" and amount > 0:
                try:
                    ticker = await self._exchange.fetch_ticker(f"{asset}/USDT")
                    total += amount * ticker["last"]
                except Exception:
                    pass
        return total

    async def place_buy(
        self,
        symbol: str,
        entry_price: float,
        sl_price: float,
        tp_price: float,
        confidence: float = 0.0,
    ) -> OrderResult:
        portfolio_value = await self.get_portfolio_value_usdt()
        portfolio = await self.get_portfolio()
        available_usdt = portfolio.get("USDT", {}).get("free", 0) if isinstance(
            portfolio.get("USDT"), dict
        ) else portfolio.get("USDT", 0)

        check = self.risk.check_new_trade(
            symbol, entry_price, sl_price, tp_price,
            portfolio_value, available_usdt
        )
        if not check.approved:
            logger.warning(f"Emir reddedildi [{symbol}]: {check.reason}")
            return OrderResult(False, symbol, OrderSide.BUY, entry_price, 0, None, self.mode, check.reason)

        quantity = check.adjusted_size / entry_price

        if self.mode == OrderMode.GHOST:
            order_id = f"ghost_{symbol}_{int(datetime.utcnow().timestamp())}"
            self._ghost_orders.append({
                "id": order_id, "symbol": symbol, "side": "buy",
                "price": entry_price, "quantity": quantity,
                "sl": sl_price, "tp": tp_price, "confidence": confidence,
                "time": datetime.utcnow().isoformat(),
            })
            logger.info(f"GHOST AL: {symbol} | {quantity:.6f} @ {entry_price} | TP:{tp_price} SL:{sl_price}")
        else:
            try:
                order = await self._exchange.create_order(
                    symbol, "market", "buy", quantity
                )
                order_id = order["id"]
                # TP/SL için OCO emir
                await self._place_oco(symbol, quantity, tp_price, sl_price)
                logger.info(f"AL emri gönderildi: {symbol} {quantity:.6f} @ ~{entry_price}")
            except Exception as e:
                logger.error(f"Al emri hatası [{symbol}]: {e}")
                return OrderResult(False, symbol, OrderSide.BUY, entry_price, 0, None, self.mode, str(e))

        self.risk.register_open(symbol, entry_price, quantity, sl_price, tp_price)
        return OrderResult(True, symbol, OrderSide.BUY, entry_price, quantity, order_id, self.mode)

    async def place_sell(self, symbol: str, exit_price: float) -> OrderResult:
        if self.mode == OrderMode.GHOST:
            order_id = f"ghost_sell_{symbol}_{int(datetime.utcnow().timestamp())}"
            logger.info(f"GHOST SAT: {symbol} @ {exit_price}")
        else:
            portfolio = await self.get_portfolio()
            base_asset = symbol.split("/")[0]
            quantity = portfolio.get(base_asset, {}).get("free", 0)
            if quantity <= 0:
                return OrderResult(False, symbol, OrderSide.SELL, exit_price, 0, None, self.mode, "Yetersiz bakiye")
            order = await self._exchange.create_order(symbol, "market", "sell", quantity)
            order_id = order["id"]

        portfolio_value = await self.get_portfolio_value_usdt()
        self.risk.register_close(symbol, exit_price, portfolio_value)
        return OrderResult(True, symbol, OrderSide.SELL, exit_price, 0, order_id, self.mode)

    async def _place_oco(self, symbol: str, quantity: float, tp: float, sl: float):
        """Take profit ve stop loss'u tek OCO emriyle yerleştirir."""
        try:
            await self._exchange.create_order(
                symbol, "oco", "sell", quantity,
                tp, {"stopPrice": sl, "stopLimitPrice": sl * 0.999}
            )
        except Exception as e:
            logger.warning(f"OCO emir hatası, manuel SL/TP gerekebilir: {e}")
