"""
Telegram bildirimleri ve komut arayüzü.
Bildirimleri gönderir; /stop, /status, /mode komutlarını dinler.
"""

import os
import asyncio
from loguru import logger

try:
    from telegram import Update, Bot
    from telegram.ext import Application, CommandHandler, ContextTypes
    TELEGRAM_AVAILABLE = True
except ImportError:
    TELEGRAM_AVAILABLE = False


class TelegramNotifier:
    def __init__(self):
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
        self.bot: "Bot | None" = None
        self.enabled = bool(self.token and self.chat_id and TELEGRAM_AVAILABLE)

    async def setup(self):
        if not self.enabled:
            logger.warning("Telegram devre dışı — token veya chat_id eksik")
            return
        self.bot = Bot(token=self.token)
        logger.info("Telegram bağlantısı kuruldu")

    def notify(self, message: str):
        """Senkron wrapper — asyncio loop'una iş ekler."""
        if not self.enabled or not self.bot:
            logger.info(f"[NOTIFY] {message}")
            return
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self._send(message))
            else:
                loop.run_until_complete(self._send(message))
        except Exception as e:
            logger.warning(f"Telegram gönderme hatası: {e}")

    async def _send(self, message: str):
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=f"🤖 Mukan\n{message}",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.error(f"Telegram API hatası: {e}")

    def get_notify_fn(self):
        """notify() metodunu callback olarak döndürür."""
        return self.notify


notifier = TelegramNotifier()
