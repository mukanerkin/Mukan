import asyncio
from datetime import datetime

from loguru import logger

from src.ai.agent import MukanAgent
from src.ai.environment import TradingEnv
from src.data.database import db
from src.execution.order_manager import OrderManager, OrderMode
from src.features.indicators import compute_all, normalize
from src.risk.manager import RiskManager


async def run_backtest(symbol: str = "BTC/USDT", timeframe: str = "1h") -> dict:
    logger.info(f"=== BACKTEST: {symbol} {timeframe} ===")

    df = db.load_candles(symbol, timeframe)
    if df.empty:
        raise RuntimeError(f"Backtest için veri yok: {symbol} {timeframe}")

    df = compute_all(df)
    df = normalize(df)

    agent = MukanAgent()
    agent.load()

    env = TradingEnv(df, initial_balance=10_000)
    obs, _ = env.reset()
    done = False
    while not done:
        action, confidence = agent.predict(obs)
        obs, reward, terminated, truncated, info = env.step(action)
        done = terminated or truncated

    metrics = env.get_metrics()
    final_value = info["portfolio_value"]
    total_return = (final_value - 10_000) / 10_000 * 100

    logger.info(f"Backtest tamamlandı:")
    logger.info(f"  10,000 → {final_value:.2f} USDT | Getiri: %{total_return:.2f}")
    logger.info(f"  İşlem: {metrics['n_trades']} | Kazanma: %{metrics.get('win_rate', 0)*100:.1f}")
    logger.info(f"  Kâr faktörü: {metrics.get('profit_factor', 0):.2f}")

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "initial": 10_000,
        "final": final_value,
        "return_pct": total_return,
        **metrics,
    }


async def run_ghost_trading(symbols: list[str], duration_hours: int = 24, notify_fn=None):
    logger.info(f"=== GHOST TRADING: {len(symbols)} sembol, {duration_hours} saat ===")

    risk = RiskManager()
    order_manager = OrderManager(OrderMode.GHOST, risk)
    agent = MukanAgent()
    agent.load()

    end_ts = datetime.utcnow().timestamp() + (duration_hours * 3600)
    iteration = 0

    while datetime.utcnow().timestamp() < end_ts:
        iteration += 1
        for symbol in symbols:
            try:
                df = db.load_candles(symbol, "1h", limit=200)
                if len(df) < 100:
                    continue
                df = compute_all(df)
                df = normalize(df)

                env = TradingEnv(df)
                obs = env._get_obs()
                action, confidence = agent.predict(obs)
                price = float(df["close"].iloc[-1])

                if action == 1 and confidence > 0.6:
                    atr = float(df["atr_14"].iloc[-1]) * price
                    sl = price - 2 * atr
                    tp = price + 4 * atr
                    result = await order_manager.place_buy(symbol, price, sl, tp, confidence)
                    if result.success and notify_fn:
                        notify_fn(f"GHOST AL: {symbol} @ {price:.4f} | Güven: {confidence:.2%}")

                elif action == 2:
                    result = await order_manager.place_sell(symbol, price)
                    if result.success and notify_fn:
                        notify_fn(f"GHOST SAT: {symbol} @ {price:.4f}")

            except Exception as e:
                logger.error(f"Ghost trade hatası [{symbol}]: {e}")

        if iteration % 12 == 0 and notify_fn:
            notify_fn(f"Ghost trading devam ediyor | {risk.status}")

        await asyncio.sleep(300)

    logger.info("Ghost trading tamamlandı")
