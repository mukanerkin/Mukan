"""
Teknik indikatörler ve feature mühendisliği.
AI modelinin gördüğü tüm sinyaller burada hesaplanır.
"""

import os
from datetime import timezone
from pathlib import Path

import numpy as np
import pandas as pd
import ta

COLLECTOR_DIR = Path(os.getenv("CSV_DIR", "/opt/mukan/data/csv")).parent / "collector"


def compute_all(df: pd.DataFrame) -> pd.DataFrame:
    """
    Ham OHLCV DataFrame'ine tüm teknik indikatörleri ekler.
    Giriş sütunları: open, high, low, close, volume
    """
    df = df.copy()

    # --- Trend ---
    df["ema_9"] = ta.trend.ema_indicator(df["close"], window=9)
    df["ema_21"] = ta.trend.ema_indicator(df["close"], window=21)
    df["ema_50"] = ta.trend.ema_indicator(df["close"], window=50)
    df["ema_200"] = ta.trend.ema_indicator(df["close"], window=200)
    df["sma_50"] = ta.trend.sma_indicator(df["close"], window=50)
    df["sma_200"] = ta.trend.sma_indicator(df["close"], window=200)

    # EMA golden/death cross
    df["ema_cross"] = np.where(df["ema_9"] > df["ema_21"], 1, -1)

    # MACD
    macd = ta.trend.MACD(df["close"])
    df["macd"] = macd.macd()
    df["macd_signal"] = macd.macd_signal()
    df["macd_hist"] = macd.macd_diff()

    # ADX (trend gücü)
    adx = ta.trend.ADXIndicator(df["high"], df["low"], df["close"])
    df["adx"] = adx.adx()
    df["adx_pos"] = adx.adx_pos()
    df["adx_neg"] = adx.adx_neg()

    # --- Momentum ---
    df["rsi_14"] = ta.momentum.rsi(df["close"], window=14)
    df["rsi_7"] = ta.momentum.rsi(df["close"], window=7)

    stoch = ta.momentum.StochasticOscillator(df["high"], df["low"], df["close"])
    df["stoch_k"] = stoch.stoch()
    df["stoch_d"] = stoch.stoch_signal()

    df["cci"] = ta.trend.cci(df["high"], df["low"], df["close"], window=20)
    df["williams_r"] = ta.momentum.williams_r(df["high"], df["low"], df["close"])

    # --- Volatilite ---
    bb = ta.volatility.BollingerBands(df["close"])
    df["bb_upper"] = bb.bollinger_hband()
    df["bb_mid"] = bb.bollinger_mavg()
    df["bb_lower"] = bb.bollinger_lband()
    df["bb_width"] = (df["bb_upper"] - df["bb_lower"]) / df["bb_mid"]
    df["bb_pct"] = bb.bollinger_pband()   # fiyat band içinde nerede?

    df["atr_14"] = ta.volatility.average_true_range(df["high"], df["low"], df["close"])
    df["atr_pct"] = df["atr_14"] / df["close"]  # normalize ATR

    # --- Hacim ---
    df["obv"] = ta.volume.on_balance_volume(df["close"], df["volume"])
    df["vwap"] = ta.volume.volume_weighted_average_price(
        df["high"], df["low"], df["close"], df["volume"]
    )
    df["mfi"] = ta.volume.money_flow_index(
        df["high"], df["low"], df["close"], df["volume"]
    )
    df["volume_sma_20"] = df["volume"].rolling(20).mean()
    df["volume_ratio"] = df["volume"] / df["volume_sma_20"]  # >1.5 = hacim patlaması

    # --- Destek / Direnç (Swing high/low) ---
    df["swing_high"] = _swing_high(df["high"], window=5)
    df["swing_low"] = _swing_low(df["low"], window=5)
    df["dist_to_support"] = (df["close"] - df["swing_low"]) / df["close"]
    df["dist_to_resistance"] = (df["swing_high"] - df["close"]) / df["close"]

    # --- Mum kalıpları (basit) ---
    df["body_size"] = abs(df["close"] - df["open"]) / df["open"]
    df["upper_wick"] = (df["high"] - df[["close", "open"]].max(axis=1)) / df["open"]
    df["lower_wick"] = (df[["close", "open"]].min(axis=1) - df["low"]) / df["open"]
    df["is_bullish"] = (df["close"] > df["open"]).astype(int)

    # --- Getiri ---
    df["return_1"] = df["close"].pct_change(1)
    df["return_5"] = df["close"].pct_change(5)
    df["return_20"] = df["close"].pct_change(20)

    # --- Collector feature'ları (varsa) ---
    if "symbol" in df.columns:
        symbol = df["symbol"].iloc[0]
        df = _merge_collector_features(df, symbol)

    return df.dropna()


def _merge_collector_features(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """
    Collector CSV'lerinden large_trade, cvd, ob_imbalance verilerini
    her muma resample ederek ekler. Dosya yoksa sessizce atlar.
    """
    slug     = symbol.replace("/", "-").replace(":", "-")
    sym_dir  = COLLECTOR_DIR / slug
    if not sym_dir.exists():
        return df

    # open_time datetime — timezone-naive yapıyoruz (CSV'ler UTC naive)
    df = df.copy()
    df["open_time"] = pd.to_datetime(df["open_time"]).dt.tz_localize(None)

    # aggTrade dosyalarını birleştir
    trade_files = sorted(sym_dir.glob("aggtrade_*.csv"))
    if trade_files:
        try:
            trades = pd.concat([pd.read_csv(f) for f in trade_files], ignore_index=True)
            trades["ts"] = pd.to_datetime(trades["ts"]).dt.tz_localize(None)
            trades = trades.sort_values("ts")

            # Her mum için: toplam notional, large trade sayısı, CVD delta
            trades.set_index("ts", inplace=True)
            resampled = trades.resample("1min").agg(
                total_notional=("notional", "sum"),
                large_trade_count=("large", "sum"),
                cvd_last=("cvd", "last"),
            ).reset_index()

            # df'teki timeframe'e göre mum başlangıcına hizala
            df = pd.merge_asof(
                df.sort_values("open_time"),
                resampled.rename(columns={"ts": "open_time"}),
                on="open_time",
                direction="backward",
            )
        except Exception:
            pass

    # depth (bookTicker) dosyalarını birleştir
    depth_files = sorted(sym_dir.glob("depth_*.csv"))
    if depth_files:
        try:
            depth = pd.concat([pd.read_csv(f) for f in depth_files], ignore_index=True)
            depth["ts"] = pd.to_datetime(depth["ts"]).dt.tz_localize(None)
            depth = depth.sort_values("ts")

            depth.set_index("ts", inplace=True)
            resampled_d = depth.resample("1min").agg(
                ob_imbalance=("imbalance", "mean"),
                spread_mean=("spread", "mean"),
            ).reset_index()

            df = pd.merge_asof(
                df.sort_values("open_time"),
                resampled_d.rename(columns={"ts": "open_time"}),
                on="open_time",
                direction="backward",
            )
        except Exception:
            pass

    return df


def _swing_high(series: pd.Series, window: int = 5) -> pd.Series:
    """Son N mumun en yüksek swing high'ını backward-fill eder."""
    rolling_max = series.rolling(window * 2 + 1, center=True).max()
    swing = series.where(series == rolling_max, np.nan)
    return swing.ffill()


def _swing_low(series: pd.Series, window: int = 5) -> pd.Series:
    """Son N mumun en düşük swing low'unu backward-fill eder."""
    rolling_min = series.rolling(window * 2 + 1, center=True).min()
    swing = series.where(series == rolling_min, np.nan)
    return swing.ffill()


def normalize(df: pd.DataFrame, exclude: list[str] = None) -> pd.DataFrame:
    """
    Model girdisi için min-max normalizasyonu.
    Fiyat bazlı kolonlar zaten pct/ratio olduğu için çoğu zaten [0,1] civarındadır.
    """
    # open/high/low/close/volume ham fiyat — environment bunları doğrudan kullanır,
    # normalize edilirse price=0 olup NaN/divide-by-zero üretir
    exclude = set(exclude or []) | {"symbol", "timeframe", "open_time",
                                     "open", "high", "low", "close", "volume"}
    numeric_cols = [c for c in df.select_dtypes(include=np.number).columns
                    if c not in exclude]
    col_min = df[numeric_cols].min()
    col_max = df[numeric_cols].max()
    denom   = (col_max - col_min).replace(0, 1)   # sabit kolonları 0'a bölme
    df[numeric_cols] = (df[numeric_cols] - col_min) / denom
    df[numeric_cols] = df[numeric_cols].fillna(0)  # kalan NaN'ları temizle
    return df
