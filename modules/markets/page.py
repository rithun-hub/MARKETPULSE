"""Search & Explore Markets page with dynamic chart ranges and beginner-friendly analysis."""

from __future__ import annotations

import streamlit as st

from config.catalog import ASSET_CATALOG, TROY_OUNCE_TO_GRAMS
from database import repositories as repo
from modules import ui_components as ui
from modules.portfolio import calculations as portfolio_calc
from services.market_data import market_service


def render() -> None:
    ui.render_page_header(
        "Search & Explore Markets",
        "Search Indian & global stocks, indices, gold, silver, cryptocurrencies, forex, and commodities.",
    )

    # Search & Category Filters
    s_col1, s_col2 = st.columns([3, 1.5])
    with s_col1:
        query = st.text_input(
            "Search asset by name or symbol",
            placeholder="Try: Reliance, TCS, Infosys, Apple, NVIDIA, Gold, Silver, Bitcoin...",
            key="markets_search_query",
        )
    with s_col2:
        categories = ["All Categories"] + sorted({a.category for a in ASSET_CATALOG})
        selected_cat = st.selectbox("Filter by category", categories, key="markets_cat_filter")

    matches = market_service.search_assets(query, allow_remote_lookup=bool(query.strip()))
    if selected_cat != "All Categories":
        matches = [m for m in matches if m.get("category") == selected_cat]

    if not matches:
        st.warning("No matching assets found. Try searching by full name (e.g., Reliance) or Yahoo ticker (e.g., TATAMOTORS.NS).")
        return

    # Keep session_state selected_symbol synchronized
    match_symbols = [m["symbol"] for m in matches]
    current_sym = st.session_state.get("selected_symbol")
    if current_sym not in match_symbols:
        current_sym = match_symbols[0]
        st.session_state["selected_symbol"] = current_sym

    options_map = {f"{m['name']} ({m['symbol']}) — {m['category']}": m["symbol"] for m in matches}
    labels = list(options_map.keys())
    default_idx = match_symbols.index(current_sym)

    chosen_label = st.selectbox("Select an asset to inspect", labels, index=default_idx)
    symbol = options_map[chosen_label]
    st.session_state["selected_symbol"] = symbol

    asset = repo.get_asset(symbol) or next(m for m in matches if m["symbol"] == symbol)

    with st.spinner(f"Loading historical data for {asset['name']}..."):
        daily_df, data_source, err = market_service.get_asset_history(symbol, interval="1d")
        # Attempt 1D intraday only when asset supports intraday
        intraday_df, _, _ = market_service.get_asset_history(symbol, interval="15m")

    # Refresh asset row after history sync
    asset = repo.get_asset(symbol) or asset
    perf = market_service.compute_asset_performance(daily_df)

    # Asset Header & Quick Actions
    h_left, h_right = st.columns([3, 1.4])
    with h_left:
        st.markdown(f"### {asset['name']} (`{symbol}`)")
        st.caption(
            f"{asset['category']} · Exchange: {asset['exchange']} · Region: {asset['region']} · "
            f"Currency: {asset['currency']} · Source: {data_source}"
        )
        if asset.get("description"):
            st.write(asset["description"])

    with h_right:
        if st.button("Predict Future Price", type="primary", use_container_width=True):
            st.session_state["prediction_symbol"] = symbol
            st.session_state["active_nav"] = "Predictions"
            st.rerun()

        user = st.session_state.get("auth_user")
        if user:
            wl = portfolio_calc.get_watchlist_with_quotes(user["id"])
            in_wl = any(w["symbol"] == symbol for w in wl)
            if in_wl:
                if st.button("Remove from Watchlist", use_container_width=True):
                    portfolio_calc.remove_from_watchlist(user["id"], symbol)
                    st.success("Removed from watchlist.")
                    st.rerun()
            else:
                if st.button("Add to Watchlist", use_container_width=True):
                    ok, msg = portfolio_calc.add_to_watchlist(user["id"], symbol)
                    if ok:
                        st.success(msg)
                        st.rerun()
        else:
            st.caption("Sign in under My Portfolio to add to your Watchlist.")

    if err and daily_df.empty:
        st.error(f"Market data for {asset['name']} is currently unavailable: {err}")
        return

    # KPI Row
    k1, k2, k3, k4, k5 = st.columns(5)
    curr = asset.get("currency", "USD")
    latest_price = perf.get("latest_close") or asset.get("last_price")
    with k1:
        st.metric(
            "Latest Price",
            ui.format_currency_price(latest_price, curr),
            f"{perf['daily_pct']:+.2f}% (1D)" if perf.get("daily_pct") is not None else None,
        )
    with k2:
        w = perf.get("weekly_pct")
        st.metric("1-Week Return", f"{w:+.2f}%" if w is not None else "N/A")
    with k3:
        m = perf.get("monthly_pct")
        st.metric("1-Month Return", f"{m:+.2f}%" if m is not None else "N/A")
    with k4:
        y = perf.get("yearly_pct")
        st.metric("1-Year Return", f"{y:+.2f}%" if y is not None else "N/A")
    with k5:
        vol = asset.get("volume")
        vol_str = f"{vol:,.0f}" if vol is not None and vol > 0 else "N/A"
        st.metric("Latest Volume", vol_str)

    # Derived INR Conversion Note for Precious Metals
    if symbol in ("GC=F", "SI=F") and latest_price:
        fx = repo.get_asset("USDINR=X")
        if fx and fx.get("last_price"):
            inr_g = (float(latest_price) / TROY_OUNCE_TO_GRAMS) * float(fx["last_price"])
            if symbol == "GC=F":
                st.info(
                    f"**Derived India Gold Benchmark:** ₹{inr_g * 10:,.0f} per 10g (₹{inr_g:,.0f}/g) "
                    f"based on COMEX Gold × USD/INR ({float(fx['last_price']):.2f}), excluding import duty and GST."
                )
            else:
                st.info(
                    f"**Derived India Silver Benchmark:** ₹{inr_g * 1000:,.0f} per kg (₹{inr_g:,.1f}/g) "
                    f"based on COMEX Silver × USD/INR ({float(fx['last_price']):.2f}), excluding import duty and GST."
                )

    # Historical Price Chart (strictly supported ranges only)
    supported_ranges = market_service.get_supported_chart_ranges(daily_df, intraday_df)
    if not supported_ranges:
        st.warning("Insufficient historical observations to plot a price chart.")
    else:
        c_left, c_right = st.columns([3, 1])
        with c_left:
            default_rng = "1Y" if "1Y" in supported_ranges else supported_ranges[-1]
            selected_range = st.radio(
                "Chart Time Range",
                supported_ranges,
                index=supported_ranges.index(default_rng),
                horizontal=True,
            )
        with c_right:
            show_ma = st.checkbox("Show 20D & 50D Averages", value=True, disabled=(selected_range == "1D"))

        sliced = market_service.slice_history_for_range(daily_df, selected_range, intraday_df=intraday_df)
        fig = ui.build_price_line_chart(
            sliced,
            title=f"{asset['name']} ({symbol}) — {selected_range} Historical Price",
            currency=curr,
            show_moving_averages=show_ma and selected_range != "1D",
        )
        st.plotly_chart(fig, use_container_width=True)

    # Simple Beginner-Friendly Analysis
    st.subheader("Simple Market Summary")
    st.markdown(
        f"""
        <div class="mp-section-box">
            {market_service.build_beginner_analysis(asset, perf)}
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Related News
    st.subheader("Related Financial News")
    related_news = repo.list_news_items(asset_symbol=symbol, limit=5)
    if related_news:
        for item in related_news:
            st.markdown(
                f"- **{item['headline']}** — *{item['source_name']}* ({ui.format_timestamp_short(item['published_at'])}) "
                f"[Read source]({item['source_url']})"
            )
    else:
        st.caption("No directly tagged recent news items stored for this asset yet. Visit Global News to refresh feeds.")

    # Optional Detailed Technical & Statistical Analysis
    with st.expander("Detailed Analysis & Recent Price Table (Optional)"):
        d1, d2, d3, d4 = st.columns(4)
        with d1:
            st.metric("52-Week High", ui.format_currency_price(perf.get("high_52w"), curr) if perf.get("high_52w") else "N/A")
        with d2:
            st.metric("52-Week Low", ui.format_currency_price(perf.get("low_52w"), curr) if perf.get("low_52w") else "N/A")
        with d3:
            av = perf.get("annualized_volatility_pct")
            st.metric("Annualized Volatility", f"{av:.2f}%" if av is not None else "N/A")
        with d4:
            dd = perf.get("max_drawdown_1y_pct")
            st.metric("1-Year Max Drawdown", f"{dd:.2f}%" if dd is not None else "N/A")

        d5, d6, d7 = st.columns(3)
        with d5:
            st.metric("20-Day SMA", ui.format_currency_price(perf.get("sma_20"), curr) if perf.get("sma_20") else "N/A")
        with d6:
            st.metric("50-Day SMA", ui.format_currency_price(perf.get("sma_50"), curr) if perf.get("sma_50") else "N/A")
        with d7:
            rsi = perf.get("rsi_14")
            st.metric("14-Day RSI", f"{rsi:.1f}" if rsi is not None else "N/A")

        if not daily_df.empty:
            st.markdown("**Recent Historical Observations**")
            recent_tbl = daily_df.tail(15).sort_index(ascending=False).reset_index()
            recent_tbl["Date"] = recent_tbl["Date"].dt.strftime("%Y-%m-%d")
            st.dataframe(recent_tbl[["Date", "Open", "High", "Low", "Close", "Volume"]], hide_index=True, use_container_width=True)
