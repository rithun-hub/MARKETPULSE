"""Yahoo Finance data provider using yfinance with clean error handling."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yfinance as yf

logger = logging.getLogger("marketpulse.yahoo")

SOURCE_NAME = "Yahoo Finance (yfinance)"


def _normalize_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize yfinance DataFrame columns and index to clean naive UTC-sorted OHLCV."""
    if df is None or df.empty:
        return pd.DataFrame()

    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = out.columns.get_level_values(0)

    keep_cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in out.columns]
    if "Close" not in keep_cols:
        return pd.DataFrame()

    out = out[keep_cols].copy()
    idx = pd.to_datetime(out.index, errors="coerce", utc=True)
    out.index = idx.tz_localize(None)
    out.index.name = "Date"
    out = out.dropna(subset=["Close"])
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


def fetch_history(
    symbol: str,
    period: str = "5y",
    interval: str = "1d",
) -> Tuple[pd.DataFrame, Optional[str]]:
    """Fetch historical OHLCV data for a single symbol from Yahoo Finance."""
    try:
        ticker = yf.Ticker(symbol)
        raw = ticker.history(period=period, interval=interval, auto_adjust=False)
        df = _normalize_ohlcv_df(raw)
        if df.empty:
            return pd.DataFrame(), f"No historical records returned by Yahoo Finance for {symbol}."
        return df, None
    except Exception as exc:
        logger.warning("Yahoo Finance history error for %s (%s/%s): %s", symbol, period, interval, exc)
        return pd.DataFrame(), str(exc)


def fetch_batch_daily_quotes(symbols: List[str]) -> Tuple[Dict[str, Dict], Optional[str]]:
    """Fetch recent daily OHLCV bars in batch to compute latest quote & daily change."""
    if not symbols:
        return {}, None

    quotes: Dict[str, Dict] = {}
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        raw = yf.download(
            tickers=symbols,
            period="7d",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
        if raw is None or raw.empty:
            return {}, "Yahoo Finance batch download returned no rows."

        single_ticker = len(symbols) == 1
        for sym in symbols:
            try:
                if single_ticker:
                    sub = _normalize_ohlcv_df(raw)
                else:
                    if sym not in raw.columns.get_level_values(0):
                        continue
                    sub = _normalize_ohlcv_df(raw[sym])

                if sub.empty:
                    continue

                latest_row = sub.iloc[-1]
                last_price = float(latest_row["Close"])
                prev_close = float(sub.iloc[-2]["Close"]) if len(sub) >= 2 else last_price
                daily_change = last_price - prev_close
                pct_change = (daily_change / prev_close * 100.0) if prev_close else 0.0
                vol = latest_row.get("Volume")
                quotes[sym] = {
                    "symbol": sym,
                    "last_price": last_price,
                    "previous_close": prev_close,
                    "daily_change": daily_change,
                    "pct_change": pct_change,
                    "volume": None if pd.isna(vol) else float(vol),
                    "last_updated": sub.index[-1].isoformat(),
                    "fetched_at": now_iso,
                    "data_status": "DELAYED",
                    "data_source_name": SOURCE_NAME,
                }
            except Exception as inner_exc:
                logger.debug("Skipping quote extraction for %s: %s", sym, inner_exc)

        return quotes, None if quotes else "No valid symbol quotes parsed from Yahoo Finance."
    except Exception as exc:
        logger.warning("Yahoo Finance batch quote fetch failed: %s", exc)
        return {}, str(exc)


def lookup_ticker_metadata(symbol: str) -> Optional[Dict]:
    """Attempt to resolve metadata for an arbitrary ticker symbol not in the curated catalog."""
    try:
        sym = symbol.strip().upper()
        if not sym:
            return None
        ticker = yf.Ticker(sym)
        hist = _normalize_ohlcv_df(ticker.history(period="1mo", interval="1d", auto_adjust=False))
        if hist.empty:
            return None

        info = {}
        try:
            info = ticker.info or {}
        except Exception:
            info = {}

        quote_type = (info.get("quoteType") or "").upper()
        if sym.endswith(".NS") or sym.endswith(".BO"):
            category = "Indian Stock"
            region = "India"
        elif quote_type == "CRYPTOCURRENCY":
            category = "Cryptocurrency"
            region = "Global"
        elif quote_type == "INDEX":
            category = "Global Index"
            region = "Global"
        elif quote_type == "CURRENCY":
            category = "Forex"
            region = "Global"
        else:
            category = "Global Stock"
            region = info.get("country") or "Global"

        last_price = float(hist.iloc[-1]["Close"])
        prev_close = float(hist.iloc[-2]["Close"]) if len(hist) >= 2 else last_price
        daily_change = last_price - prev_close
        pct_change = (daily_change / prev_close * 100.0) if prev_close else 0.0

        return {
            "symbol": sym,
            "name": info.get("shortName") or info.get("longName") or sym,
            "category": category,
            "region": region,
            "currency": info.get("currency") or ("INR" if sym.endswith((".NS", ".BO")) else "USD"),
            "exchange": info.get("exchange") or "Yahoo Finance",
            "provider": "yfinance",
            "provider_id": sym,
            "unit": "share",
            "description": info.get("longBusinessSummary") or f"Market instrument {sym} resolved via Yahoo Finance.",
            "last_price": last_price,
            "previous_close": prev_close,
            "daily_change": daily_change,
            "pct_change": pct_change,
            "volume": None if pd.isna(hist.iloc[-1].get("Volume")) else float(hist.iloc[-1]["Volume"]),
            "data_status": "DELAYED",
            "data_source_name": SOURCE_NAME,
            "last_updated": hist.index[-1].isoformat(),
        }
    except Exception as exc:
        logger.warning("Ticker lookup failed for %s: %s", symbol, exc)
        return None
