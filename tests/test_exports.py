"""Tests for Excel (.xlsx), PDF (.pdf), CSV (.csv), and JSON (.json) exports."""

from __future__ import annotations

import io
import json

import openpyxl
import pandas as pd

from database import repositories as repo
from modules.portfolio import auth, calculations as portfolio_calc
from services.exports import export_service
from services.market_data import market_service


def test_market_data_exports_all_formats(temp_db, tmp_path, sample_price_df, monkeypatch):
    repo.save_historical_prices("RELIANCE.NS", sample_price_df, interval="1d", db_path=temp_db)
    repo.save_historical_prices("GC=F", sample_price_df, interval="1d", db_path=temp_db)
    monkeypatch.setattr(
        market_service,
        "get_asset_history",
        lambda sym, interval="1d", force_refresh=False, db_path=None: (sample_price_df, "Test Source", None),
    )

    symbols = ["RELIANCE.NS", "GC=F"]

    # Excel bulk export
    xlsx_bytes, xlsx_name, xlsx_path, _ = export_service.generate_export(
        "Market Data", "xlsx", symbols, "1Y", exports_dir=tmp_path, db_path=temp_db
    )
    assert xlsx_name.endswith(".xlsx") and xlsx_path.exists()
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert "Summary" in wb.sheetnames
    assert "RELIANCE.NS" in wb.sheetnames
    assert "GC=F" in wb.sheetnames

    # PDF export
    pdf_bytes, pdf_name, _, _ = export_service.generate_export(
        "Market Data", "pdf", symbols, "1Y", exports_dir=tmp_path, db_path=temp_db
    )
    assert pdf_name.endswith(".pdf")
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 1500

    # CSV export
    csv_bytes, csv_name, _, _ = export_service.generate_export(
        "Market Data", "csv", symbols, "1Y", exports_dir=tmp_path, db_path=temp_db
    )
    assert csv_name.endswith(".csv")
    csv_df = pd.read_csv(io.BytesIO(csv_bytes))
    assert {"Date", "Symbol", "Close", "Data Type"}.issubset(set(csv_df.columns))

    # JSON export
    json_bytes, json_name, _, _ = export_service.generate_export(
        "Market Data", "json", symbols, "1Y", exports_dir=tmp_path, db_path=temp_db
    )
    assert json_name.endswith(".json")
    parsed = json.loads(json_bytes.decode("utf-8"))
    assert parsed["platform"] == "MARKETPULSE"
    assert len(parsed["summary"]) == 2
    assert "RELIANCE.NS" in parsed["details"]

    # Export history logged
    hist = repo.list_export_history(db_path=temp_db)
    assert len(hist) == 4


def test_portfolio_export_xlsx_and_pdf(temp_db, tmp_path):
    _, _, user = auth.register_user("expuser", "exp@example.com", "Password1234", db_path=temp_db)
    repo.upsert_asset({"symbol": "INFY.NS", "last_price": 1850.0, "data_status": "DELAYED"}, db_path=temp_db)
    portfolio_calc.record_transaction(user["id"], "INFY.NS", "BUY", 5, 1600.0, "2026-04-01", "INR", db_path=temp_db)

    xlsx_bytes, _, _, _ = export_service.generate_export(
        "Portfolio Data", "xlsx", [], user_id=user["id"], exports_dir=tmp_path, db_path=temp_db
    )
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert "Summary" in wb.sheetnames
    assert "Transactions" in wb.sheetnames

    pdf_bytes, _, _, _ = export_service.generate_export(
        "Portfolio Data", "pdf", [], user_id=user["id"], exports_dir=tmp_path, db_path=temp_db
    )
    assert pdf_bytes.startswith(b"%PDF-")
