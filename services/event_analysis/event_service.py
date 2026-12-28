"""Non-deterministic event transmission analysis and real historical analog performance."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from config.catalog import HISTORICAL_EVENT_ANALOGS, get_asset_spec
from services.market_data import market_service


POSSIBLE_REASONS_BY_CATEGORY = {
    "Industrial & Supply": [
        "Supply uncertainty and spare-capacity constraints",
        "Changes in production or shipping availability",
        "Higher transportation and freight costs",
        "Secondary inflation expectations",
    ],
    "Geopolitical": [
        "Policy, sanctions, or trade-restriction uncertainty",
        "Shifts in investor risk appetite and volatility",
        "Defensive rotation toward perceived safe-haven assets",
        "Cross-border currency sensitivity",
    ],
    "Economic Development": [
        "Interest-rate and borrowing-cost expectations",
        "Inflation trajectory and purchasing-power shifts",
        "Corporate earnings and credit growth outlook",
        "Exchange-rate and foreign-capital flow adjustments",
    ],
    "Natural Disaster": [
        "Temporary facility, port, or agricultural disruptions",
        "Localized commodity inventory tightening",
        "Insurance, rebuilding, and fiscal-response expectations",
    ],
}


def explain_potential_market_effects(event_or_news: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build a structured, non-deterministic market-impact explanation for a news item or global event.
    """
    category = event_or_news.get("category", "Economic Development")
    related = event_or_news.get("related_assets", [])
    asset_labels = []
    for sym in related:
        spec = get_asset_spec(sym)
        asset_labels.append(f"{spec.name} ({sym})" if spec else sym)

    reasons = POSSIBLE_REASONS_BY_CATEGORY.get(category, POSSIBLE_REASONS_BY_CATEGORY["Economic Development"])
    return {
        "potentially_affected_markets": asset_labels,
        "possible_reasons": reasons,
        "disclaimer": (
            "These relationships describe plausible economic channels and historical sensitivities, "
            "not guaranteed or deterministic price outcomes."
        ),
    }


def evaluate_historical_analog(
    analog: Dict[str, Any],
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Compute actual historical asset returns over a documented past event window
    using real historical price series when available.
    """
    start_dt = pd.to_datetime(analog["window_start"])
    end_dt = pd.to_datetime(analog["window_end"])

    observed_reactions: List[Dict[str, Any]] = []
    for sym in analog.get("reference_assets", []):
        spec = get_asset_spec(sym)
        df, _, _ = market_service.get_asset_history(sym, interval="1d", db_path=db_path)
        if df.empty:
            observed_reactions.append(
                {
                    "Symbol": sym,
                    "Asset": spec.name if spec else sym,
                    "Window Return (%)": None,
                    "Status": "Historical series unavailable",
                }
            )
            continue

        window_df = df[(df.index >= start_dt) & (df.index <= end_dt)]
        if len(window_df) < 2:
            observed_reactions.append(
                {
                    "Symbol": sym,
                    "Asset": spec.name if spec else sym,
                    "Window Return (%)": None,
                    "Status": "Insufficient bars in window",
                }
            )
            continue

        start_price = float(window_df.iloc[0]["Close"])
        end_price = float(window_df.iloc[-1]["Close"])
        ret_pct = ((end_price - start_price) / start_price * 100.0) if start_price else None
        observed_reactions.append(
            {
                "Symbol": sym,
                "Asset": spec.name if spec else sym,
                "Start Close": round(start_price, 2),
                "End Close": round(end_price, 2),
                "Window Return (%)": round(ret_pct, 2) if ret_pct is not None else None,
                "Status": f"Observed ({window_df.index[0].strftime('%Y-%m-%d')} to {window_df.index[-1].strftime('%Y-%m-%d')})",
            }
        )

    return {
        **analog,
        "observed_reactions": observed_reactions,
    }


def list_historical_analogs_with_data(db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    return [evaluate_historical_analog(item, db_path=db_path) for item in HISTORICAL_EVENT_ANALOGS]
