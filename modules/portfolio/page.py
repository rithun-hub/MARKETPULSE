"""My Portfolio, Watchlist, and Price Alerts UI page."""

from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from database import repositories as repo
from modules import ui_components as ui
from modules.portfolio import auth, calculations as portfolio_calc
from services.market_data import market_service


def _render_auth_gate() -> None:
    st.info(
        "Registration is optional. Guest users have full access to Dashboard, Markets, Predictions, Global News, "
        "and public Market/Economic Exports. Sign in or create a free local account to save your personal holdings and watchlist."
    )
    tab_login, tab_register = st.tabs(["Sign In", "Create Account"])

    with tab_login:
        with st.form("login_form"):
            ident = st.text_input("Username or Email")
            pw = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign In", type="primary")
            if submitted:
                ok, msg, user = auth.authenticate_user(ident, pw)
                if ok and user:
                    st.session_state["auth_user"] = user
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    with tab_register:
        with st.form("register_form"):
            uname = st.text_input("Username", help="3–32 characters: letters, numbers, '.', '_', '-'")
            email = st.text_input("Email Address")
            fname = st.text_input("Full Name (Optional)")
            pref_curr = st.selectbox("Preferred Display Currency", ["INR", "USD"])
            pw1 = st.text_input("Password (min 8 characters)", type="password")
            pw2 = st.text_input("Confirm Password", type="password")
            reg_submitted = st.form_submit_button("Create Account", type="primary")
            if reg_submitted:
                if pw1 != pw2:
                    st.error("Passwords do not match.")
                else:
                    ok, msg, user = auth.register_user(uname, email, pw1, fname, pref_curr)
                    if ok and user:
                        st.session_state["auth_user"] = user
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)


def render() -> None:
    ui.render_page_header(
        "My Portfolio",
        "Track manually entered shares, cryptocurrencies, gold, and silver holdings alongside external market valuations.",
    )

    user = st.session_state.get("auth_user")
    if not user:
        _render_auth_gate()
        return

    user_id = int(user["id"])
    disp_curr = user.get("preferred_currency", "INR")

    # Refresh quotes for held & watchlisted symbols
    holdings_raw = portfolio_calc.list_holdings(user_id)
    watchlist_raw = portfolio_calc.get_watchlist_with_quotes(user_id)
    needed_syms = sorted(
        {h["symbol"] for h in holdings_raw}
        | {w["symbol"] for w in watchlist_raw}
        | {"USDINR=X"}
    )
    if needed_syms:
        market_service.refresh_dashboard_quotes(needed_syms)

    summary = portfolio_calc.compute_portfolio_summary(user_id, display_currency=disp_curr)

    st.caption(
        f"Portfolio figures combine your **manually entered transactions** with **externally sourced market prices** "
        f"(no brokerage account connection). Display currency: **{disp_curr}**"
        + (f" · USD/INR reference: {summary['usdinr_rate']:.2f}" if summary.get("usdinr_rate") else "")
    )
    if summary.get("has_unconverted_items"):
        st.warning("Some holdings could not be converted or valued because live market or FX prices are temporarily unavailable.")

    # Portfolio KPIs
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric("Invested Cost", ui.format_currency_price(summary["total_invested"], disp_curr))
    with k2:
        st.metric("Current Valuation", ui.format_currency_price(summary["total_current_value"], disp_curr))
    with k3:
        st.metric("Unrealized P&L", ui.format_currency_price(summary["total_unrealized_pnl"], disp_curr))
    with k4:
        st.metric("Realized P&L", ui.format_currency_price(summary["total_realized_pnl"], disp_curr))

    tab_hold, tab_tx, tab_wl, tab_alerts = st.tabs(
        ["Holdings & Valuation", "Record Transaction", "Watchlist", "Price Alerts"]
    )

    with tab_hold:
        holdings = summary["holdings"]
        if not holdings:
            st.info("You have no recorded holdings yet. Use the 'Record Transaction' tab to log your first purchase.")
        else:
            active_holdings = [h for h in holdings if h["quantity"] > 0 or abs(h["realized_pnl"]) > 0]
            h_df = pd.DataFrame(
                [
                    {
                        "Asset": h["asset_name"],
                        "Symbol": h["symbol"],
                        "Category": h["asset_category"],
                        "Quantity (User)": round(h["quantity"], 6),
                        "Avg Buy Price (User)": round(h["avg_buy_price"], 2),
                        "Currency": h["holding_currency"],
                        "Market Price (External)": round(h["market_price"], 2) if h["market_price"] is not None else None,
                        "Current Value": round(h["current_value"], 2) if h["current_value"] is not None else None,
                        "Unrealized P&L": round(h["unrealized_pnl"], 2) if h["unrealized_pnl"] is not None else None,
                        "Unrealized (%)": round(h["unrealized_pnl_pct"], 2) if h["unrealized_pnl_pct"] is not None else None,
                        "Realized P&L": round(h["realized_pnl"], 2),
                        "Price Status": h["market_data_status"],
                    }
                    for h in active_holdings
                ]
            )
            st.dataframe(h_df, hide_index=True, use_container_width=True)

            alloc_rows = [h for h in active_holdings if h["current_value"] and h["current_value"] > 0]
            if alloc_rows:
                fig = px.pie(
                    pd.DataFrame(alloc_rows),
                    names="asset_name",
                    values="current_value",
                    title="Current Holdings Allocation (in holding currency)",
                    hole=0.42,
                    template="plotly_white",
                )
                fig.update_layout(height=320, margin=dict(l=15, r=15, t=40, b=15))
                st.plotly_chart(fig, use_container_width=True)

    with tab_tx:
        assets = repo.list_assets()
        asset_opts = {f"{a['name']} ({a['symbol']}) [{a['currency']}]": a for a in assets}
        with st.form("add_tx_form"):
            c1, c2, c3 = st.columns(3)
            with c1:
                chosen = st.selectbox("Asset", list(asset_opts.keys()))
                chosen_asset = asset_opts[chosen]
                tx_type = st.selectbox("Transaction Type", ["BUY", "SELL"])
            with c2:
                qty = st.number_input("Quantity", min_value=0.0001, value=1.0, step=1.0, format="%.4f")
                price = st.number_input(
                    f"Price Per Unit ({chosen_asset['currency']})",
                    min_value=0.01,
                    value=float(chosen_asset["last_price"] or 100.0),
                    step=1.0,
                    format="%.2f",
                )
            with c3:
                tx_dt = st.date_input("Transaction Date", value=date.today())
                notes = st.text_input("Notes (Optional)", placeholder="e.g., Long-term holding")

            sub_tx = st.form_submit_button("Save Transaction", type="primary")
            if sub_tx:
                ok, msg = portfolio_calc.record_transaction(
                    user_id=user_id,
                    symbol=chosen_asset["symbol"],
                    tx_type=tx_type,
                    quantity=float(qty),
                    price_per_unit=float(price),
                    tx_date=tx_dt.isoformat(),
                    currency=chosen_asset["currency"],
                    notes=notes,
                )
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        st.markdown("**Transaction History**")
        tx_list = portfolio_calc.list_transactions(user_id)
        if not tx_list:
            st.caption("No transactions recorded yet.")
        else:
            tx_df = pd.DataFrame(tx_list)[
                ["id", "tx_date", "symbol", "asset_name", "tx_type", "quantity", "price_per_unit", "currency", "notes"]
            ]
            st.dataframe(tx_df, hide_index=True, use_container_width=True)

            del_col1, del_col2 = st.columns([2, 1])
            with del_col1:
                tx_to_del = st.selectbox(
                    "Remove a transaction (recalculates holdings)",
                    [f"#{t['id']} — {t['tx_date']} {t['tx_type']} {t['quantity']} {t['symbol']}" for t in tx_list],
                )
            with del_col2:
                st.write("")
                st.write("")
                if st.button("Delete Selected Transaction"):
                    tx_id = int(tx_to_del.split("—")[0].strip().lstrip("#"))
                    ok, msg = portfolio_calc.delete_transaction(user_id, tx_id)
                    if ok:
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    with tab_wl:
        all_assets = repo.list_assets()
        wl_map = {f"{a['name']} ({a['symbol']})": a["symbol"] for a in all_assets}
        w1, w2 = st.columns([3, 1])
        with w1:
            add_lbl = st.selectbox("Add asset to Watchlist", list(wl_map.keys()), key="wl_add_select")
        with w2:
            st.write("")
            st.write("")
            if st.button("Add to Watchlist", use_container_width=True):
                ok, msg = portfolio_calc.add_to_watchlist(user_id, wl_map[add_lbl])
                if ok:
                    st.success(msg)
                    st.rerun()

        wl_items = portfolio_calc.get_watchlist_with_quotes(user_id)
        if not wl_items:
            st.info("Your watchlist is currently empty.")
        else:
            cols = st.columns(3)
            for idx, item in enumerate(wl_items):
                with cols[idx % 3]:
                    ui.render_asset_card(item, key_prefix="wl_card", show_open_button=True)
                    if st.button("Remove", key=f"wl_rm_{item['symbol']}", use_container_width=True):
                        portfolio_calc.remove_from_watchlist(user_id, item["symbol"])
                        st.rerun()

    with tab_alerts:
        all_assets = repo.list_assets()
        al_map = {f"{a['name']} ({a['symbol']})": a for a in all_assets}
        with st.form("add_alert_form"):
            ac1, ac2, ac3 = st.columns(3)
            with ac1:
                al_lbl = st.selectbox("Asset", list(al_map.keys()))
                al_asset = al_map[al_lbl]
            with ac2:
                cond = st.selectbox("Condition", ["ABOVE", "BELOW"])
            with ac3:
                targ = st.number_input(
                    f"Target Price ({al_asset['currency']})",
                    min_value=0.01,
                    value=float(al_asset.get("last_price") or 100.0),
                    format="%.2f",
                )
            if st.form_submit_button("Save Alert", type="primary"):
                ok, msg = portfolio_calc.create_price_alert(user_id, al_asset["symbol"], cond, float(targ))
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        alerts = portfolio_calc.list_user_alerts(user_id)
        if alerts:
            for al in alerts:
                status_txt = "TRIGGERED" if al["condition_met"] else "Watching"
                c_a, c_b = st.columns([4, 1])
                with c_a:
                    lp = ui.format_currency_price(al.get("last_price"), al["currency"])
                    st.markdown(
                        f"**{al['asset_name']} ({al['symbol']})** — Alert when **{al['condition_type']} {al['currency']} {al['target_price']:,.2f}** "
                        f"| Latest: {lp} | Status: **{status_txt}**"
                    )
                with c_b:
                    if st.button("Delete", key=f"del_al_{al['id']}"):
                        portfolio_calc.delete_alert(user_id, int(al["id"]))
                        st.rerun()
        else:
            st.caption("No price alerts saved.")
