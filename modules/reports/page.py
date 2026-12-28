"""Reports & Data Export page supporting Excel, PDF, CSV, JSON, and bulk exports."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from database import repositories as repo
from modules import ui_components as ui
from services.exports import export_service


MIME_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
    "csv": "text/csv",
    "json": "application/json",
}


def render() -> None:
    ui.render_page_header(
        "Reports & Exports",
        "Export market data, personal portfolio valuations, validated forecasts, and macroeconomic datasets in Excel, PDF, CSV, or JSON.",
    )

    user = st.session_state.get("auth_user")
    all_assets = repo.list_assets()
    asset_label_to_sym = {f"{a['name']} ({a['symbol']})": a["symbol"] for a in all_assets}
    default_bulk_labels = [
        lbl for lbl, sym in asset_label_to_sym.items()
        if sym in ("RELIANCE.NS", "TCS.NS", "INFY.NS", "GC=F", "SI=F", "BTC-USD")
    ]

    st.markdown("### EXPORT DATA")
    with st.container():
        c1, c2 = st.columns(2)
        with c1:
            export_type = st.selectbox(
                "Information to Export",
                ["Market Data", "Portfolio Data", "Prediction Data", "Economic Data"],
            )
            date_range_label = st.selectbox(
                "Date Range (for Market Data)",
                ["1M", "6M", "1Y", "5Y", "MAX"],
                index=2,
                disabled=(export_type in ("Portfolio Data", "Economic Data")),
            )
        with c2:
            if export_type in ("Market Data", "Prediction Data"):
                selected_labels = st.multiselect(
                    "Select Asset(s) — supports Bulk Multi-Asset Export",
                    list(asset_label_to_sym.keys()),
                    default=default_bulk_labels or list(asset_label_to_sym.keys())[:3],
                )
                selected_symbols = [asset_label_to_sym[lbl] for lbl in selected_labels]
            else:
                selected_symbols = []
                if export_type == "Portfolio Data":
                    st.info("Exports your signed-in holdings, valuations, P&L, and transaction ledger.")
                else:
                    st.info("Exports World Bank macroeconomic indicators and country comparisons.")

            fmt_choice = st.radio(
                "Export Format",
                ["Excel (.xlsx)", "PDF (.pdf)", "CSV (.csv)", "JSON (.json)"],
                horizontal=True,
            )

    fmt_ext = fmt_choice.split("(")[1].rstrip(")").lstrip(".").lower()

    if st.button("EXPORT DATA", type="primary"):
        if export_type == "Market Data" and not selected_symbols:
            st.error("Please select at least one asset for Market Data export.")
        elif export_type == "Portfolio Data" and not user:
            st.error("Please sign in under My Portfolio to export your personal portfolio data.")
        else:
            with st.spinner(f"Generating {fmt_ext.upper()} export..."):
                try:
                    file_bytes, filename, file_path, row_count = export_service.generate_export(
                        export_type=export_type,
                        export_format=fmt_ext,
                        symbols=selected_symbols,
                        date_range_label=date_range_label,
                        user_id=user["id"] if user else None,
                        display_currency=user.get("preferred_currency", "INR") if user else "INR",
                    )
                    st.session_state["last_export"] = {
                        "bytes": file_bytes,
                        "filename": filename,
                        "mime": MIME_TYPES[fmt_ext],
                        "rows": row_count,
                        "path": str(file_path),
                    }
                    st.success(f"Export ready ({row_count} records): {filename}")
                except Exception as exc:
                    st.error(f"Export failed: {exc}")

    last_exp = st.session_state.get("last_export")
    if last_exp:
        st.download_button(
            label=f"Download {last_exp['filename']}",
            data=last_exp["bytes"],
            file_name=last_exp["filename"],
            mime=last_exp["mime"],
            type="primary",
        )

    st.divider()
    st.subheader("Recent Export History")
    hist = repo.list_export_history(limit=15)
    if hist:
        h_df = pd.DataFrame(
            [
                {
                    "Created (UTC)": ui.format_timestamp_short(r["created_at"]),
                    "Type": r["export_type"],
                    "Format": r["export_format"],
                    "Assets": ", ".join(r["assets"]) if r["assets"] else "All / N/A",
                    "Range": r["date_range_label"],
                    "Rows": r["row_count"],
                }
                for r in hist
            ]
        )
        st.dataframe(h_df, hide_index=True, use_container_width=True)
    else:
        st.caption("No exports generated yet.")
