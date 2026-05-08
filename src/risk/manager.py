"""
Risk yöneticisi — bu katman bypass edilemez.
AI kararı ne olursa olsun, risk kuralları ihlal edilirse emir bloke edilir.
"""

import os
from dataclasses import dataclass
from loguru import logger


@dataclass
class RiskCheck:
    approved: bool
    reason: str
    adjusted_size: float = 0.0


class RiskManager:
    def __init__(self):
        self.max_portfolio_risk_pct = float(os.getenv("MAX_PORTFOLIO_RISK_PCT", 0.02))
        self.max_single_position_pct = float(os.getenv("MAX_SINGLE_POSITION_PCT", 0.05))
        self.max_daily_drawdown_pct = 0.05
        self.max_total_drawdown_pct = float(os.getenv("MAX_DRAWDOWN_PCT", 0.15))
        self.max_open_positions = 10
        self.min_risk_reward = 2.0

        self._open_positions: dict[str, dict] = {}
        self._daily_pnl: float = 0.0
        self._peak_portfolio_value: float = 0.0
        self._emergency_stop: bool = False

    def check_new_trade(
        self,
        symbol: str,
        entry_price: float,
        sl_price: float,
        tp_price: float,
        portfolio_value: float,
        available_balance: float,
    ) -> RiskCheck:
        if self._emergency_stop:
            return RiskCheck(False, "ACİL STOP aktif — tüm işlemler durduruldu")

        # Günlük zarar limiti
        if self._daily_pnl < -(portfolio_value * self.max_daily_drawdown_pct):
            self._emergency_stop = True
            return RiskCheck(False, f"Günlük zarar limiti aşıldı: {self._daily_pnl:.2f} USDT")

        # Toplam drawdown
        if self._peak_portfolio_value > 0:
            drawdown = (self._peak_portfolio_value - portfolio_value) / self._peak_portfolio_value
            if drawdown > self.max_total_drawdown_pct:
                self._emergency_stop = True
                return RiskCheck(False, f"Maksimum drawdown aşıldı: %{drawdown*100:.1f}")

        # Açık pozisyon sayısı
        if len(self._open_positions) >= self.max_open_positions:
            return RiskCheck(False, f"Maksimum açık pozisyon sayısına ulaşıldı: {self.max_open_positions}")

        # Aynı sembol zaten açık mı?
        if symbol in self._open_positions:
            return RiskCheck(False, f"{symbol} için zaten açık pozisyon var")

        # Risk/ödül oranı
        risk = abs(entry_price - sl_price)
        reward = abs(tp_price - entry_price)
        if risk == 0:
            return RiskCheck(False, "Stop loss fiyatı giriş fiyatıyla aynı")
        rr = reward / risk
        if rr < self.min_risk_reward:
            return RiskCheck(False, f"R/R oranı yetersiz: {rr:.2f} (minimum {self.min_risk_reward})")

        # Pozisyon büyüklüğü hesapla (risk bazlı)
        risk_amount = portfolio_value * self.max_portfolio_risk_pct
        position_size_usdt = risk_amount / (risk / entry_price)

        # Tek pozisyon limiti
        max_position_usdt = portfolio_value * self.max_single_position_pct
        position_size_usdt = min(position_size_usdt, max_position_usdt, available_balance)

        if position_size_usdt < 10:
            return RiskCheck(False, "Pozisyon büyüklüğü çok küçük (< 10 USDT)")

        logger.info(
            f"Risk onaylandı: {symbol} | Pozisyon: {position_size_usdt:.2f} USDT | R/R: {rr:.2f}"
        )
        return RiskCheck(True, "Onaylandı", adjusted_size=position_size_usdt)

    def register_open(self, symbol: str, entry_price: float, quantity: float, sl: float, tp: float):
        self._open_positions[symbol] = {
            "entry": entry_price,
            "quantity": quantity,
            "sl": sl,
            "tp": tp,
        }

    def register_close(self, symbol: str, exit_price: float, portfolio_value: float):
        pos = self._open_positions.pop(symbol, None)
        if pos:
            pnl = (exit_price - pos["entry"]) * pos["quantity"]
            self._daily_pnl += pnl
            if portfolio_value > self._peak_portfolio_value:
                self._peak_portfolio_value = portfolio_value
            logger.info(f"{symbol} kapatıldı | PnL: {pnl:+.2f} USDT")

    def reset_daily(self):
        """Her gün gece yarısı çağrılır."""
        self._daily_pnl = 0.0
        logger.info("Günlük PnL sıfırlandı")

    def release_emergency_stop(self):
        """Manuel onay sonrası acil durum kaldırılır."""
        self._emergency_stop = False
        logger.warning("Acil stop kaldırıldı — dikkatli olun!")

    @property
    def status(self) -> dict:
        return {
            "emergency_stop": self._emergency_stop,
            "open_positions": len(self._open_positions),
            "daily_pnl": self._daily_pnl,
            "peak_value": self._peak_portfolio_value,
        }
