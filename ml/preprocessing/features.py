"""Leakage-free feature engineering for asset price forecasting."""

from __future__ import annotations

from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd


def compute_rsi(series: pd.Series, window: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(window=window, min_periods=window).mean()
    loss = (-delta.clip(upper=0)).rolling(window=window, min_periods=window).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


def build_feature_matrix(
    df: pd.DataFrame,
    horizon_bars: int = 1,
    context_series: Optional[Dict[str, pd.Series]] = None,
) -> Tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
    """
    Build leakage-free technical, volatility, volume, and optional context features.

    Returns:
        X_full: feature matrix aligned to dates where all features are non-null
        y_target: forward `horizon_bars` log return aligned to X_full (NaN for the last `horizon_bars` rows)
        latest_row_df: single-row DataFrame for generating the live forward forecast
    """
    if df is None or df.empty or "Close" not in df.columns:
        return pd.DataFrame(), pd.Series(dtype=float), pd.DataFrame()

    work = df.copy().sort_index()
    close = work["Close"].astype(float)
    log_close = np.log(close.clip(lower=1e-8))

    feat = pd.DataFrame(index=work.index)
    # Multi-horizon historical returns
    for lag in (1, 3, 5, 10, 20):
        feat[f"ret_{lag}d"] = log_close.diff(lag)

    # Moving average ratios (stationary price position features)
    for win in (5, 10, 20, 50):
        sma = close.rolling(win, min_periods=win).mean()
        feat[f"sma_{win}_ratio"] = (close / sma) - 1.0

    # EMA / MACD
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    feat["macd_rel"] = (ema12 - ema26) / close.replace(0, np.nan)

    # RSI
    feat["rsi_14"] = (compute_rsi(close, 14) - 50.0) / 50.0

    # Volatility & Bollinger width
    ret1 = log_close.diff(1)
    feat["vol_5d"] = ret1.rolling(5, min_periods=5).std()
    feat["vol_20d"] = ret1.rolling(20, min_periods=20).std()
    std20 = close.rolling(20, min_periods=20).std()
    sma20 = close.rolling(20, min_periods=20).mean()
    feat["bb_width_20"] = (2.0 * std20) / sma20.replace(0, np.nan)

    # Intraday high-low range if available
    if "High" in work.columns and "Low" in work.columns:
        hl_range = (work["High"].astype(float) - work["Low"].astype(float)) / close.replace(0, np.nan)
        feat["hl_range_5d"] = hl_range.rolling(5, min_periods=3).mean()
    else:
        feat["hl_range_5d"] = feat["vol_5d"]

    # Volume dynamics (if meaningfully non-zero)
    if "Volume" in work.columns and work["Volume"].fillna(0).gt(0).sum() >= 30:
        vol = work["Volume"].astype(float).replace(0, np.nan)
        vol_ma20 = vol.rolling(20, min_periods=5).mean()
        feat["vol_ratio_20"] = np.log((vol / vol_ma20).clip(lower=0.1, upper=10.0)).fillna(0.0)
    else:
        feat["vol_ratio_20"] = 0.0

    # Calendar seasonality
    feat["day_of_week"] = work.index.day_of_week / 6.0

    # External currency / commodity / benchmark context returns (strictly aligned & lagged safely on same date)
    if context_series:
        for ctx_name, s in context_series.items():
            if s is None or s.empty:
                continue
            aligned = s.reindex(work.index).ffill()
            ctx_log = np.log(aligned.astype(float).clip(lower=1e-8))
            feat[f"ctx_{ctx_name}_ret5"] = ctx_log.diff(5).fillna(0.0)
            feat[f"ctx_{ctx_name}_ret20"] = ctx_log.diff(20).fillna(0.0)

    feat = feat.replace([np.inf, -np.inf], np.nan).dropna()
    if feat.empty:
        return pd.DataFrame(), pd.Series(dtype=float), pd.DataFrame()

    # Forward h-bar log return target
    target = (log_close.shift(-horizon_bars) - log_close).reindex(feat.index)
    latest_row_df = feat.iloc[[-1]].copy()

    valid_mask = target.notna()
    X_train_able = feat.loc[valid_mask].copy()
    y_train_able = target.loc[valid_mask].copy()
    return X_train_able, y_train_able, latest_row_df


def summarize_current_technicals(df: pd.DataFrame) -> Dict[str, float]:
    """Extract human-readable technical summary values from the latest historical bars."""
    if df is None or df.empty:
        return {}
    close = df["Close"].astype(float).dropna()
    if len(close) < 20:
        return {}

    latest = float(close.iloc[-1])
    sma20 = float(close.tail(20).mean())
    sma50 = float(close.tail(50).mean()) if len(close) >= 50 else sma20
    ret_5d = float((latest / close.iloc[-6] - 1.0) * 100.0) if len(close) >= 6 else 0.0
    ret_20d = float((latest / close.iloc[-21] - 1.0) * 100.0) if len(close) >= 21 else 0.0
    vol_20d = float(np.log(close / close.shift(1)).dropna().tail(20).std() * np.sqrt(252) * 100.0)
    rsi14 = float(compute_rsi(close, 14).iloc[-1])

    vol_ratio = None
    if "Volume" in df.columns and df["Volume"].fillna(0).gt(0).sum() >= 20:
        v = df["Volume"].astype(float).dropna()
        if len(v) >= 20 and v.tail(20).mean() > 0:
            vol_ratio = float(v.iloc[-1] / v.tail(20).mean())

    summary = {
        "latest_close": latest,
        "sma_20": sma20,
        "sma_50": sma50,
        "ret_5d_pct": ret_5d,
        "ret_20d_pct": ret_20d,
        "ann_vol_20d_pct": vol_20d,
        "rsi_14": rsi14,
    }
    if vol_ratio is not None:
        summary["volume_vs_20d_avg"] = vol_ratio
    return summary
