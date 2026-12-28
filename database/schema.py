"""Database schema definition and initial catalog/source seeding."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from config.catalog import ASSET_CATALOG
from database.connection import transaction


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS data_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        provider_type TEXT NOT NULL,
        base_url TEXT NOT NULL,
        terms_notes TEXT NOT NULL,
        requires_api_key INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'UNKNOWN',
        last_checked_at TEXT,
        last_error TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS assets (
        symbol TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        region TEXT NOT NULL,
        currency TEXT NOT NULL,
        exchange TEXT NOT NULL,
        provider TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        unit TEXT NOT NULL DEFAULT 'unit',
        description TEXT NOT NULL DEFAULT '',
        last_price REAL,
        previous_close REAL,
        daily_change REAL,
        pct_change REAL,
        volume REAL,
        data_status TEXT NOT NULL DEFAULT 'UNAVAILABLE',
        data_source_name TEXT,
        last_updated TEXT,
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS historical_prices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL,
        interval TEXT NOT NULL DEFAULT '1d',
        price_date TEXT NOT NULL,
        open REAL,
        high REAL,
        low REAL,
        close REAL NOT NULL,
        volume REAL,
        data_source TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        FOREIGN KEY (symbol) REFERENCES assets(symbol) ON DELETE CASCADE,
        UNIQUE(symbol, interval, price_date)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_hist_symbol_interval_date
    ON historical_prices(symbol, interval, price_date);
    """,
    """
    CREATE TABLE IF NOT EXISTS economic_indicators (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        country_code TEXT NOT NULL,
        country_name TEXT NOT NULL,
        indicator_code TEXT NOT NULL,
        indicator_name TEXT NOT NULL,
        year INTEGER NOT NULL,
        value REAL,
        unit TEXT NOT NULL,
        source_name TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        UNIQUE(country_code, indicator_code, year)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_econ_country_indicator
    ON economic_indicators(country_code, indicator_code, year);
    """,
    """
    CREATE TABLE IF NOT EXISTS news (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        headline TEXT NOT NULL,
        summary TEXT NOT NULL,
        category TEXT NOT NULL,
        region TEXT NOT NULL,
        published_at TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_url TEXT NOT NULL UNIQUE,
        related_assets_json TEXT NOT NULL DEFAULT '[]',
        sentiment_hint TEXT NOT NULL DEFAULT 'Neutral',
        fetched_at TEXT NOT NULL
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_news_published
    ON news(published_at DESC);
    """,
    """
    CREATE TABLE IF NOT EXISTS global_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        category TEXT NOT NULL,
        region TEXT NOT NULL,
        event_date TEXT NOT NULL,
        summary TEXT NOT NULL,
        affected_assets_json TEXT NOT NULL DEFAULT '[]',
        transmission_notes_json TEXT NOT NULL DEFAULT '[]',
        source_name TEXT NOT NULL,
        source_url TEXT NOT NULL DEFAULT '',
        fetched_at TEXT NOT NULL,
        UNIQUE(title, event_date)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS predictions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL,
        horizon_label TEXT NOT NULL,
        horizon_days INTEGER NOT NULL,
        reference_price REAL NOT NULL,
        predicted_price REAL NOT NULL,
        lower_bound REAL NOT NULL,
        upper_bound REAL NOT NULL,
        expected_direction TEXT NOT NULL,
        selected_model TEXT NOT NULL,
        validation_mae REAL,
        validation_rmse REAL,
        validation_mape REAL,
        directional_accuracy REAL,
        interval_coverage REAL,
        reasons_json TEXT NOT NULL DEFAULT '[]',
        model_comparison_json TEXT NOT NULL DEFAULT '[]',
        feature_summary_json TEXT NOT NULL DEFAULT '{}',
        data_points_used INTEGER NOT NULL,
        target_date TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        FOREIGN KEY (symbol) REFERENCES assets(symbol) ON DELETE CASCADE
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_predictions_symbol_horizon
    ON predictions(symbol, horizon_days, generated_at DESC);
    """,
    """
    CREATE TABLE IF NOT EXISTS prediction_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        prediction_id INTEGER NOT NULL UNIQUE,
        symbol TEXT NOT NULL,
        target_date TEXT NOT NULL,
        predicted_price REAL NOT NULL,
        actual_price REAL,
        absolute_error REAL,
        percentage_error REAL,
        direction_correct INTEGER,
        within_interval INTEGER,
        evaluated_at TEXT NOT NULL,
        FOREIGN KEY (prediction_id) REFERENCES predictions(id) ON DELETE CASCADE,
        FOREIGN KEY (symbol) REFERENCES assets(symbol) ON DELETE CASCADE
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        email TEXT NOT NULL UNIQUE,
        full_name TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        preferred_currency TEXT NOT NULL DEFAULT 'INR',
        created_at TEXT NOT NULL,
        last_login_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS portfolio_holdings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        symbol TEXT NOT NULL,
        asset_name TEXT NOT NULL,
        asset_category TEXT NOT NULL,
        quantity REAL NOT NULL CHECK(quantity >= 0),
        avg_buy_price REAL NOT NULL CHECK(avg_buy_price >= 0),
        currency TEXT NOT NULL DEFAULT 'INR',
        realized_pnl REAL NOT NULL DEFAULT 0.0,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (symbol) REFERENCES assets(symbol) ON DELETE RESTRICT,
        UNIQUE(user_id, symbol)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        symbol TEXT NOT NULL,
        tx_type TEXT NOT NULL CHECK(tx_type IN ('BUY', 'SELL')),
        quantity REAL NOT NULL CHECK(quantity > 0),
        price_per_unit REAL NOT NULL CHECK(price_per_unit > 0),
        currency TEXT NOT NULL DEFAULT 'INR',
        tx_date TEXT NOT NULL,
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (symbol) REFERENCES assets(symbol) ON DELETE RESTRICT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS watchlists (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        symbol TEXT NOT NULL,
        added_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (symbol) REFERENCES assets(symbol) ON DELETE CASCADE,
        UNIQUE(user_id, symbol)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        symbol TEXT NOT NULL,
        condition_type TEXT NOT NULL CHECK(condition_type IN ('ABOVE', 'BELOW')),
        target_price REAL NOT NULL CHECK(target_price > 0),
        currency TEXT NOT NULL DEFAULT 'USD',
        is_active INTEGER NOT NULL DEFAULT 1,
        triggered_at TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (symbol) REFERENCES assets(symbol) ON DELETE CASCADE
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS export_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        export_type TEXT NOT NULL,
        export_format TEXT NOT NULL,
        assets_json TEXT NOT NULL DEFAULT '[]',
        date_range_label TEXT NOT NULL DEFAULT '',
        file_path TEXT NOT NULL,
        row_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
    );
    """,
]

DEFAULT_DATA_SOURCES = [
    (
        "Yahoo Finance (yfinance)",
        "Market Data",
        "https://finance.yahoo.com",
        "Delayed/EOD market data retrieved via yfinance for research & informational use; subject to Yahoo terms and rate limits.",
        0,
    ),
    (
        "CoinGecko Public API",
        "Cryptocurrency",
        "https://api.coingecko.com/api/v3",
        "Free public crypto market data API; subject to public rate limits.",
        0,
    ),
    (
        "World Bank Open Data API",
        "Economic Indicators",
        "https://api.worldbank.org/v2",
        "Official annual macroeconomic indicators published by the World Bank (CC BY 4.0).",
        0,
    ),
    (
        "GDELT Project DOC 2.0",
        "Global News & Events",
        "https://api.gdeltproject.org/api/v2/doc/doc",
        "Global Database of Events, Language, and Tone open news monitoring feed.",
        0,
    ),
    (
        "Public Institutional & Financial RSS",
        "Global News & Events",
        "https://news.google.com/rss",
        "Syndicated news headlines with source attribution and links to original publishers.",
        0,
    ),
]


def init_db(db_path: Optional[Path] = None) -> None:
    """Create all database tables and seed initial asset catalog & data sources."""
    with transaction(db_path) as conn:
        for stmt in SCHEMA_STATEMENTS:
            conn.execute(stmt)
    seed_catalog_and_sources(db_path)


def seed_catalog_and_sources(db_path: Optional[Path] = None) -> None:
    """Ensure curated assets and data source metadata exist in SQLite."""
    now = datetime.now(timezone.utc).isoformat()
    with transaction(db_path) as conn:
        for name, ptype, url, terms, req_key in DEFAULT_DATA_SOURCES:
            conn.execute(
                """
                INSERT INTO data_sources (name, provider_type, base_url, terms_notes, requires_api_key)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    provider_type = excluded.provider_type,
                    base_url = excluded.base_url,
                    terms_notes = excluded.terms_notes
                """,
                (name, ptype, url, terms, req_key),
            )

        for spec in ASSET_CATALOG:
            conn.execute(
                """
                INSERT INTO assets (
                    symbol, name, category, region, currency, exchange,
                    provider, provider_id, unit, description, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    name = excluded.name,
                    category = excluded.category,
                    region = excluded.region,
                    currency = excluded.currency,
                    exchange = excluded.exchange,
                    provider = excluded.provider,
                    provider_id = excluded.provider_id,
                    unit = excluded.unit,
                    description = excluded.description
                """,
                (
                    spec.symbol,
                    spec.name,
                    spec.category,
                    spec.region,
                    spec.currency,
                    spec.exchange,
                    spec.provider,
                    spec.provider_id,
                    spec.unit,
                    spec.description,
                    now,
                ),
            )
