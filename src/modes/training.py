import asyncio
from pathlib import Path

from loguru import logger

from src.data.fetcher import load_candles_csv
from src.features.indicators import compute_all, normalize
from src.ai.agent import MukanAgent

# TF başına önerilen timestep — veri yoğunluğuna göre ayarlanmış
TF_RECOMMENDED_STEPS = {
    "1m":  1_000_000,
    "3m":    700_000,
    "5m":    500_000,
    "15m":   300_000,
    "30m":   200_000,
    "1h":    200_000,
    "2h":    150_000,
    "4h":    100_000,
    "6h":    100_000,
    "12h":    80_000,
    "1d":     80_000,
    "1w":     50_000,
}

AVAILABLE_FEATURES = [
    "large_trade",   # aggTrade tabanlı büyük işlem flag (collector'dan gelir, şimdilik skip)
    "cvd",           # Cumulative Volume Delta (collector'dan gelir, şimdilik skip)
    "ob_imbalance",  # Order Book Imbalance (collector'dan gelir, şimdilik skip)
    "funding_rate",  # Funding Rate (collector'dan gelir, şimdilik skip)
]

# feature_set'te collector verisine dayalı olanlar henüz hazır değil;
# şimdilik sadece teknik indikatörler (compute_all) kullanılır.


async def run_training(
    symbols: list[str] | None = None,
    timeframe: str = "1h",
    model_type: str = "general",   # "general" | "per_coin"
    feature_set: list[str] | None = None,
    total_timesteps: int = 2_000_000,
    notify_fn=None,
    start_date: str | None = None,  # "YYYY-MM-DD" — None ise baştan
    end_date: str | None = None,    # "YYYY-MM-DD" — None ise sona kadar
    continue_training: bool = False,
):
    import pandas as pd

    symbols     = symbols or ["BTC/USDT"]
    feature_set = feature_set or []

    if not total_timesteps:
        total_timesteps = TF_RECOMMENDED_STEPS.get(timeframe, 200_000)
        logger.info(f"Timestep otomatik seçildi: {total_timesteps:,} ({timeframe})")

    date_info = ""
    if start_date or end_date:
        date_info = f" | {start_date or '…'} → {end_date or '…'}"
    logger.info(f"=== EĞİTİM BAŞLADI | {model_type} | {symbols} | {timeframe}{date_info} | {total_timesteps:,} adım | devam={continue_training} ===")

    def _filter_dates(df: pd.DataFrame) -> pd.DataFrame:
        if "open_time" not in df.columns:
            return df
        df["open_time"] = pd.to_datetime(df["open_time"])
        if start_date:
            df = df[df["open_time"] >= pd.Timestamp(start_date)]
        if end_date:
            df = df[df["open_time"] <= pd.Timestamp(end_date)]
        return df.reset_index(drop=True)

    if model_type == "per_coin":
        for sym in symbols:
            await _train_single(
                sym, timeframe, total_timesteps, notify_fn,
                name_suffix=sym.replace("/", ""),
                filter_fn=_filter_dates,
                continue_training=continue_training,
            )
    else:
        dfs = []
        for sym in symbols:
            df = load_candles_csv(sym, timeframe)
            if df.empty:
                logger.warning(f"{sym} {timeframe} CSV boş, atlanıyor")
                continue
            df = _filter_dates(df)
            if df.empty:
                logger.warning(f"{sym} {timeframe} seçilen tarih aralığında veri yok, atlanıyor")
                continue
            df = compute_all(df)
            df = normalize(df)
            dfs.append(df)

        if not dfs:
            raise RuntimeError("Hiçbir sembol için veri bulunamadı — önce backfill çalıştırın")

        combined = pd.concat(dfs, ignore_index=True)
        logger.info(f"Birleştirilmiş veri: {len(combined):,} satır, {len(combined.columns)} kolon, {len(dfs)} sembol")

        split    = int(len(combined) * 0.8)
        train_df = combined.iloc[:split].copy()
        eval_df  = combined.iloc[split:].copy()

        meta = {
            "symbol":        ", ".join(symbols),
            "timeframe":     timeframe,
            "model_type":    "general",
            "data_range":    f"{start_date or '…'} → {end_date or '…'}",
            "rows":          len(combined),
            "trained_steps": total_timesteps,
        }
        agent = MukanAgent(model_name="mukan_general")
        agent.train(train_df, eval_df, total_timesteps=total_timesteps,
                    notify_fn=notify_fn, continue_training=continue_training, meta=meta)

    logger.info("=== EĞİTİM TAMAMLANDI ===")
    if notify_fn:
        notify_fn("Mukan eğitimi tamamlandı! Test moduna geçebilirsiniz.")


async def _train_single(symbol: str, timeframe: str, total_timesteps: int, notify_fn,
                        name_suffix: str, filter_fn=None, continue_training: bool = False,
                        start_date: str = None, end_date: str = None):
    df = load_candles_csv(symbol, timeframe)
    if df.empty:
        logger.error(f"{symbol} {timeframe} CSV bulunamadı")
        return

    if filter_fn:
        df = filter_fn(df)
    if df.empty:
        logger.warning(f"{symbol} {timeframe} seçilen tarih aralığında veri yok")
        return

    df = compute_all(df)
    df = normalize(df)
    logger.info(f"{symbol}: {len(df):,} satır")

    split    = int(len(df) * 0.8)
    train_df = df.iloc[:split].copy()
    eval_df  = df.iloc[split:].copy()

    data_start = str(df["open_time"].min())[:10] if "open_time" in df.columns else (start_date or "")
    data_end   = str(df["open_time"].max())[:10] if "open_time" in df.columns else (end_date or "")

    meta = {
        "symbol":        symbol,
        "timeframe":     timeframe,
        "model_type":    "per_coin",
        "data_range":    f"{data_start} → {data_end}",
        "rows":          len(df),
        "trained_steps": total_timesteps,
    }

    agent = MukanAgent(model_name=f"mukan_{name_suffix.lower()}_{timeframe}")
    agent.train(train_df, eval_df, total_timesteps=total_timesteps,
                notify_fn=notify_fn, continue_training=continue_training, meta=meta)
