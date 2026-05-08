"""
Mukan Trading AI — Ana giriş noktası.
Kullanım:
  python main.py --mode training
  python main.py --mode testing
  python main.py --mode live
"""

import asyncio
import os
import sys
from pathlib import Path

import click
from dotenv import load_dotenv
from loguru import logger
from rich.console import Console
from rich.panel import Panel

# .env yükleme (sunucuda /opt/mukan/.env, localde ./\.env)
env_path = Path("/opt/mukan/.env") if Path("/opt/mukan/.env").exists() else Path(".env")
load_dotenv(env_path)

console = Console()


def setup_logging():
    logger.remove()
    logger.add(sys.stdout, level=os.getenv("LOG_LEVEL", "INFO"), colorize=True)
    logger.add(
        "logs/mukan_{time:YYYY-MM-DD}.log",
        rotation="00:00",
        retention="30 days",
        level="DEBUG",
        encoding="utf-8",
    )


@click.command()
@click.option(
    "--mode",
    type=click.Choice(["training", "testing", "live"]),
    default=os.getenv("MUKAN_MODE", "training"),
    help="Çalışma modu",
)
@click.option("--symbol", default="BTC/USDT", help="Test modu için sembol")
@click.option("--backtest-only", is_flag=True, help="Sadece backtest çalıştır")
def main(mode: str, symbol: str, backtest_only: bool):
    setup_logging()
    Path("logs").mkdir(exist_ok=True)

    console.print(Panel(
        f"[bold green]Mukan Trading AI[/bold green]\n"
        f"Mod: [yellow]{mode.upper()}[/yellow]\n"
        f"Env: {env_path}",
        border_style="green"
    ))

    from src.data.database import db
    db.connect()

    from src.monitoring.telegram import notifier
    asyncio.run(notifier.setup())
    notify_fn = notifier.get_notify_fn()

    if mode == "training":
        from src.modes.training import run_training
        asyncio.run(run_training(notify_fn=notify_fn))

    elif mode == "testing":
        if backtest_only:
            from src.modes.testing import run_backtest
            result = asyncio.run(run_backtest(symbol=symbol))
            console.print(result)
        else:
            from src.modes.testing import run_ghost_trading
            symbols = [symbol] if symbol != "BTC/USDT" else ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
            asyncio.run(run_ghost_trading(symbols, duration_hours=48, notify_fn=notify_fn))

    elif mode == "live":
        confirm = click.confirm(
            "[CANLI MOD] Gerçek para ile işlem yapılacak. Onaylıyor musun?",
            default=False
        )
        if not confirm:
            console.print("İptal edildi.")
            return
        from src.modes.live import LiveEngine
        engine = LiveEngine(notify_fn=notify_fn)
        try:
            asyncio.run(engine.start())
        except KeyboardInterrupt:
            asyncio.run(engine.stop())


if __name__ == "__main__":
    main()
