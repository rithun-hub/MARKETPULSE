"""Shared traditional financial UI components, formatting helpers, and Plotly charts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st


CUSTOM_CSS = """
<style>
    .stApp {
        background-color: #FFFFFF;
        color: #0F243E;
    }
    section[data-testid="stSidebar"] {
        background-color: #F8FAFC;
        border-right: 1px solid #E2E8F0;
    }
    .mp-header {
        border-bottom: 1px solid #E2E8F0;
        padding-bottom: 0.75rem;
        margin-bottom: 1.25rem;
    }
    .mp-title {
        color: #0F243E;
        font-size: 1.65rem;
        font-weight: 700;
        margin: 0;
        letter-spacing: -0.01em;
    }
    .mp-subtitle {
        color: #475569;
        font-size: 0.94rem;
        margin-top: 0.2rem;
    }
    .mp-card {
        background-color: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        padding: 0.95rem 1.05rem;
        margin-bottom: 0.75rem;
    }
    .mp-section-box {
        background-color: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        padding: 1rem 1.15rem;
        margin-bottom: 1rem;
    }
    .mp-card-title {
        font-size: 0.92rem;
        font-weight: 600;
        color: #334E68;
        margin-bottom: 0.25rem;
    }
    .mp-card-symbol {
        font-size: 0.78rem;
        color: #64748B;
        font-weight: 500;
    }
    .mp-card-price {
        font-size: 1.32rem;
        font-weight: 700;
        color: #0F243E;
        margin: 0.25rem 0;
    }
    .mp-pos {
        color: #15803D;
        font-weight: 600;
        font-size: 0.88rem;
    }
    .mp-neg {
        color: #B91C1C;
        font-weight: 600;
        font-size: 0.88rem;
    }
    .mp-neutral {
        color: #475569;
        font-weight: 600;
        font-size: 0.88rem;
    }
    .mp-badge {
        display: inline-block;
        padding: 2px 7px;
        font-size: 0.72rem;
        font-weight: 600;
        border-radius: 4px;
        background-color: #EFF6FF;
        color: #1D4ED8;
        border: 1px solid #BFDBFE;
        margin-top: 0.35rem;
    }
    .mp-badge-warn {
        display: inline-block;
        padding: 2px 7px;
        font-size: 0.72rem;
        font-weight: 600;
        border-radius: 4px;
        background-color: #FEF2F2;
        color: #991B1B;
        border: 1px solid #FECACA;
        margin-top: 0.35rem;
    }
    .mp-meta {
        font-size: 0.74rem;
        color: #64748B;
        margin-top: 0.35rem;
    }
    div.stButton > button {
        border-radius: 6px;
        font-weight: 600;
    }
</style>
"""


def inject_base_styles() -> None:
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def render_page_header(title: str, subtitle: str) -> None:
    st.markdown(
        f"""
        <div class="mp-header">
            <div class="mp-title">{title}</div>
            <div class="mp-subtitle">{subtitle}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def format_currency_price(value: Optional[float], currency: str = "USD") -> str:
    if value is None or pd.isna(value):
        return "Unavailable"
    prefix = "₹" if currency == "INR" else ("$" if currency == "USD" else f"{currency} ")
    if abs(value) >= 1000:
        return f"{prefix}{value:,.2f}"
    if abs(value) >= 10:
        return f"{prefix}{value:,.2f}"
    return f"{prefix}{value:,.4f}"


def format_timestamp_short(ts: Optional[str]) -> str:
    if not ts:
        return "Not yet updated"
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        return str(ts)[:19]


def status_label_and_class(status: Optional[str]) -> tuple[str, str]:
    st_code = (status or "UNAVAILABLE").upper()
    if st_code == "DELAYED":
        return "Delayed Market Data", "mp-badge"
    if st_code == "CACHED":
        return "Cached Market Data", "mp-badge"
    if st_code == "HISTORICAL":
        return "Historical EOD", "mp-badge"
    return "Unavailable", "mp-badge-warn"


def render_asset_card(
    asset: Dict[str, Any],
    key_prefix: str = "card",
    extra_subline: str = "",
    show_open_button: bool = True,
) -> None:
    name = asset.get("name", asset.get("symbol", "Asset"))
    symbol = asset.get("symbol", "")
    currency = asset.get("currency", "USD")
    price = asset.get("last_price")
    d_chg = asset.get("daily_change")
    pct = asset.get("pct_change")
    status = asset.get("data_status", "UNAVAILABLE")
    badge_text, badge_cls = status_label_and_class(status)
    updated = format_timestamp_short(asset.get("last_updated"))

    if price is None or status == "UNAVAILABLE":
        price_str = "Unavailable"
        chg_html = '<div class="mp-neutral">Price data currently unavailable</div>'
    else:
        price_str = format_currency_price(float(price), currency)
        if d_chg is not None and pct is not None:
            arrow = "▲" if pct > 0 else ("▼" if pct < 0 else "■")
            cls = "mp-pos" if pct > 0 else ("mp-neg" if pct < 0 else "mp-neutral")
            sign = "+" if d_chg > 0 else ""
            chg_html = f'<div class="{cls}">{arrow} {sign}{d_chg:,.2f} ({sign}{pct:.2f}%)</div>'
        else:
            chg_html = '<div class="mp-neutral">Daily change unavailable</div>'

    subline_html = f'<div class="mp-meta">{extra_subline}</div>' if extra_subline else ""
    card_html = (
        '<div class="mp-card">'
        f'<div class="mp-card-title">{name} <span class="mp-card-symbol">({symbol})</span></div>'
        f'<div class="mp-card-price">{price_str}</div>'
        f'{chg_html}'
        f'{subline_html}'
        f'<span class="{badge_cls}">{badge_text}</span>'
        f'<div class="mp-meta">Updated: {updated}</div>'
        '</div>'
    )
    st.markdown(card_html, unsafe_allow_html=True)
    if show_open_button:
        if st.button("View Asset", key=f"{key_prefix}_{symbol}", use_container_width=True):
            st.session_state["selected_symbol"] = symbol
            st.session_state["active_nav"] = "Markets"
            st.rerun()


def build_price_line_chart(
    df: pd.DataFrame,
    title: str,
    currency: str,
    show_moving_averages: bool = False,
) -> go.Figure:
    fig = go.Figure()
    if df is None or df.empty:
        fig.update_layout(title=f"{title} — No data available", template="plotly_white", height=360)
        return fig

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["Close"],
            mode="lines",
            name="Close Price",
            line=dict(color="#1D4ED8", width=2.2),
            fill="tozeroy",
            fillcolor="rgba(29, 78, 216, 0.06)",
        )
    )

    if show_moving_averages and len(df) >= 20:
        sma20 = df["Close"].rolling(20).mean()
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=sma20,
                mode="lines",
                name="20-Day Average",
                line=dict(color="#0F243E", width=1.3, dash="dot"),
            )
        )
    if show_moving_averages and len(df) >= 50:
        sma50 = df["Close"].rolling(50).mean()
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=sma50,
                mode="lines",
                name="50-Day Average",
                line=dict(color="#64748B", width=1.3, dash="dash"),
            )
        )

    fig.update_layout(
        title=dict(text=title, font=dict(color="#0F243E", size=15)),
        template="plotly_white",
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        height=390,
        margin=dict(l=20, r=20, t=48, b=25),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1),
        yaxis=dict(title=currency, gridcolor="#E2E8F0", zeroline=False),
        xaxis=dict(gridcolor="#F1F5F9", showgrid=True),
    )
    return fig
