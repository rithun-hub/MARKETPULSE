"""Portfolio transaction ledger, weighted-average cost basis, P&L, watchlist, and alerts."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from database import repositories as repo
from database.connection import get_connection, transaction


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def recompute_user_holdings(user_id: int, db_path: Optional[Path] = None) -> None:
    """
    Rebuild portfolio_holdings from the chronological transaction ledger for a user.
    Ensures average buy price, net quantity, and realized P&L are always exact.
    """
    conn = get_connection(db_path)
    try:
        tx_rows = conn.execute(
            """
            SELECT t.*, a.name AS asset_name, a.category AS asset_category
            FROM transactions t
            JOIN assets a ON a.symbol = t.symbol
            WHERE t.user_id = ?
            ORDER BY t.tx_date ASC, t.id ASC
            """,
            (int(user_id),),
        ).fetchall()
    finally:
        conn.close()

    ledger: Dict[str, Dict[str, Any]] = {}
    for row in tx_rows:
        sym = row["symbol"]
        entry = ledger.setdefault(
            sym,
            {
                "symbol": sym,
                "asset_name": row["asset_name"],
                "asset_category": row["asset_category"],
                "quantity": 0.0,
                "avg_buy_price": 0.0,
                "currency": row["currency"],
                "realized_pnl": 0.0,
            },
        )
        qty = float(row["quantity"])
        price = float(row["price_per_unit"])
        if row["tx_type"] == "BUY":
            total_cost = entry["quantity"] * entry["avg_buy_price"] + qty * price
            new_qty = entry["quantity"] + qty
            entry["avg_buy_price"] = (total_cost / new_qty) if new_qty > 0 else 0.0
            entry["quantity"] = new_qty
            entry["currency"] = row["currency"]
        elif row["tx_type"] == "SELL":
            sell_qty = min(qty, entry["quantity"])
            entry["realized_pnl"] += (price - entry["avg_buy_price"]) * sell_qty
            entry["quantity"] = max(0.0, entry["quantity"] - sell_qty)
            if entry["quantity"] <= 1e-10:
                entry["quantity"] = 0.0
                entry["avg_buy_price"] = 0.0

    now = _now_iso()
    with transaction(db_path) as conn:
        conn.execute("DELETE FROM portfolio_holdings WHERE user_id = ?", (int(user_id),))
        for item in ledger.values():
            conn.execute(
                """
                INSERT INTO portfolio_holdings (
                    user_id, symbol, asset_name, asset_category,
                    quantity, avg_buy_price, currency, realized_pnl, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_id),
                    item["symbol"],
                    item["asset_name"],
                    item["asset_category"],
                    round(item["quantity"], 8),
                    round(item["avg_buy_price"], 6),
                    item["currency"],
                    round(item["realized_pnl"], 4),
                    now,
                ),
            )


def record_transaction(
    user_id: int,
    symbol: str,
    tx_type: str,
    quantity: float,
    price_per_unit: float,
    tx_date: str,
    currency: Optional[str] = None,
    notes: str = "",
    db_path: Optional[Path] = None,
) -> Tuple[bool, str]:
    """Validate and record a user-entered BUY or SELL transaction."""
    tx_kind = (tx_type or "").strip().upper()
    if tx_kind not in ("BUY", "SELL"):
        return False, "Transaction type must be BUY or SELL."
    if quantity <= 0:
        return False, "Quantity must be greater than zero."
    if price_per_unit <= 0:
        return False, "Price per unit must be greater than zero."

    asset = repo.get_asset(symbol, db_path=db_path)
    if not asset:
        return False, f"Unknown asset symbol: {symbol}."

    tx_currency = (currency or asset.get("currency") or "INR").upper()

    if tx_kind == "SELL":
        holdings = list_holdings(user_id, db_path=db_path)
        current_qty = next((h["quantity"] for h in holdings if h["symbol"] == symbol), 0.0)
        if quantity > current_qty + 1e-9:
            return False, f"Cannot sell {quantity:.4f} units of {symbol}; current holding is {current_qty:.4f}."

    now = _now_iso()
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO transactions (
                user_id, symbol, tx_type, quantity, price_per_unit,
                currency, tx_date, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(user_id),
                symbol,
                tx_kind,
                float(quantity),
                float(price_per_unit),
                tx_currency,
                tx_date,
                notes.strip(),
                now,
            ),
        )

    recompute_user_holdings(user_id, db_path=db_path)
    return True, f"Recorded {tx_kind} of {quantity:g} {symbol} at {tx_currency} {price_per_unit:,.2f}."


def delete_transaction(user_id: int, tx_id: int, db_path: Optional[Path] = None) -> Tuple[bool, str]:
    with transaction(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM transactions WHERE id = ? AND user_id = ?",
            (int(tx_id), int(user_id)),
        )
        if cur.rowcount == 0:
            return False, "Transaction not found."
    recompute_user_holdings(user_id, db_path=db_path)
    return True, "Transaction removed and holdings recalculated."


def list_holdings(user_id: int, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM portfolio_holdings WHERE user_id = ? ORDER BY asset_name ASC",
            (int(user_id),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_transactions(user_id: int, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT t.*, a.name AS asset_name, a.category AS asset_category
            FROM transactions t
            JOIN assets a ON a.symbol = t.symbol
            WHERE t.user_id = ?
            ORDER BY t.tx_date DESC, t.id DESC
            """,
            (int(user_id),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def compute_portfolio_summary(
    user_id: int,
    display_currency: str = "INR",
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Value user holdings using externally sourced latest market prices.
    Distinguishes user-entered cost basis from external market prices.
    """
    holdings = list_holdings(user_id, db_path=db_path)
    assets_map = {a["symbol"]: a for a in repo.list_assets(db_path=db_path)}
    fx_asset = assets_map.get("USDINR=X")
    usdinr_rate = float(fx_asset["last_price"]) if fx_asset and fx_asset.get("last_price") else None

    def _convert(amount: float, from_curr: str, to_curr: str) -> Optional[float]:
        if from_curr == to_curr:
            return amount
        if usdinr_rate is None or usdinr_rate <= 0:
            return None
        if from_curr == "USD" and to_curr == "INR":
            return amount * usdinr_rate
        if from_curr == "INR" and to_curr == "USD":
            return amount / usdinr_rate
        return None

    enriched: List[Dict[str, Any]] = []
    total_invested = 0.0
    total_current_value = 0.0
    total_unrealized = 0.0
    total_realized = 0.0
    has_unconverted = False

    for h in holdings:
        sym = h["symbol"]
        qty = float(h["quantity"])
        avg_buy = float(h["avg_buy_price"])
        cost_curr = h["currency"]
        realized = float(h["realized_pnl"])
        asset = assets_map.get(sym, {})
        mkt_price = asset.get("last_price")
        mkt_curr = asset.get("currency", cost_curr)

        # Convert market price into holding's transaction currency for per-holding P&L
        mkt_price_in_cost_curr = _convert(float(mkt_price), mkt_curr, cost_curr) if mkt_price is not None else None
        invested = qty * avg_buy
        current_val = (qty * mkt_price_in_cost_curr) if (mkt_price_in_cost_curr is not None and qty > 0) else (0.0 if qty == 0 else None)
        unrealized = (current_val - invested) if current_val is not None else None
        unrealized_pct = ((unrealized / invested) * 100.0) if (unrealized is not None and invested > 0) else None

        # Aggregate into display currency
        inv_disp = _convert(invested, cost_curr, display_currency)
        val_disp = _convert(current_val, cost_curr, display_currency) if current_val is not None else None
        unr_disp = _convert(unrealized, cost_curr, display_currency) if unrealized is not None else None
        real_disp = _convert(realized, cost_curr, display_currency)

        if inv_disp is not None:
            total_invested += inv_disp
        else:
            has_unconverted = True
        if val_disp is not None:
            total_current_value += val_disp
        elif qty > 0:
            has_unconverted = True
        if unr_disp is not None:
            total_unrealized += unr_disp
        if real_disp is not None:
            total_realized += real_disp

        enriched.append(
            {
                "symbol": sym,
                "asset_name": h["asset_name"],
                "asset_category": h["asset_category"],
                "quantity": qty,
                "avg_buy_price": avg_buy,
                "holding_currency": cost_curr,
                "invested_cost": invested,
                "market_price": mkt_price_in_cost_curr,
                "market_price_raw": mkt_price,
                "market_currency_raw": mkt_curr,
                "market_data_status": asset.get("data_status", "UNAVAILABLE"),
                "market_last_updated": asset.get("last_updated"),
                "current_value": current_val,
                "unrealized_pnl": unrealized,
                "unrealized_pnl_pct": unrealized_pct,
                "realized_pnl": realized,
            }
        )

    return {
        "display_currency": display_currency,
        "usdinr_rate": usdinr_rate,
        "has_unconverted_items": has_unconverted,
        "total_invested": total_invested,
        "total_current_value": total_current_value,
        "total_unrealized_pnl": total_unrealized,
        "total_realized_pnl": total_realized,
        "total_pnl": total_unrealized + total_realized,
        "holdings": enriched,
    }


def add_to_watchlist(user_id: int, symbol: str, db_path: Optional[Path] = None) -> Tuple[bool, str]:
    asset = repo.get_asset(symbol, db_path=db_path)
    if not asset:
        return False, f"Asset {symbol} not found."
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO watchlists (user_id, symbol, added_at)
            VALUES (?, ?, ?)
            """,
            (int(user_id), symbol, _now_iso()),
        )
    return True, f"Added {asset['name']} to your watchlist."


def remove_from_watchlist(user_id: int, symbol: str, db_path: Optional[Path] = None) -> None:
    with transaction(db_path) as conn:
        conn.execute(
            "DELETE FROM watchlists WHERE user_id = ? AND symbol = ?",
            (int(user_id), symbol),
        )


def get_watchlist_with_quotes(user_id: int, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT a.*, w.added_at
            FROM watchlists w
            JOIN assets a ON a.symbol = w.symbol
            WHERE w.user_id = ?
            ORDER BY w.added_at DESC
            """,
            (int(user_id),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def create_price_alert(
    user_id: int,
    symbol: str,
    condition_type: str,
    target_price: float,
    db_path: Optional[Path] = None,
) -> Tuple[bool, str]:
    cond = condition_type.upper()
    if cond not in ("ABOVE", "BELOW"):
        return False, "Condition must be ABOVE or BELOW."
    if target_price <= 0:
        return False, "Target price must be positive."
    asset = repo.get_asset(symbol, db_path=db_path)
    if not asset:
        return False, f"Asset {symbol} not found."
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO alerts (user_id, symbol, condition_type, target_price, currency, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (int(user_id), symbol, cond, float(target_price), asset["currency"], _now_iso()),
        )
    return True, f"Alert saved for {asset['name']} ({cond} {asset['currency']} {target_price:,.2f})."


def list_user_alerts(user_id: int, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT al.*, a.name AS asset_name, a.last_price
            FROM alerts al
            JOIN assets a ON a.symbol = al.symbol
            WHERE al.user_id = ?
            ORDER BY al.created_at DESC
            """,
            (int(user_id),),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            lp = d.get("last_price")
            triggered_now = False
            if lp is not None:
                if d["condition_type"] == "ABOVE" and float(lp) >= float(d["target_price"]):
                    triggered_now = True
                elif d["condition_type"] == "BELOW" and float(lp) <= float(d["target_price"]):
                    triggered_now = True
            d["condition_met"] = triggered_now
            out.append(d)
        return out
    finally:
        conn.close()


def delete_alert(user_id: int, alert_id: int, db_path: Optional[Path] = None) -> None:
    with transaction(db_path) as conn:
        conn.execute("DELETE FROM alerts WHERE id = ? AND user_id = ?", (int(alert_id), int(user_id)))
