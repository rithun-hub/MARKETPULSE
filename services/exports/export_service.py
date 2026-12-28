"""Multi-format export service (Excel .xlsx, PDF .pdf, CSV .csv, JSON .json) for MARKETPULSE."""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from config.settings import settings
from database import repositories as repo
from modules.portfolio import calculations as portfolio_calc
from services.economic_data import macro_service
from services.market_data import market_service


DISCLAIMER_TEXT = (
    "Disclaimer: MARKETPULSE provides historical market data, macroeconomic statistics, and statistical/machine-learning "
    "estimates for informational and educational research only. Past performance and model backtests do not guarantee "
    "future results. Historical actual values are strictly distinguished from estimated future forecasts."
)


def _sanitize_sheet_title(title: str) -> str:
    invalid = set(r"[]:*?/\\")
    cleaned = "".join(ch for ch in title if ch not in invalid).strip()
    return (cleaned or "Sheet")[:31]


def _write_df_to_openpyxl_sheet(ws, df: pd.DataFrame, title: str, subtitle: str = "") -> None:
    ws.title = _sanitize_sheet_title(title)
    navy_fill = PatternFill(start_color="0F243E", end_color="0F243E", fill_type="solid")
    sub_fill = PatternFill(start_color="EEF2F6", end_color="EEF2F6", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    title_font = Font(color="0F243E", bold=True, size=13)
    sub_font = Font(color="334E68", italic=True, size=9)

    ws["A1"] = title
    ws["A1"].font = title_font
    row_offset = 2
    if subtitle:
        ws["A2"] = subtitle
        ws["A2"].font = sub_font
        ws["A2"].fill = sub_fill
        row_offset = 4
    else:
        row_offset = 3

    if df.empty:
        ws.cell(row=row_offset, column=1, value="No records available for the selected parameters.")
        return

    headers = list(df.columns)
    for col_idx, col_name in enumerate(headers, start=1):
        cell = ws.cell(row=row_offset, column=col_idx, value=str(col_name))
        cell.font = header_font
        cell.fill = navy_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, (_, row) in enumerate(df.iterrows(), start=row_offset + 1):
        for c_idx, col_name in enumerate(headers, start=1):
            val = row[col_name]
            if pd.isna(val):
                cell_val = None
            elif isinstance(val, (pd.Timestamp, datetime)):
                cell_val = val.strftime("%Y-%m-%d %H:%M:%S") if (val.hour or val.minute) else val.strftime("%Y-%m-%d")
            elif isinstance(val, (int, float)):
                cell_val = float(val)
            else:
                cell_val = str(val)
            c = ws.cell(row=r_idx, column=c_idx, value=cell_val)
            if isinstance(cell_val, float):
                c.number_format = "#,##0.0000" if abs(cell_val) < 10 else "#,##0.00"

    for col_idx, col_name in enumerate(headers, start=1):
        max_len = max([len(str(col_name))] + [len(str(v)) for v in df[col_name].head(50).tolist()])
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 12), 42)


def _render_chart_png(df: pd.DataFrame, title: str, currency: str) -> Optional[io.BytesIO]:
    if df.empty or "Close" not in df.columns:
        return None
    fig, ax = plt.subplots(figsize=(6.8, 2.7), dpi=140)
    ax.plot(df.index, df["Close"], color="#1D4ED8", linewidth=1.6, label="Historical Close (Actual)")
    ax.set_title(title, fontsize=10, fontweight="bold", color="#0F243E")
    ax.set_ylabel(currency, fontsize=8, color="#334E68")
    ax.grid(True, linestyle="--", alpha=0.35, color="#CBD5E1")
    ax.tick_params(axis="both", labelsize=8, colors="#334E68")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.autofmt_xdate()
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=140)
    plt.close(fig)
    buf.seek(0)
    return buf


def _build_pdf_bytes(
    report_title: str,
    selected_assets_label: str,
    date_range_label: str,
    summary_rows: List[List[str]],
    data_sections: List[Tuple[str, pd.DataFrame]],
    chart_buffers: List[Tuple[str, io.BytesIO]],
    sources_note: str,
) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "MPTitle",
        parent=styles["Heading1"],
        fontSize=16,
        textColor=colors.HexColor("#0F243E"),
        spaceAfter=6,
    )
    h2_style = ParagraphStyle(
        "MPH2",
        parent=styles["Heading2"],
        fontSize=11.5,
        textColor=colors.HexColor("#1D4ED8"),
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "MPBody",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#1E293B"),
        leading=13,
    )
    disclaimer_style = ParagraphStyle(
        "MPDisc",
        parent=styles["Normal"],
        fontSize=7.8,
        textColor=colors.HexColor("#475569"),
        leading=10.5,
    )

    elements: List[Any] = [
        Paragraph(f"MARKETPULSE — {report_title}", title_style),
        Paragraph(
            f"Generated (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} | "
            f"Scope: {selected_assets_label} | Range: {date_range_label}",
            body_style,
        ),
        Spacer(1, 10),
    ]

    if summary_rows:
        elements.append(Paragraph("Executive Financial Summary", h2_style))
        tbl = Table(summary_rows, repeatRows=1)
        tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F243E")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        elements.append(tbl)
        elements.append(Spacer(1, 10))

    for chart_title, png_buf in chart_buffers:
        elements.append(Paragraph(chart_title, h2_style))
        elements.append(RLImage(png_buf, width=6.6 * inch, height=2.5 * inch))
        elements.append(Spacer(1, 8))

    for sec_title, df in data_sections:
        elements.append(Paragraph(sec_title, h2_style))
        if df.empty:
            elements.append(Paragraph("No records available.", body_style))
            continue
        trimmed = df.tail(35).copy()
        for col in trimmed.columns:
            trimmed[col] = trimmed[col].apply(
                lambda x: f"{x:,.2f}" if isinstance(x, float) and pd.notna(x) else ("" if pd.isna(x) else str(x)[:36])
            )
        table_data = [list(trimmed.columns)] + trimmed.values.tolist()
        t = Table(table_data, repeatRows=1)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A5F")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 7.2),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                    ("PADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        elements.append(t)
        elements.append(Spacer(1, 8))

    elements.append(Spacer(1, 6))
    elements.append(Paragraph(f"<b>Data Sources:</b> {sources_note}", disclaimer_style))
    elements.append(Spacer(1, 4))
    elements.append(Paragraph(DISCLAIMER_TEXT, disclaimer_style))
    doc.build(elements)
    return buf.getvalue()


def generate_export(
    export_type: str,
    export_format: str,
    symbols: List[str],
    date_range_label: str = "1Y",
    user_id: Optional[int] = None,
    display_currency: str = "INR",
    exports_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Tuple[bytes, str, Path, int]:
    """
    Generate an Excel (.xlsx), PDF (.pdf), CSV (.csv), or JSON (.json) export file,
    save it to disk, and log it in export_history.
    """
    out_dir = exports_dir or settings.exports_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fmt = export_format.lower().strip(".")

    summary_df = pd.DataFrame()
    detail_sheets: Dict[str, pd.DataFrame] = {}
    chart_buffers: List[Tuple[str, io.BytesIO]] = []
    sources_used: List[str] = []

    if export_type == "Market Data":
        summary_rows = []
        for sym in symbols:
            asset = repo.get_asset(sym, db_path=db_path) or {"symbol": sym, "name": sym, "currency": "USD"}
            df, src, _ = market_service.get_asset_history(sym, interval="1d", db_path=db_path)
            sliced = market_service.slice_history_for_range(df, date_range_label) if not df.empty else pd.DataFrame()
            perf = market_service.compute_asset_performance(df)
            sources_used.append(src)
            summary_rows.append(
                {
                    "Symbol": sym,
                    "Asset Name": asset.get("name", sym),
                    "Category": asset.get("category", ""),
                    "Currency": asset.get("currency", ""),
                    "Record Type": "Actual Historical / Delayed Market Data",
                    "Latest Close": perf.get("latest_close"),
                    "Daily Change (%)": round(perf["daily_pct"], 2) if perf.get("daily_pct") is not None else None,
                    "Monthly Change (%)": round(perf["monthly_pct"], 2) if perf.get("monthly_pct") is not None else None,
                    "Yearly Change (%)": round(perf["yearly_pct"], 2) if perf.get("yearly_pct") is not None else None,
                    "52W High": perf.get("high_52w"),
                    "52W Low": perf.get("low_52w"),
                    "Data Source": src,
                    "Last Updated": asset.get("last_updated") or "",
                }
            )
            if not sliced.empty:
                clean = sliced.reset_index().copy()
                clean["Date"] = pd.to_datetime(clean["Date"]).dt.strftime("%Y-%m-%d")
                clean["Symbol"] = sym
                clean["Data Type"] = "Actual Historical"
                detail_sheets[sym] = clean[["Date", "Symbol", "Open", "High", "Low", "Close", "Volume", "Data Type"]]
                if fmt == "pdf" and len(chart_buffers) < 4:
                    png = _render_chart_png(sliced, f"{asset.get('name', sym)} ({sym}) — Historical Close ({date_range_label})", asset.get("currency", ""))
                    if png:
                        chart_buffers.append((f"{asset.get('name', sym)} ({sym}) Historical Chart", png))
        summary_df = pd.DataFrame(summary_rows)

    elif export_type == "Portfolio Data":
        if user_id is None:
            raise ValueError("User sign-in is required to export personal portfolio data.")
        p_sum = portfolio_calc.compute_portfolio_summary(user_id, display_currency=display_currency, db_path=db_path)
        holdings = p_sum["holdings"]
        summary_df = pd.DataFrame(
            [
                {
                    "Symbol": h["symbol"],
                    "Asset Name": h["asset_name"],
                    "Category": h["asset_category"],
                    "Quantity (User Entered)": h["quantity"],
                    "Avg Buy Price (User Entered)": h["avg_buy_price"],
                    "Currency": h["holding_currency"],
                    "Invested Cost": h["invested_cost"],
                    "Latest Market Price (External)": h["market_price"],
                    "Market Data Status": h["market_data_status"],
                    "Current Valuation": h["current_value"],
                    "Unrealized P&L": h["unrealized_pnl"],
                    "Realized P&L": h["realized_pnl"],
                }
                for h in holdings
            ]
        )
        txs = portfolio_calc.list_transactions(user_id, db_path=db_path)
        detail_sheets["Transactions"] = pd.DataFrame(
            [
                {
                    "Date": t["tx_date"],
                    "Symbol": t["symbol"],
                    "Asset": t["asset_name"],
                    "Type": t["tx_type"],
                    "Quantity": t["quantity"],
                    "Price Per Unit": t["price_per_unit"],
                    "Currency": t["currency"],
                    "Notes": t["notes"],
                }
                for t in txs
            ]
        )
        sources_used.append("User-Entered Portfolio Ledger + External Market Prices (Yahoo Finance / CoinGecko)")

    elif export_type == "Prediction Data":
        preds = repo.list_predictions(limit=100, db_path=db_path)
        if symbols:
            preds = [p for p in preds if p["symbol"] in symbols]
        summary_df = pd.DataFrame(
            [
                {
                    "Symbol": p["symbol"],
                    "Horizon": p["horizon_label"],
                    "Record Type": "Model Estimate (Not Guaranteed)",
                    "Reference Price": p["reference_price"],
                    "Estimated Price": p["predicted_price"],
                    "Expected Direction": p["expected_direction"],
                    "Lower Bound": p["lower_bound"],
                    "Upper Bound": p["upper_bound"],
                    "Selected Model": p["selected_model"],
                    "Validation RMSE": p["validation_rmse"],
                    "Validation MAE": p["validation_mae"],
                    "Directional Accuracy (%)": p["directional_accuracy"],
                    "Target Date": p["target_date"],
                    "Generated At": p["generated_at"],
                }
                for p in preds
            ]
        )
        verified = repo.list_prediction_results(db_path=db_path)
        if symbols:
            verified = [v for v in verified if v["symbol"] in symbols]
        if verified:
            detail_sheets["Verified_Outcomes"] = pd.DataFrame(
                [
                    {
                        "Symbol": v["symbol"],
                        "Horizon": v["horizon_label"],
                        "Model": v["selected_model"],
                        "Target Date": v["target_date"],
                        "Estimated Price": v["predicted_price"],
                        "Actual Observed Price": v["actual_price"],
                        "Absolute Error": v["absolute_error"],
                        "Error (%)": v["percentage_error"],
                        "Within Interval": bool(v["within_interval"]),
                    }
                    for v in verified
                ]
            )
        sources_used.append("MARKETPULSE Walk-Forward ML Forecasts + Historical Market Data")

    elif export_type == "Economic Data":
        snap_df, statuses = macro_service.get_macro_snapshot(db_path=db_path)
        summary_df = snap_df
        full_macro = repo.get_economic_indicators(db_path=db_path)
        if not full_macro.empty:
            detail_sheets["Historical_Series"] = full_macro[
                ["country_code", "country_name", "indicator_name", "year", "value", "unit", "source_name"]
            ].rename(
                columns={
                    "country_code": "Country Code",
                    "country_name": "Country",
                    "indicator_name": "Indicator",
                    "year": "Year",
                    "value": "Value",
                    "unit": "Unit",
                    "source_name": "Source",
                }
            )
        sources_used.append("World Bank Open Data API")
    else:
        raise ValueError(f"Unsupported export type: {export_type}")

    sources_note = "; ".join(sorted(set(sources_used))) or "MARKETPULSE Cached Repository"
    safe_type = export_type.lower().replace(" ", "_")
    filename = f"marketpulse_{safe_type}_{ts}.{fmt}"
    file_path = out_dir / filename

    total_rows = len(summary_df) + sum(len(d) for d in detail_sheets.values())

    if fmt == "xlsx":
        wb = Workbook()
        ws0 = wb.active
        _write_df_to_openpyxl_sheet(
            ws0,
            summary_df,
            "Summary",
            subtitle=f"MARKETPULSE {export_type} | Range: {date_range_label} | Sources: {sources_note}",
        )
        for sheet_name, df_sheet in detail_sheets.items():
            ws = wb.create_sheet()
            _write_df_to_openpyxl_sheet(ws, df_sheet, sheet_name)
        bio = io.BytesIO()
        wb.save(bio)
        file_bytes = bio.getvalue()
    elif fmt == "csv":
        if detail_sheets and export_type == "Market Data":
            combined = pd.concat(detail_sheets.values(), ignore_index=True)
            file_bytes = combined.to_csv(index=False).encode("utf-8")
        else:
            file_bytes = summary_df.to_csv(index=False).encode("utf-8")
    elif fmt == "json":
        payload = {
            "platform": "MARKETPULSE",
            "export_type": export_type,
            "date_range": date_range_label,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "sources": sources_note,
            "disclaimer": DISCLAIMER_TEXT,
            "summary": summary_df.where(pd.notna(summary_df), None).to_dict(orient="records"),
            "details": {
                k: v.where(pd.notna(v), None).to_dict(orient="records")
                for k, v in detail_sheets.items()
            },
        }
        file_bytes = json.dumps(payload, indent=2, default=str).encode("utf-8")
    elif fmt == "pdf":
        summary_table = (
            [list(summary_df.columns)]
            + [
                [
                    f"{val:,.2f}" if isinstance(val, float) and pd.notna(val) else ("" if pd.isna(val) else str(val)[:28])
                    for val in row
                ]
                for row in summary_df.head(20).values.tolist()
            ]
            if not summary_df.empty
            else []
        )
        sections = [(f"{name} Details", df) for name, df in detail_sheets.items()]
        scope_label = ", ".join(symbols) if symbols else "All Selected"
        file_bytes = _build_pdf_bytes(
            report_title=f"{export_type} Report",
            selected_assets_label=scope_label,
            date_range_label=date_range_label,
            summary_rows=summary_table,
            data_sections=sections,
            chart_buffers=chart_buffers,
            sources_note=sources_note,
        )
    else:
        raise ValueError(f"Unsupported export format: {export_format}")

    file_path.write_bytes(file_bytes)
    repo.log_export(
        export_type=export_type,
        export_format=fmt.upper(),
        assets=symbols,
        date_range_label=date_range_label,
        file_path=str(file_path),
        row_count=total_rows,
        user_id=user_id,
        db_path=db_path,
    )
    return file_bytes, filename, file_path, total_rows
