"""Price Prediction page with walk-forward model validation and transparent explanations."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.catalog import TROY_OUNCE_TO_GRAMS
from database import repositories as repo
from modules import ui_components as ui
from services.forecasting import forecast_service
from services.market_data import market_service


def render() -> None:
    ui.render_page_header(
        "Price Prediction",
        "Statistical and machine-learning price forecasts evaluated with chronological walk-forward validation.",
    )

    assets = repo.list_assets()
    if not assets:
        st.warning("Asset catalog is empty.")
        return

    symbols = [a["symbol"] for a in assets]
    preselected = st.session_state.get("prediction_symbol")
    default_sym = preselected if preselected in symbols else ("GC=F" if "GC=F" in symbols else symbols[0])

    col_asset, col_horizon, col_btn = st.columns([2.5, 1.8, 1.2])
    with col_asset:
        label_map = {f"{a['name']} ({a['symbol']})": a["symbol"] for a in assets}
        labels = list(label_map.keys())
        chosen_label = st.selectbox("Select Asset", labels, index=symbols.index(default_sym))
        symbol = label_map[chosen_label]
        st.session_state["prediction_symbol"] = symbol
    with col_horizon:
        horizon_options = list(forecast_service.FORECAST_HORIZONS.keys())
        horizon_label = st.selectbox("Forecast Period", horizon_options, index=1)
    with col_btn:
        st.write("")
        st.write("")
        run_clicked = st.button("Generate Forecast", type="primary", use_container_width=True)

    cache_key = f"last_forecast_{symbol}_{horizon_label}"
    if run_clicked or cache_key not in st.session_state:
        with st.spinner("Training & walk-forward validating forecasting models..."):
            # Ensure context series (USDINR, Gold, Oil) are warmed up if absent
            for ctx_sym in ("USDINR=X", "GC=F", "CL=F"):
                if repo.get_historical_prices(ctx_sym, interval="1d").empty:
                    market_service.get_asset_history(ctx_sym, interval="1d")
            result = forecast_service.generate_asset_forecast(symbol, horizon_label=horizon_label, save_to_db=True)
            st.session_state[cache_key] = result

    res = st.session_state[cache_key]
    asset = repo.get_asset(symbol) or {"name": symbol, "currency": "USD"}
    curr = asset.get("currency", "USD")

    if not res.get("eligible"):
        st.warning(res.get("reason", "Forecast could not be generated for this asset."))
        return

    ref_p = res["reference_price"]
    est_p = res["predicted_price"]
    low_p = res["lower_bound"]
    high_p = res["upper_bound"]
    pct_chg = res["predicted_change_pct"]

    # Main Beginner-Friendly Forecast Card
    st.markdown(f"### {asset['name']} ({symbol})")
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.metric("Current Reference Price", ui.format_currency_price(ref_p, curr), f"As of {res['reference_date']}")
    with m2:
        st.metric("Expected Direction", res["expected_direction"], f"{pct_chg:+.2f}% est.")
    with m3:
        st.metric("Estimated Future Price", ui.format_currency_price(est_p, curr), f"Period: {res['horizon_label']}")
    with m4:
        range_str = f"{ui.format_currency_price(low_p, curr)} – {ui.format_currency_price(high_p, curr)}"
        st.metric("Estimated Range", range_str, f"Target: {res['target_date']}")

    # Derived INR breakdown for Gold / Silver
    if symbol in ("GC=F", "SI=F"):
        fx = repo.get_asset("USDINR=X")
        if fx and fx.get("last_price"):
            usdinr = float(fx["last_price"])
            factor = (usdinr / TROY_OUNCE_TO_GRAMS) * (10.0 if symbol == "GC=F" else 1000.0)
            unit_lbl = "10g" if symbol == "GC=F" else "kg"
            st.info(
                f"**Derived India Reference ({unit_lbl} at USD/INR {usdinr:.2f}):** "
                f"Reference ₹{ref_p * factor:,.0f} → Estimated ₹{est_p * factor:,.0f} "
                f"(Range: ₹{low_p * factor:,.0f} – ₹{high_p * factor:,.0f}; excludes import duty & GST)."
            )

    # Reasons & Honest Uncertainty Box
    r_col, u_col = st.columns([1.4, 1])
    with r_col:
        st.markdown("**Why the system generated this forecast**")
        reasons_html = "".join(f"<li>{r}</li>" for r in res.get("reasons", []))
        st.markdown(
            f'<div class="mp-section-box"><ul style="margin:0; padding-left:1.2rem;">{reasons_html}</ul></div>',
            unsafe_allow_html=True,
        )
    with u_col:
        st.markdown("**Uncertainty & Validation Summary**")
        st.markdown(
            '<div class="mp-section-box">'
            f'<div><b>Selected Model:</b> {res["selected_model"]}</div>'
            f'<div><b>Walk-Forward RMSE:</b> {res["validation_rmse"]:,.4f} {curr}</div>'
            f'<div><b>Walk-Forward MAE:</b> {res["validation_mae"]:,.4f} {curr} ({res["validation_mape"]:.2f}% MAPE)</div>'
            f'<div><b>Out-of-Sample Directional Hit Rate:</b> {res["directional_accuracy"]:.1f}%</div>'
            f'<div><b>Empirical Interval Coverage:</b> {res["interval_coverage"]:.1f}%</div>'
            '<div class="mp-meta" style="margin-top:0.45rem;">'
            'Forecasts are statistical estimates with inherent uncertainty—never guaranteed outcomes.'
            '</div></div>',
            unsafe_allow_html=True,
        )

    # Forecast Chart
    hist_df, _, _ = market_service.get_asset_history(symbol, interval="1d")
    if not hist_df.empty:
        recent_hist = hist_df.tail(60)
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=recent_hist.index,
                y=recent_hist["Close"],
                mode="lines",
                name="Historical Close (Actual)",
                line=dict(color="#1D4ED8", width=2.2),
            )
        )
        last_dt = recent_hist.index[-1]
        target_dt = pd.to_datetime(res["target_date"])
        fig.add_trace(
            go.Scatter(
                x=[last_dt, target_dt],
                y=[ref_p, est_p],
                mode="lines+markers",
                name="Estimated Forecast",
                line=dict(color="#0F243E", width=2.2, dash="dash"),
                marker=dict(size=7),
            )
        )
        fig.add_trace(
            go.Scatter(
                x=[last_dt, target_dt, target_dt, last_dt],
                y=[ref_p, high_p, low_p, ref_p],
                fill="toself",
                fillcolor="rgba(29, 78, 216, 0.12)",
                line=dict(color="rgba(255,255,255,0)"),
                name="Estimated Prediction Range",
            )
        )
        fig.update_layout(
            title=f"{asset['name']} — Actual Recent Prices vs. {res['horizon_label']} Estimate",
            template="plotly_white",
            paper_bgcolor="#FFFFFF",
            plot_bgcolor="#FFFFFF",
            height=370,
            margin=dict(l=20, r=20, t=45, b=20),
            yaxis=dict(title=curr, gridcolor="#E2E8F0"),
            xaxis=dict(gridcolor="#F1F5F9"),
            legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0),
        )
        st.plotly_chart(fig, use_container_width=True)

    # Expandable Detailed Validation & Verification Section
    with st.expander("Detailed Model Comparison, Backtest & Verification"):
        st.markdown("**Chronological Walk-Forward Model Comparison (Out-of-Sample)**")
        comp_df = pd.DataFrame(res.get("model_comparison", []))
        if not comp_df.empty:
            st.dataframe(comp_df, hide_index=True, use_container_width=True)

        bt = pd.DataFrame(res.get("backtest_series", []))
        if not bt.empty:
            st.markdown(f"**Walk-Forward Backtest Folds ({res['selected_model']})**")
            bt_fig = go.Figure()
            bt_fig.add_trace(go.Scatter(x=bt["target_date"], y=bt["actual_price"], mode="lines+markers", name="Actual Close", line=dict(color="#1D4ED8")))
            bt_fig.add_trace(go.Scatter(x=bt["target_date"], y=bt["predicted_price"], mode="lines+markers", name="Out-of-Sample Predicted", line=dict(color="#B45309", dash="dot")))
            bt_fig.update_layout(template="plotly_white", height=290, margin=dict(l=15, r=15, t=25, b=20), yaxis_title=curr)
            st.plotly_chart(bt_fig, use_container_width=True)

        st.markdown("**Stored Forecast Verification Against Realized Prices**")
        if st.button("Verify Past Forecasts Now"):
            cnt = forecast_service.verify_past_predictions(symbol=symbol)
            st.success(f"Evaluated {cnt} matured forecast(s) against actual market closes.")

        verified_rows = repo.list_prediction_results(symbol=symbol)
        if verified_rows:
            v_df = pd.DataFrame(verified_rows)[
                ["target_date", "horizon_label", "selected_model", "predicted_price", "actual_price", "absolute_error", "percentage_error", "within_interval"]
            ]
            st.dataframe(v_df, hide_index=True, use_container_width=True)
        else:
            st.caption("No matured forecasts have reached their target date for this asset yet.")
