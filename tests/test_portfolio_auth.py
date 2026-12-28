"""Tests for authentication, portfolio ledger calculations, watchlists, and alerts."""

from __future__ import annotations

from database import repositories as repo
from modules.portfolio import auth, calculations as portfolio_calc


def test_user_registration_and_authentication(temp_db):
    ok, msg, user = auth.register_user(
        username="investor_one",
        email="investor@example.com",
        password="StrongPassword123",
        full_name="Asha Rao",
        preferred_currency="INR",
        db_path=temp_db,
    )
    assert ok is True
    assert user is not None
    assert user["username"] == "investor_one"

    # Duplicate registration fails
    ok_dup, _, _ = auth.register_user(
        username="investor_one",
        email="other@example.com",
        password="StrongPassword123",
        db_path=temp_db,
    )
    assert ok_dup is False

    # Wrong password rejected
    ok_bad, _, _ = auth.authenticate_user("investor_one", "WrongPass999", db_path=temp_db)
    assert ok_bad is False

    # Login by email succeeds
    ok_good, _, logged_in = auth.authenticate_user("investor@example.com", "StrongPassword123", db_path=temp_db)
    assert ok_good is True
    assert logged_in["id"] == user["id"]

    # Password change
    ok_pw, _ = auth.change_user_password(user["id"], "StrongPassword123", "NewPassword456", db_path=temp_db)
    assert ok_pw is True
    ok_new, _, _ = auth.authenticate_user("investor_one", "NewPassword456", db_path=temp_db)
    assert ok_new is True


def test_portfolio_cost_basis_realized_and_unrealized_pnl(temp_db):
    _, _, user = auth.register_user("trader1", "t1@example.com", "Password1234", db_path=temp_db)
    uid = user["id"]

    # Seed market prices in DB
    repo.upsert_asset({"symbol": "RELIANCE.NS", "last_price": 1500.0, "data_status": "DELAYED"}, db_path=temp_db)
    repo.upsert_asset({"symbol": "USDINR=X", "last_price": 85.0, "data_status": "DELAYED"}, db_path=temp_db)

    ok1, _ = portfolio_calc.record_transaction(uid, "RELIANCE.NS", "BUY", 10, 1200.0, "2026-01-10", "INR", db_path=temp_db)
    ok2, _ = portfolio_calc.record_transaction(uid, "RELIANCE.NS", "BUY", 10, 1400.0, "2026-02-10", "INR", db_path=temp_db)
    assert ok1 and ok2

    # Average buy price should be 1300.0 across 20 shares; sell 5 at 1500.0 -> realized P&L = (1500-1300)*5 = 1000
    ok3, _ = portfolio_calc.record_transaction(uid, "RELIANCE.NS", "SELL", 5, 1500.0, "2026-03-10", "INR", db_path=temp_db)
    assert ok3

    # Selling more than held (15) must fail
    ok_over, _ = portfolio_calc.record_transaction(uid, "RELIANCE.NS", "SELL", 20, 1500.0, "2026-03-15", "INR", db_path=temp_db)
    assert ok_over is False

    summary = portfolio_calc.compute_portfolio_summary(uid, display_currency="INR", db_path=temp_db)
    assert round(summary["total_invested"], 2) == 15 * 1300.0
    assert round(summary["total_current_value"], 2) == 15 * 1500.0
    assert round(summary["total_unrealized_pnl"], 2) == 15 * 200.0
    assert round(summary["total_realized_pnl"], 2) == 1000.0


def test_watchlist_and_price_alerts(temp_db):
    _, _, user = auth.register_user("watcher", "w@example.com", "Password1234", db_path=temp_db)
    uid = user["id"]
    repo.upsert_asset({"symbol": "TCS.NS", "last_price": 4100.0, "data_status": "DELAYED"}, db_path=temp_db)

    ok_w, _ = portfolio_calc.add_to_watchlist(uid, "TCS.NS", db_path=temp_db)
    assert ok_w is True
    wl = portfolio_calc.get_watchlist_with_quotes(uid, db_path=temp_db)
    assert len(wl) == 1 and wl[0]["symbol"] == "TCS.NS"

    ok_a, _ = portfolio_calc.create_price_alert(uid, "TCS.NS", "ABOVE", 4000.0, db_path=temp_db)
    assert ok_a is True
    alerts = portfolio_calc.list_user_alerts(uid, db_path=temp_db)
    assert len(alerts) == 1 and alerts[0]["condition_met"] is True
