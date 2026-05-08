"""
RL eğitim ortamı — Gymnasium arayüzü.
AI ajanı bu ortamda geçmiş veriyle eğitilir.

Durum uzayı: Çoklu timeframe teknik indikatörler
Aksiyon uzayı: 0=Bekle, 1=Al (Long), 2=Sat/Kapat
Ödül: Risk-adjusted PnL (Sharpe benzeri)
"""

import numpy as np
import pandas as pd
import gymnasium as gym
from gymnasium import spaces
from loguru import logger


class TradingEnv(gym.Env):
    metadata = {"render_modes": ["human"]}

    def __init__(
        self,
        df: pd.DataFrame,
        initial_balance: float = 10_000.0,
        max_position_pct: float = 0.05,
        fee_pct: float = 0.001,       # Binance spot taker fee %0.1
        window_size: int = 60,         # Modelin geçmişe baktığı mum sayısı
        min_rr: float = 2.0,
    ):
        super().__init__()

        self.df = df.reset_index(drop=True)
        self.initial_balance = initial_balance
        self.max_position_pct = max_position_pct
        self.fee_pct = fee_pct
        self.window_size = window_size
        self.min_rr = min_rr

        # Feature kolonları (fiyat/zaman kolonları hariç)
        self.feature_cols = [
            c for c in df.columns
            if c not in ["symbol", "timeframe", "open_time", "open", "high", "low", "close", "volume"]
        ]
        self.n_features = len(self.feature_cols)

        # Aksiyon: 0=Bekle, 1=Al, 2=Sat
        self.action_space = spaces.Discrete(3)

        # Durum: [window_size x n_features] + [pozisyon durumu, bakiye oranı, unrealized_pnl]
        obs_size = self.window_size * self.n_features + 3
        self.observation_space = spaces.Box(
            low=-np.inf, high=np.inf, shape=(obs_size,), dtype=np.float32
        )

        self._reset_state()

    def _reset_state(self):
        self.balance = self.initial_balance
        self.position = 0.0       # coin miktarı
        self.entry_price = 0.0
        self.current_step = self.window_size
        self.peak_balance = self.initial_balance
        self.trades = []
        self.total_fees = 0.0

    def reset(self, seed=None, options=None):
        super().reset(seed=seed)
        self._reset_state()
        return self._get_obs(), {}

    def step(self, action: int):
        price = self.df["close"].iloc[self.current_step]
        reward = 0.0
        terminated = False

        if action == 1 and self.position == 0:  # AL
            position_usdt = self.balance * self.max_position_pct
            fee = position_usdt * self.fee_pct
            self.position = (position_usdt - fee) / price
            self.entry_price = price
            self.balance -= (position_usdt + fee)
            self.total_fees += fee
            reward = -fee / self.initial_balance  # Küçük negatif ödül (fee maliyeti)

        elif action == 2 and self.position > 0:  # SAT
            proceeds = self.position * price
            fee = proceeds * self.fee_pct
            net = proceeds - fee
            pnl = net - (self.entry_price * self.position)
            self.balance += net
            self.total_fees += fee
            self.trades.append({
                "entry": self.entry_price,
                "exit": price,
                "pnl": pnl,
                "pnl_pct": pnl / (self.entry_price * self.position),
            })
            # Ödül: normalize PnL + Sharpe benzeri ek prim
            reward = pnl / self.initial_balance
            if pnl > 0:
                reward *= 1.2   # Karlı işlemlere bonus
            self.position = 0.0
            self.entry_price = 0.0

        # Unrealized PnL ödülü (pozisyon tutarken küçük sinyal)
        if self.position > 0:
            unrealized = (price - self.entry_price) * self.position
            reward += (unrealized / self.initial_balance) * 0.01

        # Drawdown cezası
        total_value = self._portfolio_value(price)
        if total_value > self.peak_balance:
            self.peak_balance = total_value
        drawdown = (self.peak_balance - total_value) / self.peak_balance
        if drawdown > 0.15:
            reward -= 1.0   # Büyük ceza
            terminated = True

        self.current_step += 1
        if self.current_step >= len(self.df) - 1:
            terminated = True

        obs = self._get_obs()
        info = {
            "portfolio_value": total_value,
            "balance": self.balance,
            "position": self.position,
            "n_trades": len(self.trades),
            "total_fees": self.total_fees,
        }

        return obs, reward, terminated, False, info

    def _get_obs(self) -> np.ndarray:
        window = self.df[self.feature_cols].iloc[
            self.current_step - self.window_size: self.current_step
        ].values.flatten().astype(np.float32)

        price = self.df["close"].iloc[self.current_step]
        has_position = float(self.position > 0)
        balance_ratio = self.balance / self.initial_balance
        unrealized_pnl = (
            (price - self.entry_price) / self.entry_price if self.position > 0 else 0.0
        )

        return np.concatenate([window, [has_position, balance_ratio, unrealized_pnl]])

    def _portfolio_value(self, price: float) -> float:
        return self.balance + self.position * price

    def get_metrics(self) -> dict:
        """Eğitim sonunda performans metrikleri."""
        if not self.trades:
            return {"n_trades": 0}
        pnls = [t["pnl"] for t in self.trades]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        return {
            "n_trades": len(self.trades),
            "win_rate": len(wins) / len(self.trades),
            "avg_win": np.mean(wins) if wins else 0,
            "avg_loss": np.mean(losses) if losses else 0,
            "total_pnl": sum(pnls),
            "profit_factor": abs(sum(wins) / sum(losses)) if losses and sum(losses) != 0 else float("inf"),
            "total_fees": self.total_fees,
        }
