"""Unified market data service with caching, search, performance metrics, and honest status tracking."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from config.catalog import ASSET_CATALOG, TROY_OUNCE_TO_GRAMS, get_asset_spec
from config.settings import settings
from database import repositories as repo
from services.market_data import coingecko_provider, yahoo_provider

logger = logging.getLogger("marketpulse.market_service")


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _is_fresh(ts: Optional[str], ttl_seconds: int) -> bool:
    dt = _parse_iso(ts)
    if dt is None:
        return False
    return (datetime.now(timezone.utc) - dt).total_seconds() < ttl_seconds


def refresh_dashboard_quotes(
    symbols: Optional[List[str]] = None,
    force: bool = False,
    db_path: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """Fetch or return cached quotes for catalog assets without fabricating missing data."""
    target_symbols = symbols or [a.symbol for a in ASSET_CATALOG]
    cached_rows = {a["symbol"]: a for a in repo.list_assets(db_path=db_path)}

    stale_symbols: List[str] = []
    for sym in target_symbols:
        row = cached_rows.get(sym)
        if (
            force
            or not row
            or row.get("last_price") is None
            or row.get("data_status") == "UNAVAILABLE"
            or not _is_fresh(row.get("last_updated"), settings.quote_cache_ttl_seconds)
        ):
            stale_symbols.append(sym)

    if stale_symbols:
        yahoo_quotes, y_err = yahoo_provider.fetch_batch_daily_quotes(stale_symbols)
        if yahoo_quotes:
            repo.update_data_source_status(yahoo_provider.SOURCE_NAME, "OK", db_path=db_path)
            for sym, q in yahoo_quotes.items():
                spec = get_asset_spec(sym)
                if spec:
                    q.update(
                        {
                            "name": spec.name,
                            "category": spec.category,
                            "region": spec.region,
                            "currency": spec.currency,
                            "exchange": spec.exchange,
                            "provider": spec.provider,
                            "provider_id": spec.provider_id,
                            "unit": spec.unit,
                            "description": spec.description,
                        }
                    )
                repo.upsert_asset(q, db_path=db_path)
        elif y_err:
            repo.update_data_source_status(yahoo_provider.SOURCE_NAME, "ERROR", y_err, db_path=db_path)

        # Cross-check or backfill crypto via CoinGecko when stale or missing
        crypto_missing = [
            s for s in stale_symbols
            if get_asset_spec(s) and get_asset_spec(s).category == "Cryptocurrency" and s not in yahoo_quotes
        ]
        if crypto_missing:
            cg_quotes, cg_err = coingecko_provider.fetch_crypto_quotes(crypto_missing)
            if cg_quotes:
                repo.update_data_source_status(coingecko_provider.SOURCE_NAME, "OK", db_path=db_path)
                for sym, q in cg_quotes.items():
                    spec = get_asset_spec(sym)
                    if spec:
                        q.update(
                            {
                                "name": spec.name,
                                "category": spec.category,
                                "region": spec.region,
                                "currency": spec.currency,
                                "exchange": spec.exchange,
                                "provider": "coingecko",
                                "provider_id": spec.provider_id,
                                "unit": spec.unit,
                                "description": spec.description,
                            }
                        )
                    repo.upsert_asset(q, db_path=db_path)
            elif cg_err:
                repo.update_data_source_status(coingecko_provider.SOURCE_NAME, "ERROR", cg_err, db_path=db_path)

        # Mark remaining symbols without cached values as UNAVAILABLE; existing cached get CACHED status
        refreshed = {a["symbol"]: a for a in repo.list_assets(db_path=db_path)}
        for sym in stale_symbols:
            if sym not in yahoo_quotes:
                existing = refreshed.get(sym)
                if existing and existing.get("last_price") is not None:
                    existing["data_status"] = "CACHED"
                    repo.upsert_asset(existing, db_path=db_path)
                else:
                    spec = get_asset_spec(sym)
                    if spec:
                        repo.upsert_asset(
                            {
                                "symbol": sym,
                                "name": spec.name,
                                "category": spec.category,
                                "region": spec.region,
                                "currency": spec.currency,
                                "exchange": spec.exchange,
                                "provider": spec.provider,
                                "provider_id": spec.provider_id,
                                "unit": spec.unit,
                                "description": spec.description,
                                "data_status": "UNAVAILABLE",
                            },
                            db_path=db_path,
                        )

    final_rows = {a["symbol"]: a for a in repo.list_assets(db_path=db_path)}
    return {s: final_rows[s] for s in target_symbols if s in final_rows}


def get_asset_history(
    symbol: str,
    interval: str = "1d",
    force_refresh: bool = False,
    db_path: Optional[Path] = None,
) -> Tuple[pd.DataFrame, str, Optional[str]]:
    """
    Return historical OHLCV DataFrame for a symbol, caching in SQLite.
    Returns (df, source_status_label, error_message).
    """
    cached_df = repo.get_historical_prices(symbol, interval=interval, db_path=db_path)
    last_fetch = repo.get_latest_history_fetch_time(symbol, interval=interval, db_path=db_path)

    ttl = 300 if interval != "1d" else settings.history_cache_ttl_seconds
    if not force_refresh and not cached_df.empty and _is_fresh(last_fetch, ttl):
        return cached_df, "Cached Historical Data", None

    period = "5d" if interval != "1d" else "max"
    df, err = yahoo_provider.fetch_history(symbol, period=period, interval=interval)
    if not df.empty:
        repo.save_historical_prices(
            symbol,
            df,
            interval=interval,
            data_source=yahoo_provider.SOURCE_NAME,
            db_path=db_path,
        )
        repo.update_data_source_status(yahoo_provider.SOURCE_NAME, "OK", db_path=db_path)

        # Also keep asset latest quote synced when daily history succeeds
        if interval == "1d":
            last_close = float(df.iloc[-1]["Close"])
            prev_close = float(df.iloc[-2]["Close"]) if len(df) >= 2 else last_close
            spec = get_asset_spec(symbol)
            asset_row = repo.get_asset(symbol, db_path=db_path) or {}
            repo.upsert_asset(
                {
                    "symbol": symbol,
                    "name": spec.name if spec else asset_row.get("name", symbol),
                    "category": spec.category if spec else asset_row.get("category", "Other"),
                    "region": spec.region if spec else asset_row.get("region", "Global"),
                    "currency": spec.currency if spec else asset_row.get("currency", "USD"),
                    "exchange": spec.exchange if spec else asset_row.get("exchange", "Market"),
                    "provider": spec.provider if spec else "yfinance",
                    "provider_id": symbol,
                    "unit": spec.unit if spec else asset_row.get("unit", "unit"),
                    "description": spec.description if spec else asset_row.get("description", ""),
                    "last_price": last_close,
                    "previous_close": prev_close,
                    "daily_change": last_close - prev_close,
                    "pct_change": ((last_close - prev_close) / prev_close * 100.0) if prev_close else 0.0,
                    "volume": None if pd.isna(df.iloc[-1].get("Volume")) else float(df.iloc[-1]["Volume"]),
                    "data_status": "DELAYED" if interval == "1d" else "HISTORICAL",
                    "data_source_name": yahoo_provider.SOURCE_NAME,
                    "last_updated": df.index[-1].isoformat(),
                },
                db_path=db_path,
            )
        return df, "Yahoo Finance (yfinance)", None

    # Fallback to CoinGecko for crypto daily history
    spec = get_asset_spec(symbol)
    if interval == "1d" and spec and spec.category == "Cryptocurrency":
        cg_df, cg_err = coingecko_provider.fetch_crypto_history(symbol, days=365)
        if not cg_df.empty:
            repo.save_historical_prices(
                symbol,
                cg_df,
                interval="1d",
                data_source=coingecko_provider.SOURCE_NAME,
                db_path=db_path,
            )
            repo.update_data_source_status(coingecko_provider.SOURCE_NAME, "OK", db_path=db_path)
            return cg_df, "CoinGecko Public API", None
        err = f"{err or ''} | {cg_err or ''}".strip(" |")

    if not cached_df.empty:
        return cached_df, "Cached Historical Data (Provider temporarily unavailable)", err

    return pd.DataFrame(), "Unavailable", err or "No historical data available."


def get_supported_chart_ranges(daily_df: pd.DataFrame, intraday_df: Optional[pd.DataFrame] = None) -> List[str]:
    """Return ONLY time ranges supported by actual available data."""
    ranges: List[str] = []
    if intraday_df is not None and len(intraday_df) >= 2:
        ranges.append("1D")

    if daily_df is None or len(daily_df) < 2:
        return ranges

    span_days = (daily_df.index.max() - daily_df.index.min()).days
    if span_days >= 5:
        ranges.append("1W")
    if span_days >= 25:
        ranges.append("1M")
    if span_days >= 160:
        ranges.append("6M")
    if span_days >= 330:
        ranges.append("1Y")
    if span_days >= 365 * 4:
        ranges.append("5Y")
    ranges.append("MAX")
    return ranges


def slice_history_for_range(
    daily_df: pd.DataFrame,
    selected_range: str,
    intraday_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Slice real historical data for a chosen supported range."""
    if selected_range == "1D" and intraday_df is not None and not intraday_df.empty:
        last_day = intraday_df.index.max().normalize()
        day_slice = intraday_df[intraday_df.index >= last_day]
        return day_slice if len(day_slice) >= 2 else intraday_df.tail(26)

    if daily_df is None or daily_df.empty:
        return pd.DataFrame()

    end_dt = daily_df.index.max()
    delta_map = {
        "1W": timedelta(days=7),
        "1M": timedelta(days=30),
        "6M": timedelta(days=182),
        "1Y": timedelta(days=365),
        "5Y": timedelta(days=365 * 5),
    }
    if selected_range in delta_map:
        cutoff = end_dt - delta_map[selected_range]
        sliced = daily_df[daily_df.index >= cutoff]
        return sliced if not sliced.empty else daily_df
    return daily_df


def compute_asset_performance(daily_df: pd.DataFrame) -> Dict[str, Optional[float]]:
    """Compute real performance statistics from daily close prices."""
    metrics: Dict[str, Optional[float]] = {
        "latest_close": None,
        "daily_pct": None,
        "weekly_pct": None,
        "monthly_pct": None,
        "yearly_pct": None,
        "high_52w": None,
        "low_52w": None,
        "annualized_volatility_pct": None,
        "max_drawdown_1y_pct": None,
        "sma_20": None,
        "sma_50": None,
        "rsi_14": None,
    }
    if daily_df is None or daily_df.empty:
        return metrics

    closes = daily_df["Close"].dropna()
    if closes.empty:
        return metrics

    latest = float(closes.iloc[-1])
    metrics["latest_close"] = latest

    def _pct_since(days: int) -> Optional[float]:
        target_dt = closes.index.max() - timedelta(days=days)
        prior = closes[closes.index <= target_dt]
        if prior.empty:
            return None
        base = float(prior.iloc[-1])
        return ((latest - base) / base * 100.0) if base else None

    if len(closes) >= 2:
        prev = float(closes.iloc[-2])
        metrics["daily_pct"] = ((latest - prev) / prev * 100.0) if prev else None
    metrics["weekly_pct"] = _pct_since(7)
    metrics["monthly_pct"] = _pct_since(30)
    metrics["yearly_pct"] = _pct_since(365)

    last_year = closes[closes.index >= (closes.index.max() - timedelta(days=365))]
    if not last_year.empty:
        metrics["high_52w"] = float(last_year.max())
        metrics["low_52w"] = float(last_year.min())
        roll_max = last_year.cummax()
        drawdowns = (last_year - roll_max) / roll_max * 100.0
        metrics["max_drawdown_1y_pct"] = float(drawdowns.min())

    returns = closes.pct_change().dropna().tail(252)
    if len(returns) >= 15:
        metrics["annualized_volatility_pct"] = float(returns.std() * np.sqrt(252) * 100.0)

    if len(closes) >= 20:
        metrics["sma_20"] = float(closes.tail(20).mean())
    if len(closes) >= 50:
        metrics["sma_50"] = float(closes.tail(50).mean())
    if len(closes) >= 15:
        delta = closes.diff().dropna()
        gain = delta.clip(lower=0).rolling(14).mean()
        loss = (-delta.clip(upper=0)).rolling(14).mean()
        last_loss = float(loss.iloc[-1]) if not pd.isna(loss.iloc[-1]) else 0.0
        last_gain = float(gain.iloc[-1]) if not pd.isna(gain.iloc[-1]) else 0.0
        if last_loss == 0:
            metrics["rsi_14"] = 100.0 if last_gain > 0 else 50.0
        else:
            rs = last_gain / last_loss
            metrics["rsi_14"] = 100.0 - (100.0 / (1.0 + rs))

    return metrics


def get_derived_indian_metal_rates(quotes: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """
    Compute derived INR precious metal reference prices from international COMEX futures and USD/INR.
    Explicitly marked as derived international benchmarks (excluding local duties/taxes).
    """
    usdinr = (quotes.get("USDINR=X") or {}).get("last_price")
    gold_usd = (quotes.get("GC=F") or {}).get("last_price")
    silver_usd = (quotes.get("SI=F") or {}).get("last_price")

    derived: Dict[str, Dict[str, Any]] = {}
    if usdinr and gold_usd:
        inr_per_g = (gold_usd / TROY_OUNCE_TO_GRAMS) * usdinr
        derived["GOLD_INR"] = {
            "inr_per_g": inr_per_g,
            "inr_per_10g": inr_per_g * 10.0,
            "note": "Derived international benchmark (COMEX Gold × USD/INR; excludes import duty & GST).",
        }
    if usdinr and silver_usd:
        inr_per_g = (silver_usd / TROY_OUNCE_TO_GRAMS) * usdinr
        derived["SILVER_INR"] = {
            "inr_per_g": inr_per_g,
            "inr_per_kg": inr_per_g * 1000.0,
            "note": "Derived international benchmark (COMEX Silver × USD/INR; excludes import duty & GST).",
        }
    return derived


def search_assets(
    query: str,
    allow_remote_lookup: bool = True,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Search curated assets by name, symbol, alias, or category, with optional live symbol lookup."""
    q = (query or "").strip().lower()
    all_assets = repo.list_assets(db_path=db_path)
    if not q:
        return all_assets

    scored: List[Tuple[int, Dict[str, Any]]] = []
    for row in all_assets:
        sym = row["symbol"].lower()
        name = row["name"].lower()
        cat = row["category"].lower()
        spec = get_asset_spec(row["symbol"])
        aliases = [al.lower() for al in spec.aliases] if spec else []

        score = 0
        if q == sym or q in aliases:
            score = 100
        elif sym.startswith(q) or name.startswith(q):
            score = 85
        elif q in name or any(q in al for al in aliases):
            score = 70
        elif q in sym or q in cat:
            score = 50
        if score > 0:
            scored.append((score, row))

    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    results = [item[1] for item in scored]

    if not results and allow_remote_lookup and len(q) >= 2 and " " not in q:
        meta = yahoo_provider.lookup_ticker_metadata(query.strip().upper())
        if meta:
            repo.upsert_asset(meta, db_path=db_path)
            saved = repo.get_asset(meta["symbol"], db_path=db_path)
            if saved:
                results.append(saved)

    return results


def build_beginner_analysis(asset: Dict[str, Any], perf: Dict[str, Optional[float]]) -> str:
    """Create a plain-English summary of an asset's recent trend and risk profile."""
    name = asset.get("name", asset.get("symbol", "This asset"))
    parts: List[str] = []

    monthly = perf.get("monthly_pct")
    yearly = perf.get("yearly_pct")
    vol = perf.get("annualized_volatility_pct")
    rsi = perf.get("rsi_14")
    sma20 = perf.get("sma_20")
    sma50 = perf.get("sma_50")
    latest = perf.get("latest_close")

    if monthly is not None:
        direction = "gained" if monthly >= 0 else "declined"
        parts.append(f"{name} has {direction} {abs(monthly):.2f}% over the past month")
        if yearly is not None:
            y_dir = "up" if yearly >= 0 else "down"
            parts[-1] += f" and is {y_dir} {abs(yearly):.2f}% over the past year."
        else:
            parts[-1] += "."
    elif yearly is not None:
        y_dir = "up" if yearly >= 0 else "down"
        parts.append(f"{name} is {y_dir} {abs(yearly):.2f}% over the past year.")

    if latest is not None and sma20 is not None and sma50 is not None:
        if latest > sma20 > sma50:
            parts.append("Its price is currently trading above both its 20-day and 50-day averages, showing a steady upward short-term trend.")
        elif latest < sma20 < sma50:
            parts.append("Its price is currently below both its 20-day and 50-day averages, reflecting downward short-term pressure.")
        else:
            parts.append("Its price is moving near its recent 20-day and 50-day averages, indicating mixed or consolidating momentum.")

    if vol is not None:
        if vol < 18:
            parts.append(f"Annualized price volatility is relatively moderate ({vol:.1f}%).")
        elif vol < 35:
            parts.append(f"Annualized price volatility is noticeable ({vol:.1f}%), so day-to-day swings can be meaningful.")
        else:
            parts.append(f"Annualized price volatility is high ({vol:.1f}%), indicating larger price swings and higher short-term risk.")

    if rsi is not None:
        if rsi >= 70:
            parts.append(f"Its 14-day momentum indicator (RSI {rsi:.1f}) is in an elevated zone after recent gains.")
        elif rsi <= 30:
            parts.append(f"Its 14-day momentum indicator (RSI {rsi:.1f}) is in a depressed zone after recent declines.")

    if not parts:
        return "Insufficient historical observations are available to summarize recent market behaviour."
    return " ".join(parts)
