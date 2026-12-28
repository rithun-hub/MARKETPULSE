"""CoinGecko public API provider for cryptocurrency market data."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import pandas as pd
import requests

from config.catalog import COINGECKO_ID_MAP
from config.settings import settings

logger = logging.getLogger("marketpulse.coingecko")

SOURCE_NAME = "CoinGecko Public API"
BASE_URL = "https://api.coingecko.com/api/v3"


def _headers() -> Dict[str, str]:
    headers = {"Accept": "application/json", "User-Agent": "MARKETPULSE/1.0"}
    if settings.coingecko_api_key:
        headers["x-cg-demo-api-key"] = settings.coingecko_api_key
    return headers


def fetch_crypto_quotes(symbols: Optional[List[str]] = None) -> Tuple[Dict[str, Dict], Optional[str]]:
    """Fetch current USD quotes and 24h changes for supported crypto assets."""
    target_symbols = symbols or list(COINGECKO_ID_MAP.keys())
    id_to_sym = {COINGECKO_ID_MAP[s]: s for s in target_symbols if s in COINGECKO_ID_MAP}
    if not id_to_sym:
        return {}, None

    try:
        resp = requests.get(
            f"{BASE_URL}/simple/price",
            params={
                "ids": ",".join(id_to_sym.keys()),
                "vs_currencies": "usd",
                "include_24hr_change": "true",
                "include_24hr_vol": "true",
                "include_last_updated_at": "true",
            },
            headers=_headers(),
            timeout=settings.request_timeout_seconds,
        )
        if resp.status_code == 429:
            return {}, "CoinGecko public rate limit reached; try again shortly."
        resp.raise_for_status()
        payload = resp.json()

        quotes: Dict[str, Dict] = {}
        for cg_id, sym in id_to_sym.items():
            row = payload.get(cg_id)
            if not row or "usd" not in row:
                continue
            price = float(row["usd"])
            pct = float(row.get("usd_24h_change") or 0.0)
            prev = price / (1.0 + pct / 100.0) if (1.0 + pct / 100.0) != 0 else price
            updated_ts = row.get("last_updated_at")
            updated_iso = (
                datetime.fromtimestamp(updated_ts, tz=timezone.utc).isoformat()
                if updated_ts
                else datetime.now(timezone.utc).isoformat()
            )
            quotes[sym] = {
                "symbol": sym,
                "last_price": price,
                "previous_close": prev,
                "daily_change": price - prev,
                "pct_change": pct,
                "volume": float(row["usd_24h_vol"]) if row.get("usd_24h_vol") is not None else None,
                "last_updated": updated_iso,
                "data_status": "DELAYED",
                "data_source_name": SOURCE_NAME,
            }
        return quotes, None if quotes else "No crypto quotes returned from CoinGecko."
    except Exception as exc:
        logger.warning("CoinGecko quote fetch failed: %s", exc)
        return {}, str(exc)


def fetch_crypto_history(symbol: str, days: int = 365) -> Tuple[pd.DataFrame, Optional[str]]:
    """Fallback daily history from CoinGecko market_chart endpoint."""
    cg_id = COINGECKO_ID_MAP.get(symbol)
    if not cg_id:
        return pd.DataFrame(), f"No CoinGecko mapping for {symbol}."
    try:
        resp = requests.get(
            f"{BASE_URL}/coins/{cg_id}/market_chart",
            params={"vs_currency": "usd", "days": str(min(days, 365)), "interval": "daily"},
            headers=_headers(),
            timeout=settings.request_timeout_seconds,
        )
        if resp.status_code == 429:
            return pd.DataFrame(), "CoinGecko public rate limit reached."
        resp.raise_for_status()
        data = resp.json()
        prices = data.get("prices", [])
        vols = dict(data.get("total_volumes", []))
        if not prices:
            return pd.DataFrame(), "Empty CoinGecko market chart."

        records = []
        for ts_ms, price in prices:
            dt = pd.to_datetime(ts_ms, unit="ms", utc=True).tz_localize(None).normalize()
            vol = vols.get(ts_ms)
            records.append(
                {
                    "Date": dt,
                    "Open": float(price),
                    "High": float(price),
                    "Low": float(price),
                    "Close": float(price),
                    "Volume": float(vol) if vol is not None else None,
                }
            )
        df = pd.DataFrame(records).drop_duplicates(subset=["Date"], keep="last").set_index("Date").sort_index()
        return df, None
    except Exception as exc:
        logger.warning("CoinGecko history failed for %s: %s", symbol, exc)
        return pd.DataFrame(), str(exc)
