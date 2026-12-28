"""Tests for forecasting models, walk-forward validation, and prediction verification."""

from __future__ import annotations

import pandas as pd

from database import repositories as repo
from ml.evaluation.validator import walk_forward_validate
from services.forecasting import forecast_service
from services.market_data import market_service


def test_walk_forward_validation_and_forecast(temp_db, sample_price_df, monkeypatch):
    monkeypatch.setattr(
        market_service,
        "get_asset_history",
        lambda symbol, interval="1d", force_refresh=False, db_path=None: (sample_price_df, "Test Series", None),
    )

    val = walk_forward_validate(sample_price_df, horizon_bars=5)
    assert val.eligible is True
    assert val.selected_model is not None
    assert len(val.model_comparison) >= 3
    assert val.best_metrics["RMSE"] > 0

    res = forecast_service.generate_asset_forecast("RELIANCE.NS", horizon_label="Next 7 days", save_to_db=True, db_path=temp_db)
    assert res["eligible"] is True
    assert res["lower_bound"] <= res["predicted_price"] <= res["upper_bound"]
    assert res["expected_direction"] in ("Upward ↑", "Downward ↓", "Sideways / Neutral →")
    assert len(res["reasons"]) >= 2
    assert res["directional_accuracy"] is not None
    assert res["directional_accuracy"] <= 100.0


def test_insufficient_data_refuses_forecast(temp_db, sample_price_df, monkeypatch):
    short_df = sample_price_df.tail(25)
    monkeypatch.setattr(
        market_service,
        "get_asset_history",
        lambda symbol, interval="1d", force_refresh=False, db_path=None: (short_df, "Short Series", None),
    )
    res = forecast_service.generate_asset_forecast("INFY.NS", horizon_label="Next 30 days", save_to_db=False, db_path=temp_db)
    assert res["eligible"] is False
    assert "Insufficient historical data" in res["reason"]


def test_prediction_verification_records_actual_outcome(temp_db, sample_price_df):
    repo.save_historical_prices("AAPL", sample_price_df, interval="1d", db_path=temp_db)
    target_dt = sample_price_df.index[-5].strftime("%Y-%m-%d")
    ref_price = float(sample_price_df.iloc[-10]["Close"])
    actual_price = float(sample_price_df.iloc[-5]["Close"])

    pred_id = repo.save_prediction(
        {
            "symbol": "AAPL",
            "horizon_label": "Next 7 days",
            "horizon_days": 7,
            "reference_price": ref_price,
            "predicted_price": actual_price * 1.01,
            "lower_bound": actual_price * 0.95,
            "upper_bound": actual_price * 1.05,
            "expected_direction": "Upward ↑",
            "selected_model": "ARIMA",
            "data_points_used": len(sample_price_df),
            "target_date": target_dt,
        },
        db_path=temp_db,
    )
    verified = forecast_service.verify_past_predictions("AAPL", db_path=temp_db)
    assert verified >= 1
    results = repo.list_prediction_results("AAPL", db_path=temp_db)
    assert any(r["prediction_id"] == pred_id and r["within_interval"] == 1 for r in results)
