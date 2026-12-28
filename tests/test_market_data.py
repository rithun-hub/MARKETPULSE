"""Tests for market data retrieval, missing-data handling, search, and historical charts."""

from __future__ import annotations

import pandas as pd

from database import repositories as repo
from modules import ui_components as ui
from services.market_data import market_service, yahoo_provider


def test_search_assets_matches_indian_and_global(temp_db):
    res_rel = market_service.search_assets("Reliance", allow_remote_lookup=False, db_path=temp_db)
    assert any(r["symbol"] == "RELIANCE.NS" for r in res_rel)

    res_gold = market_service.search_assets("gold", allow_remote_lookup=False, db_path=temp_db)
    assert any(r["symbol"] == "GC=F" for r in res_gold)

    res_btc = market_service.search_assets("Bitcoin", allow_remote_lookup=False, db_path=temp_db)
    assert any(r["symbol"] == "BTC-USD" for r in res_btc)


def test_missing_data_handling_never_fabricates_prices(temp_db, monkeypatch):
    monkeypatch.setattr(
        yahoo_provider,
        "fetch_batch_daily_quotes",
        lambda syms: ({}, "Simulated network failure"),
    )
    monkeypatch.setattr(
        "services.market_data.coingecko_provider.fetch_crypto_quotes",
        lambda syms: ({}, "Simulated CoinGecko failure"),
    )

    quotes = market_service.refresh_dashboard_quotes(["RELIANCE.NS", "BTC-USD"], force=True, db_path=temp_db)
    assert quotes["RELIANCE.NS"]["data_status"] == "UNAVAILABLE"
    assert quotes["RELIANCE.NS"]["last_price"] is None
    assert quotes["BTC-USD"]["data_status"] == "UNAVAILABLE"
    assert quotes["BTC-USD"]["last_price"] is None


def test_history_fallback_and_chart_ranges(temp_db, sample_price_df, monkeypatch):
    repo.save_historical_prices("TCS.NS", sample_price_df, interval="1d", db_path=temp_db)

    # Simulate provider outage while cache is stale -> should serve cached data cleanly
    monkeypatch.setattr(
        yahoo_provider,
        "fetch_history",
        lambda sym, period="max", interval="1d": (pd.DataFrame(), "Timeout"),
    )
    df, status, err = market_service.get_asset_history("TCS.NS", interval="1d", force_refresh=True, db_path=temp_db)
    assert not df.empty
    assert "Cached" in status

    # Supported chart ranges: 260 business days (~364 calendar days) -> no 5Y, no 1D without intraday
    supported = market_service.get_supported_chart_ranges(df, intraday_df=None)
    assert "1W" in supported
    assert "1M" in supported
    assert "MAX" in supported
    assert "1D" not in supported
    assert "5Y" not in supported

    fig = ui.build_price_line_chart(df, "TCS.NS Test Chart", "INR", show_moving_averages=True)
    assert len(fig.data) >= 3  # Close + SMA20 + SMA50


def test_derived_indian_metal_rates():
    quotes = {
        "USDINR=X": {"last_price": 85.0},
        "GC=F": {"last_price": 2700.0},
        "SI=F": {"last_price": 31.0},
    }
    derived = market_service.get_derived_indian_metal_rates(quotes)
    assert "GOLD_INR" in derived
    assert "SILVER_INR" in derived
    assert derived["GOLD_INR"]["inr_per_10g"] > 70000
    assert derived["SILVER_INR"]["inr_per_kg"] > 80000
