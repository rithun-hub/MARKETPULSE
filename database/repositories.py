"""Repository functions for reading and persisting MARKETPULSE records."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from database.connection import get_connection, transaction


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def update_data_source_status(
    source_name: str,
    status: str,
    error_message: str = "",
    db_path: Optional[Path] = None,
) -> None:
    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE data_sources
            SET status = ?, last_checked_at = ?, last_error = ?
            WHERE name = ?
            """,
            (status, utc_now_iso(), error_message[:500] if error_message else "", source_name),
        )


def list_data_sources(db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT * FROM data_sources ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def upsert_asset(asset: Dict[str, Any], db_path: Optional[Path] = None) -> None:
    now = utc_now_iso()
    existing = get_asset(asset["symbol"], db_path=db_path) or {}
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO assets (
                symbol, name, category, region, currency, exchange,
                provider, provider_id, unit, description,
                last_price, previous_close, daily_change, pct_change, volume,
                data_status, data_source_name, last_updated, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                name = excluded.name,
                category = excluded.category,
                region = excluded.region,
                currency = excluded.currency,
                exchange = excluded.exchange,
                last_price = COALESCE(excluded.last_price, assets.last_price),
                previous_close = COALESCE(excluded.previous_close, assets.previous_close),
                daily_change = COALESCE(excluded.daily_change, assets.daily_change),
                pct_change = COALESCE(excluded.pct_change, assets.pct_change),
                volume = COALESCE(excluded.volume, assets.volume),
                data_status = excluded.data_status,
                data_source_name = COALESCE(excluded.data_source_name, assets.data_source_name),
                last_updated = COALESCE(excluded.last_updated, assets.last_updated)
            """,
            (
                asset["symbol"],
                asset.get("name") or existing.get("name") or asset["symbol"],
                asset.get("category") or existing.get("category") or "Other",
                asset.get("region") or existing.get("region") or "Global",
                asset.get("currency") or existing.get("currency") or "USD",
                asset.get("exchange") or existing.get("exchange") or "Market",
                asset.get("provider") or existing.get("provider") or "yfinance",
                asset.get("provider_id") or existing.get("provider_id") or asset["symbol"],
                asset.get("unit") or existing.get("unit") or "unit",
                asset.get("description") if asset.get("description") is not None else existing.get("description", ""),
                asset.get("last_price"),
                asset.get("previous_close"),
                asset.get("daily_change"),
                asset.get("pct_change"),
                asset.get("volume"),
                asset.get("data_status", existing.get("data_status", "UNAVAILABLE")),
                asset.get("data_source_name"),
                asset.get("last_updated"),
                existing.get("created_at") or now,
            ),
        )


def get_asset(symbol: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM assets WHERE symbol = ?", (symbol,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_assets(
    category: Optional[str] = None,
    query: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        sql = "SELECT * FROM assets WHERE 1=1"
        params: List[Any] = []
        if category:
            sql += " AND category = ?"
            params.append(category)
        if query:
            like = f"%{query.strip()}%"
            sql += " AND (symbol LIKE ? OR name LIKE ? OR category LIKE ?)"
            params.extend([like, like, like])
        sql += " ORDER BY name ASC"
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def save_historical_prices(
    symbol: str,
    df: pd.DataFrame,
    interval: str = "1d",
    data_source: str = "Yahoo Finance (yfinance)",
    db_path: Optional[Path] = None,
) -> int:
    """Persist OHLCV DataFrame rows into SQLite historical_prices."""
    if df is None or df.empty:
        return 0
    now = utc_now_iso()
    rows_to_insert = []
    for idx, row in df.iterrows():
        dt_str = str(idx.isoformat() if hasattr(idx, "isoformat") else idx)
        close_val = row.get("Close")
        if close_val is None or pd.isna(close_val):
            continue
        rows_to_insert.append(
            (
                symbol,
                interval,
                dt_str,
                None if pd.isna(row.get("Open")) else float(row.get("Open")),
                None if pd.isna(row.get("High")) else float(row.get("High")),
                None if pd.isna(row.get("Low")) else float(row.get("Low")),
                float(close_val),
                None if pd.isna(row.get("Volume")) else float(row.get("Volume")),
                data_source,
                now,
            )
        )
    if not rows_to_insert:
        return 0
    with transaction(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO historical_prices (
                symbol, interval, price_date, open, high, low, close, volume, data_source, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, interval, price_date) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                data_source = excluded.data_source,
                fetched_at = excluded.fetched_at
            """,
            rows_to_insert,
        )
    return len(rows_to_insert)


def get_historical_prices(
    symbol: str,
    interval: str = "1d",
    limit: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> pd.DataFrame:
    conn = get_connection(db_path)
    try:
        sql = """
            SELECT price_date, open, high, low, close, volume, data_source, fetched_at
            FROM historical_prices
            WHERE symbol = ? AND interval = ?
            ORDER BY price_date ASC
        """
        rows = conn.execute(sql, (symbol, interval)).fetchall()
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame([dict(r) for r in rows])
        df = df.rename(
            columns={
                "price_date": "Date",
                "open": "Open",
                "high": "High",
                "low": "Low",
                "close": "Close",
                "volume": "Volume",
            }
        )
        df["Date"] = pd.to_datetime(df["Date"], errors="coerce", utc=True).dt.tz_localize(None)
        df = df.dropna(subset=["Date", "Close"]).sort_values("Date").set_index("Date")
        if limit is not None and limit > 0:
            df = df.tail(limit)
        return df
    finally:
        conn.close()


def get_latest_history_fetch_time(symbol: str, interval: str = "1d", db_path: Optional[Path] = None) -> Optional[str]:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT MAX(fetched_at) AS latest FROM historical_prices WHERE symbol = ? AND interval = ?",
            (symbol, interval),
        ).fetchone()
        return row["latest"] if row and row["latest"] else None
    finally:
        conn.close()


def save_economic_indicators(records: List[Dict[str, Any]], db_path: Optional[Path] = None) -> int:
    if not records:
        return 0
    now = utc_now_iso()
    rows = [
        (
            r["country_code"],
            r["country_name"],
            r["indicator_code"],
            r["indicator_name"],
            int(r["year"]),
            None if r.get("value") is None else float(r["value"]),
            r.get("unit", "%"),
            r.get("source_name", "World Bank Open Data"),
            now,
        )
        for r in records
    ]
    with transaction(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO economic_indicators (
                country_code, country_name, indicator_code, indicator_name,
                year, value, unit, source_name, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(country_code, indicator_code, year) DO UPDATE SET
                value = excluded.value,
                source_name = excluded.source_name,
                fetched_at = excluded.fetched_at
            """,
            rows,
        )
    return len(rows)


def get_economic_indicators(
    indicator_code: Optional[str] = None,
    country_codes: Optional[List[str]] = None,
    db_path: Optional[Path] = None,
) -> pd.DataFrame:
    conn = get_connection(db_path)
    try:
        sql = "SELECT * FROM economic_indicators WHERE 1=1"
        params: List[Any] = []
        if indicator_code:
            sql += " AND indicator_code = ?"
            params.append(indicator_code)
        if country_codes:
            placeholders = ",".join("?" for _ in country_codes)
            sql += f" AND country_code IN ({placeholders})"
            params.extend(country_codes)
        sql += " ORDER BY year ASC, country_name ASC"
        rows = conn.execute(sql, params).fetchall()
        return pd.DataFrame([dict(r) for r in rows]) if rows else pd.DataFrame()
    finally:
        conn.close()


def save_news_items(items: List[Dict[str, Any]], db_path: Optional[Path] = None) -> int:
    if not items:
        return 0
    now = utc_now_iso()
    rows = [
        (
            it["headline"],
            it.get("summary", ""),
            it.get("category", "Economic Development"),
            it.get("region", "Global"),
            it.get("published_at", now),
            it.get("source_name", "External Feed"),
            it["source_url"],
            json.dumps(it.get("related_assets", [])),
            it.get("sentiment_hint", "Neutral"),
            now,
        )
        for it in items
        if it.get("source_url") and it.get("headline")
    ]
    if not rows:
        return 0
    with transaction(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO news (
                headline, summary, category, region, published_at,
                source_name, source_url, related_assets_json, sentiment_hint, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_url) DO UPDATE SET
                headline = excluded.headline,
                summary = excluded.summary,
                category = excluded.category,
                region = excluded.region,
                related_assets_json = excluded.related_assets_json,
                sentiment_hint = excluded.sentiment_hint,
                fetched_at = excluded.fetched_at
            """,
            rows,
        )
    return len(rows)


def list_news_items(
    category: Optional[str] = None,
    region: Optional[str] = None,
    asset_symbol: Optional[str] = None,
    limit: int = 40,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        sql = "SELECT * FROM news WHERE 1=1"
        params: List[Any] = []
        if category and category != "All":
            sql += " AND category = ?"
            params.append(category)
        if region and region != "All":
            sql += " AND region = ?"
            params.append(region)
        if asset_symbol:
            sql += " AND related_assets_json LIKE ?"
            params.append(f'%"{asset_symbol}"%')
        sql += " ORDER BY published_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["related_assets"] = json.loads(d.get("related_assets_json") or "[]")
            result.append(d)
        return result
    finally:
        conn.close()


def save_global_events(events: List[Dict[str, Any]], db_path: Optional[Path] = None) -> int:
    if not events:
        return 0
    now = utc_now_iso()
    rows = [
        (
            ev["title"],
            ev["category"],
            ev.get("region", "Global"),
            ev["event_date"],
            ev["summary"],
            json.dumps(ev.get("affected_assets", [])),
            json.dumps(ev.get("transmission_notes", [])),
            ev.get("source_name", "GDELT / Institutional Feed"),
            ev.get("source_url", ""),
            now,
        )
        for ev in events
    ]
    with transaction(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO global_events (
                title, category, region, event_date, summary,
                affected_assets_json, transmission_notes_json,
                source_name, source_url, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(title, event_date) DO UPDATE SET
                summary = excluded.summary,
                affected_assets_json = excluded.affected_assets_json,
                transmission_notes_json = excluded.transmission_notes_json,
                fetched_at = excluded.fetched_at
            """,
            rows,
        )
    return len(rows)


def list_global_events(limit: int = 25, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM global_events ORDER BY event_date DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["affected_assets"] = json.loads(d.get("affected_assets_json") or "[]")
            d["transmission_notes"] = json.loads(d.get("transmission_notes_json") or "[]")
            out.append(d)
        return out
    finally:
        conn.close()


def save_prediction(pred: Dict[str, Any], db_path: Optional[Path] = None) -> int:
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO predictions (
                symbol, horizon_label, horizon_days, reference_price, predicted_price,
                lower_bound, upper_bound, expected_direction, selected_model,
                validation_mae, validation_rmse, validation_mape, directional_accuracy,
                interval_coverage, reasons_json, model_comparison_json, feature_summary_json,
                data_points_used, target_date, generated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pred["symbol"],
                pred["horizon_label"],
                int(pred["horizon_days"]),
                float(pred["reference_price"]),
                float(pred["predicted_price"]),
                float(pred["lower_bound"]),
                float(pred["upper_bound"]),
                pred["expected_direction"],
                pred["selected_model"],
                pred.get("validation_mae"),
                pred.get("validation_rmse"),
                pred.get("validation_mape"),
                pred.get("directional_accuracy"),
                pred.get("interval_coverage"),
                json.dumps(pred.get("reasons", [])),
                json.dumps(pred.get("model_comparison", [])),
                json.dumps(pred.get("feature_summary", {})),
                int(pred["data_points_used"]),
                pred["target_date"],
                pred.get("generated_at", utc_now_iso()),
            ),
        )
        return int(cur.lastrowid)


def list_predictions(
    symbol: Optional[str] = None,
    limit: int = 30,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        sql = "SELECT * FROM predictions WHERE 1=1"
        params: List[Any] = []
        if symbol:
            sql += " AND symbol = ?"
            params.append(symbol)
        sql += " ORDER BY generated_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["reasons"] = json.loads(d.get("reasons_json") or "[]")
            d["model_comparison"] = json.loads(d.get("model_comparison_json") or "[]")
            d["feature_summary"] = json.loads(d.get("feature_summary_json") or "{}")
            out.append(d)
        return out
    finally:
        conn.close()


def save_prediction_result(result: Dict[str, Any], db_path: Optional[Path] = None) -> None:
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO prediction_results (
                prediction_id, symbol, target_date, predicted_price, actual_price,
                absolute_error, percentage_error, direction_correct, within_interval, evaluated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(prediction_id) DO UPDATE SET
                actual_price = excluded.actual_price,
                absolute_error = excluded.absolute_error,
                percentage_error = excluded.percentage_error,
                direction_correct = excluded.direction_correct,
                within_interval = excluded.within_interval,
                evaluated_at = excluded.evaluated_at
            """,
            (
                int(result["prediction_id"]),
                result["symbol"],
                result["target_date"],
                float(result["predicted_price"]),
                result.get("actual_price"),
                result.get("absolute_error"),
                result.get("percentage_error"),
                result.get("direction_correct"),
                result.get("within_interval"),
                result.get("evaluated_at", utc_now_iso()),
            ),
        )


def list_prediction_results(symbol: Optional[str] = None, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        sql = """
            SELECT pr.*, p.horizon_label, p.reference_price, p.lower_bound, p.upper_bound,
                   p.expected_direction, p.selected_model, p.generated_at
            FROM prediction_results pr
            JOIN predictions p ON p.id = pr.prediction_id
            WHERE 1=1
        """
        params: List[Any] = []
        if symbol:
            sql += " AND pr.symbol = ?"
            params.append(symbol)
        sql += " ORDER BY pr.evaluated_at DESC"
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def log_export(
    export_type: str,
    export_format: str,
    assets: List[str],
    date_range_label: str,
    file_path: str,
    row_count: int,
    user_id: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> int:
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO export_history (
                user_id, export_type, export_format, assets_json,
                date_range_label, file_path, row_count, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                export_type,
                export_format,
                json.dumps(assets),
                date_range_label,
                file_path,
                row_count,
                utc_now_iso(),
            ),
        )
        return int(cur.lastrowid)


def list_export_history(limit: int = 20, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM export_history ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["assets"] = json.loads(d.get("assets_json") or "[]")
            out.append(d)
        return out
    finally:
        conn.close()
