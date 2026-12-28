"""Tests for SQLite schema, seeding, and repository operations."""

from __future__ import annotations

from database import repositories as repo
from database.connection import get_connection


EXPECTED_TABLES = {
    "assets",
    "historical_prices",
    "data_sources",
    "economic_indicators",
    "news",
    "global_events",
    "predictions",
    "prediction_results",
    "users",
    "portfolio_holdings",
    "transactions",
    "watchlists",
    "alerts",
    "export_history",
}


def test_schema_creates_all_tables_and_seeds(temp_db):
    conn = get_connection(temp_db)
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        table_names = {r["name"] for r in rows}
    finally:
        conn.close()

    assert EXPECTED_TABLES.issubset(table_names)
    assets = repo.list_assets(db_path=temp_db)
    assert len(assets) >= 25
    symbols = {a["symbol"] for a in assets}
    assert {"^NSEI", "^BSESN", "RELIANCE.NS", "GC=F", "BTC-USD", "^GSPC"}.issubset(symbols)

    sources = repo.list_data_sources(db_path=temp_db)
    assert len(sources) >= 5


def test_historical_prices_roundtrip(temp_db, sample_price_df):
    inserted = repo.save_historical_prices("RELIANCE.NS", sample_price_df, interval="1d", db_path=temp_db)
    assert inserted == len(sample_price_df)

    loaded = repo.get_historical_prices("RELIANCE.NS", interval="1d", db_path=temp_db)
    assert len(loaded) == len(sample_price_df)
    assert round(float(loaded.iloc[-1]["Close"]), 4) == round(float(sample_price_df.iloc[-1]["Close"]), 4)
