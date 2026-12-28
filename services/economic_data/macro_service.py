"""World Bank Open Data macroeconomic service with SQLite caching."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
import requests

from config.catalog import MACRO_COUNTRIES, WORLD_BANK_INDICATORS
from config.settings import settings
from database import repositories as repo

logger = logging.getLogger("marketpulse.macro")

SOURCE_NAME = "World Bank Open Data API"
WB_BASE = "https://api.worldbank.org/v2"


def _is_cache_fresh(df: pd.DataFrame, ttl_seconds: int) -> bool:
    if df.empty or "fetched_at" not in df.columns:
        return False
    try:
        latest = pd.to_datetime(df["fetched_at"], errors="coerce", utc=True).max()
        if pd.isna(latest):
            return False
        age = (datetime.now(timezone.utc) - latest.to_pydatetime()).total_seconds()
        return age < ttl_seconds
    except Exception:
        return False


def fetch_world_bank_indicator(
    indicator_code: str,
    country_codes: Optional[List[str]] = None,
    force_refresh: bool = False,
    db_path: Optional[Path] = None,
) -> Tuple[pd.DataFrame, str, Optional[str]]:
    """
    Retrieve macroeconomic indicator values across countries from World Bank Open Data.
    Returns (df, source_status, error_message).
    """
    codes = country_codes or list(MACRO_COUNTRIES.keys())
    cached = repo.get_economic_indicators(indicator_code=indicator_code, country_codes=codes, db_path=db_path)

    if not force_refresh and not cached.empty and _is_cache_fresh(cached, settings.macro_cache_ttl_seconds):
        return cached, "Cached Official World Bank Data", None

    meta = WORLD_BANK_INDICATORS.get(
        indicator_code,
        {"name": indicator_code, "unit": "%", "description": ""},
    )
    joined_codes = ";".join(codes)
    url = f"{WB_BASE}/country/{joined_codes}/indicator/{indicator_code}"

    try:
        resp = requests.get(
            url,
            params={"format": "json", "per_page": 500, "date": "2010:2026"},
            headers={"User-Agent": "MARKETPULSE/1.0"},
            timeout=settings.request_timeout_seconds,
        )
        resp.raise_for_status()
        payload = resp.json()

        if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
            if not cached.empty:
                return cached, "Cached Official World Bank Data (Fallback)", "Unexpected World Bank API response."
            return pd.DataFrame(), "Unavailable", "Unexpected World Bank API response structure."

        records: List[Dict] = []
        for entry in payload[1]:
            val = entry.get("value")
            if val is None:
                continue
            iso3 = entry.get("countryiso3code") or (entry.get("country") or {}).get("id")
            if not iso3:
                continue
            cname = MACRO_COUNTRIES.get(iso3) or (entry.get("country") or {}).get("value") or iso3
            try:
                yr = int(entry.get("date"))
            except Exception:
                continue
            records.append(
                {
                    "country_code": iso3,
                    "country_name": cname,
                    "indicator_code": indicator_code,
                    "indicator_name": meta["name"],
                    "year": yr,
                    "value": float(val),
                    "unit": meta["unit"],
                    "source_name": SOURCE_NAME,
                }
            )

        if records:
            repo.save_economic_indicators(records, db_path=db_path)
            repo.update_data_source_status(SOURCE_NAME, "OK", db_path=db_path)
            fresh = repo.get_economic_indicators(indicator_code=indicator_code, country_codes=codes, db_path=db_path)
            return fresh, SOURCE_NAME, None

        if not cached.empty:
            return cached, "Cached Official World Bank Data", None
        return pd.DataFrame(), "Unavailable", "World Bank returned no non-null values for this indicator."
    except Exception as exc:
        logger.warning("World Bank API fetch failed for %s: %s", indicator_code, exc)
        repo.update_data_source_status(SOURCE_NAME, "ERROR", str(exc), db_path=db_path)
        if not cached.empty:
            return cached, "Cached Official World Bank Data (Provider unreachable)", str(exc)
        return pd.DataFrame(), "Unavailable", str(exc)


def get_macro_snapshot(
    country_codes: Optional[List[str]] = None,
    force_refresh: bool = False,
    db_path: Optional[Path] = None,
) -> Tuple[pd.DataFrame, Dict[str, str]]:
    """
    Build a latest-available country comparison table across key economic indicators.
    """
    codes = country_codes or ["IND", "USA", "EMU", "GBR", "JPN", "CHN"]
    rows = []
    statuses: Dict[str, str] = {}

    for ind_code, meta in WORLD_BANK_INDICATORS.items():
        if ind_code == "NY.GDP.MKTP.CD":
            continue
        df, status, _ = fetch_world_bank_indicator(
            ind_code,
            country_codes=codes,
            force_refresh=force_refresh,
            db_path=db_path,
        )
        statuses[meta["name"]] = status
        if df.empty:
            continue
        for code in codes:
            sub = df[df["country_code"] == code].dropna(subset=["value"]).sort_values("year")
            if sub.empty:
                continue
            latest = sub.iloc[-1]
            rows.append(
                {
                    "Country": latest["country_name"],
                    "Code": code,
                    "Indicator": meta["name"],
                    "Latest Value": round(float(latest["value"]), 2),
                    "Unit": meta["unit"],
                    "Year": int(latest["year"]),
                    "Source": latest["source_name"],
                }
            )

    return pd.DataFrame(rows), statuses
