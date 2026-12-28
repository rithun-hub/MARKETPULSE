"""Market Dashboard homepage module."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.catalog import ASSET_CATALOG
from modules import ui_components as ui
from services.market_data import market_service
from services.news_data import news_service


def _render_category_grid(quotes: dict, category_list: list[str], key_prefix: str, derived_metals: dict | None = None) -> None:
    specs = [a for a in ASSET_CATALOG if a.category in category_list and a.featured_dashboard]
    if not specs:
        st.info("No assets configured in this category.")
        return

    cols = st.columns(3)
    for idx, spec in enumerate(specs):
        asset = quotes.get(spec.symbol, {
            "symbol": spec.symbol,
            "name": spec.name,
            "currency": spec.currency,
            "data_status": "UNAVAILABLE",
        })
        extra = ""
        if derived_metals and spec.symbol == "GC=F" and "GOLD_INR" in derived_metals:
            g = derived_metals["GOLD_INR"]
            extra = f"India ref (derived): ₹{g['inr_per_10g']:,.0f} / 10g (₹{g['inr_per_g']:,.0f}/g)"
        elif derived_metals and spec.symbol == "SI=F" and "SILVER_INR" in derived_metals:
            s = derived_metals["SILVER_INR"]
            extra = f"India ref (derived): ₹{s['inr_per_kg']:,.0f} / kg (₹{s['inr_per_g']:,.1f}/g)"

        with cols[idx % 3]:
            ui.render_asset_card(asset, key_prefix=key_prefix, extra_subline=extra)


def render() -> None:
    ui.render_page_header(
        "Market Dashboard",
        "Clear overview of Indian markets, global equities, precious metals, cryptocurrencies, and macro headlines.",
    )

    top_left, top_right = st.columns([4, 1])
    with top_left:
        st.caption(
            "Market prices reflect the latest available delayed/end-of-day data from external providers. "
            "Unavailable feeds are explicitly marked and never replaced with fabricated prices."
        )
    with top_right:
        force_refresh = st.button("Refresh Markets", use_container_width=True)

    with st.spinner("Loading latest market overview..."):
        featured_symbols = [a.symbol for a in ASSET_CATALOG if a.featured_dashboard]
        # Ensure USDINR and BZ=F are included for derived INR metals and macro context
        for extra_sym in ("USDINR=X", "BZ=F"):
            if extra_sym not in featured_symbols:
                featured_symbols.append(extra_sym)
        quotes = market_service.refresh_dashboard_quotes(featured_symbols, force=force_refresh)

    derived_metals = market_service.get_derived_indian_metal_rates(quotes)

    # Top Overview Highlights: Indian & Global Market Pulse
    st.subheader("Market Pulse Overview")
    ov_cols = st.columns(5)
    overview_specs = [
        ("^NSEI", "NIFTY 50 (India)"),
        ("^BSESN", "SENSEX (India)"),
        ("^GSPC", "S&P 500 (US)"),
        ("GC=F", "Gold (COMEX)"),
        ("USDINR=X", "USD / INR"),
    ]
    for col, (sym, label) in zip(ov_cols, overview_specs):
        q = quotes.get(sym, {})
        price = q.get("last_price")
        pct = q.get("pct_change")
        curr = q.get("currency", "USD")
        with col:
            val_str = ui.format_currency_price(price, curr) if price is not None else "Unavailable"
            delta_str = f"{pct:+.2f}%" if pct is not None else None
            st.metric(label=label, value=val_str, delta=delta_str)

    # Categorized Market Sections
    tab_india, tab_global, tab_metals, tab_crypto, tab_other = st.tabs(
        ["Indian Markets", "Global Markets", "Precious Metals", "Cryptocurrency", "Other Markets"]
    )

    with tab_india:
        st.caption("Indian benchmark indices and major NSE-listed equities.")
        _render_category_grid(quotes, ["Indian Index", "Indian Stock"], "dash_in")

    with tab_global:
        st.caption("Major global indices and international large-cap equities.")
        _render_category_grid(quotes, ["Global Index", "Global Stock"], "dash_gl")

    with tab_metals:
        st.caption(
            "Precious metal benchmark futures in USD/troy oz. Derived India reference rates use COMEX × USD/INR "
            "and exclude local import duties and GST."
        )
        _render_category_grid(quotes, ["Precious Metal"], "dash_pm", derived_metals=derived_metals)

    with tab_crypto:
        st.caption("Major cryptocurrencies priced in USD via Yahoo Finance / CoinGecko.")
        _render_category_grid(quotes, ["Cryptocurrency"], "dash_cr")

    with tab_other:
        st.caption("Foreign exchange pairs and energy commodities.")
        _render_category_grid(quotes, ["Forex", "Commodity"], "dash_ot")

    st.divider()

    # Interactive Benchmark Comparison Chart + Major Movements
    chart_col, movers_col = st.columns([3, 2])
    with chart_col:
        st.subheader("3-Month Normalized Benchmark Trend (Base = 100)")
        bench_symbols = [
            ("^NSEI", "NIFTY 50", "#1D4ED8"),
            ("^GSPC", "S&P 500", "#0F243E"),
            ("GC=F", "Gold", "#B45309"),
            ("BTC-USD", "Bitcoin", "#047857"),
        ]
        fig = go.Figure()
        plotted = 0
        for sym, label, color in bench_symbols:
            hist_df, _, _ = market_service.get_asset_history(sym, interval="1d")
            if not hist_df.empty:
                recent = market_service.slice_history_for_range(hist_df, "6M").tail(65)
                if len(recent) >= 2:
                    base = float(recent.iloc[0]["Close"])
                    if base > 0:
                        norm = (recent["Close"] / base) * 100.0
                        fig.add_trace(
                            go.Scatter(
                                x=recent.index,
                                y=norm,
                                mode="lines",
                                name=label,
                                line=dict(color=color, width=2),
                            )
                        )
                        plotted += 1
        if plotted > 0:
            fig.update_layout(
                template="plotly_white",
                paper_bgcolor="#FFFFFF",
                plot_bgcolor="#FFFFFF",
                height=340,
                margin=dict(l=15, r=15, t=20, b=20),
                yaxis=dict(title="Indexed (Start = 100)", gridcolor="#E2E8F0"),
                xaxis=dict(gridcolor="#F1F5F9"),
                legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0),
                hovermode="x unified",
            )
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("Benchmark comparison chart is currently unavailable because historical feeds could not be reached.")

    with movers_col:
        st.subheader("Major Daily Movements")
        valid_rows = [
            {
                "Asset": q.get("name", sym),
                "Symbol": sym,
                "Price": ui.format_currency_price(q.get("last_price"), q.get("currency", "USD")),
                "Change (%)": round(float(q["pct_change"]), 2),
            }
            for sym, q in quotes.items()
            if q.get("last_price") is not None and q.get("pct_change") is not None and q.get("data_status") != "UNAVAILABLE"
        ]
        if valid_rows:
            movers_df = pd.DataFrame(valid_rows).sort_values("Change (%)", ascending=False)
            gainers = movers_df.head(4)
            losers = movers_df.tail(4).sort_values("Change (%)", ascending=True)
            st.markdown("**Top Gainers**")
            st.dataframe(gainers, hide_index=True, use_container_width=True)
            st.markdown("**Top Decliners**")
            st.dataframe(losers, hide_index=True, use_container_width=True)
        else:
            st.info("No live daily movement data available.")

    st.divider()

    # Important Financial Headlines
    head_left, head_right = st.columns([4, 1])
    with head_left:
        st.subheader("Important Financial Headlines")
    with head_right:
        if st.button("View All News", use_container_width=True):
            st.session_state["active_nav"] = "Global News"
            st.rerun()

    news_items, news_status, _ = news_service.refresh_news_and_events()
    if news_items:
        st.caption(f"Source status: {news_status}")
        for item in news_items[:5]:
            pub = ui.format_timestamp_short(item.get("published_at"))
            st.markdown(
                f'<div class="mp-section-box" style="padding:0.75rem 1rem; margin-bottom:0.55rem;">'
                f'<div style="font-weight:600; color:#0F243E;">{item["headline"]}</div>'
                f'<div class="mp-meta">{item["category"]} · {item["region"]} · {item["source_name"]} · {pub}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
    else:
        st.info("Financial headlines are currently unavailable from external feeds.")
