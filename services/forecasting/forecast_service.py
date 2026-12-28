"""Forecasting service coordinating feature context, model validation, DB storage, and explanations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config.catalog import get_asset_spec
from database import repositories as repo
from ml.evaluation.validator import walk_forward_validate
from ml.models.forecasters import get_candidate_models
from ml.preprocessing.features import summarize_current_technicals
from services.market_data import market_service


FORECAST_HORIZONS = {
    "Next trading day": {"bars": 1, "calendar_days": 1},
    "Next 7 days": {"bars": 5, "calendar_days": 7},
    "Next 30 days": {"bars": 21, "calendar_days": 30},
    "Next 3 months": {"bars": 63, "calendar_days": 90},
}


def _load_context_series(symbol: str, db_path: Optional[Path] = None) -> Dict[str, pd.Series]:
    """Load real USD/INR, Gold, and Crude Oil context series from cached history when available."""
    context: Dict[str, pd.Series] = {}
    for ctx_key, ctx_sym in [("usdinr", "USDINR=X"), ("gold", "GC=F"), ("oil", "CL=F")]:
        if ctx_sym == symbol:
            continue
        ctx_df = repo.get_historical_prices(ctx_sym, interval="1d", db_path=db_path)
        if not ctx_df.empty and "Close" in ctx_df.columns:
            context[ctx_key] = ctx_df["Close"].astype(float)
    return context


def _build_forecast_reasons(
    symbol: str,
    expected_direction: str,
    tech: Dict[str, float],
    context_series: Dict[str, pd.Series],
    db_path: Optional[Path] = None,
) -> List[str]:
    """Generate clear, honest reasons grounded in computed indicators, context, and recent news."""
    reasons: List[str] = []
    spec = get_asset_spec(symbol)

    latest = tech.get("latest_close")
    sma20 = tech.get("sma_20")
    sma50 = tech.get("sma_50")
    ret20 = tech.get("ret_20d_pct")
    vol20 = tech.get("ann_vol_20d_pct")
    rsi14 = tech.get("rsi_14")
    vol_ratio = tech.get("volume_vs_20d_avg")

    if latest is not None and sma20 is not None and sma50 is not None:
        if latest > sma20 > sma50:
            reasons.append(f"Historical price trend: trading above both 20-day and 50-day averages ({ret20:+.1f}% over 20 trading days).")
        elif latest < sma20 < sma50:
            reasons.append(f"Historical price trend: trading below both 20-day and 50-day averages ({ret20:+.1f}% over 20 trading days).")
        else:
            reasons.append(f"Historical price trend: consolidating near 20-day/50-day averages ({ret20:+.1f}% over 20 trading days).")

    if vol20 is not None:
        reasons.append(f"Recent price volatility: 20-day annualized volatility is {vol20:.1f}%, shaping the forecast range width.")

    if rsi14 is not None:
        if rsi14 >= 65:
            reasons.append(f"Momentum indicator: 14-day RSI at {rsi14:.1f} indicates strong recent buying momentum.")
        elif rsi14 <= 35:
            reasons.append(f"Momentum indicator: 14-day RSI at {rsi14:.1f} indicates recent selling pressure.")
        else:
            reasons.append(f"Momentum indicator: 14-day RSI at {rsi14:.1f} sits in a neutral range.")

    if vol_ratio is not None:
        if vol_ratio >= 1.25:
            reasons.append(f"Trading volume activity: latest volume is {vol_ratio:.2f}x the 20-day average.")
        elif vol_ratio <= 0.75:
            reasons.append(f"Trading volume activity: latest volume is lighter at {vol_ratio:.2f}x the 20-day average.")

    if "usdinr" in context_series and len(context_series["usdinr"]) >= 21:
        fx = context_series["usdinr"]
        fx_chg = (float(fx.iloc[-1]) / float(fx.iloc[-21]) - 1.0) * 100.0
        if spec and (spec.region == "India" or spec.category == "Precious Metal"):
            reasons.append(f"Currency context: USD/INR has moved {fx_chg:+.2f}% over the past 20 sessions.")

    if "oil" in context_series and len(context_series["oil"]) >= 21 and symbol != "CL=F":
        oil = context_series["oil"]
        oil_chg = (float(oil.iloc[-1]) / float(oil.iloc[-21]) - 1.0) * 100.0
        reasons.append(f"Energy & inflation context: WTI crude oil shifted {oil_chg:+.2f}% over the past 20 sessions.")

    related_news = repo.list_news_items(asset_symbol=symbol, limit=3, db_path=db_path)
    if related_news:
        top_headline = related_news[0]["headline"]
        reasons.append(f"Recent related news context: \"{top_headline[:110]}\".")

    return reasons[:6]


def generate_asset_forecast(
    symbol: str,
    horizon_label: str = "Next 7 days",
    save_to_db: bool = True,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Train, walk-forward validate, and generate an explainable price forecast for an asset.
    If insufficient reliable data exists, returns {'eligible': False, 'reason': ...}.
    """
    horizon_cfg = FORECAST_HORIZONS.get(horizon_label, FORECAST_HORIZONS["Next 7 days"])
    horizon_bars = horizon_cfg["bars"]
    calendar_days = horizon_cfg["calendar_days"]

    df, source_status, err = market_service.get_asset_history(symbol, interval="1d", db_path=db_path)
    if df.empty:
        return {
            "eligible": False,
            "symbol": symbol,
            "horizon_label": horizon_label,
            "reason": err or "Cannot generate forecast because historical market data is unavailable.",
        }

    context_series = _load_context_series(symbol, db_path=db_path)
    val = walk_forward_validate(df, horizon_bars=horizon_bars, context_series=context_series)
    if not val.eligible or not val.selected_model:
        return {
            "eligible": False,
            "symbol": symbol,
            "horizon_label": horizon_label,
            "reason": val.reason,
        }

    # Refit the validated winning model on all available historical observations
    models_by_name = {m.name: m for m in get_candidate_models()}
    chosen_model = models_by_name[val.selected_model]
    reference_price = float(df.iloc[-1]["Close"])
    predicted_price = float(chosen_model.predict(df, horizon_bars=horizon_bars, context_series=context_series))

    lower_bound = max(1e-6, predicted_price * (1.0 + val.residual_lower_rel))
    upper_bound = max(lower_bound, predicted_price * (1.0 + val.residual_upper_rel))

    pct_diff = ((predicted_price - reference_price) / reference_price * 100.0) if reference_price else 0.0
    if pct_diff > 0.25:
        expected_direction = "Upward ↑"
    elif pct_diff < -0.25:
        expected_direction = "Downward ↓"
    else:
        expected_direction = "Sideways / Neutral →"

    last_dt = df.index.max()
    target_date = (last_dt + timedelta(days=calendar_days)).strftime("%Y-%m-%d")

    tech = summarize_current_technicals(df)
    reasons = _build_forecast_reasons(symbol, expected_direction, tech, context_series, db_path=db_path)

    payload: Dict[str, Any] = {
        "eligible": True,
        "symbol": symbol,
        "horizon_label": horizon_label,
        "horizon_days": calendar_days,
        "horizon_bars": horizon_bars,
        "reference_price": reference_price,
        "reference_date": last_dt.strftime("%Y-%m-%d"),
        "predicted_price": predicted_price,
        "predicted_change_pct": pct_diff,
        "lower_bound": lower_bound,
        "upper_bound": upper_bound,
        "expected_direction": expected_direction,
        "selected_model": val.selected_model,
        "validation_mae": val.best_metrics.get("MAE"),
        "validation_rmse": val.best_metrics.get("RMSE"),
        "validation_mape": val.best_metrics.get("MAPE (%)"),
        "directional_accuracy": val.best_metrics.get("Directional Accuracy (%)"),
        "interval_coverage": val.best_metrics.get("Empirical Interval Coverage (%)"),
        "reasons": reasons,
        "model_comparison": val.model_comparison,
        "backtest_series": val.backtest_series,
        "feature_summary": tech,
        "data_points_used": len(df),
        "data_source": source_status,
        "target_date": target_date,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    if save_to_db:
        pred_id = repo.save_prediction(payload, db_path=db_path)
        payload["prediction_id"] = pred_id

    return payload


def verify_past_predictions(symbol: Optional[str] = None, db_path: Optional[Path] = None) -> int:
    """
    Compare stored predictions whose target_date has arrived against actual historical close prices,
    recording out-of-sample verification outcomes into prediction_results.
    """
    predictions = repo.list_predictions(symbol=symbol, limit=100, db_path=db_path)
    if not predictions:
        return 0

    verified_count = 0
    history_cache: Dict[str, pd.DataFrame] = {}

    for pred in predictions:
        sym = pred["symbol"]
        if sym not in history_cache:
            history_cache[sym] = repo.get_historical_prices(sym, interval="1d", db_path=db_path)
        hist = history_cache[sym]
        if hist.empty:
            continue

        target_dt = pd.to_datetime(pred["target_date"], errors="coerce")
        if pd.isna(target_dt):
            continue

        # Find first available trading close on or shortly after target_date
        after = hist[hist.index >= target_dt]
        if after.empty:
            continue

        actual_price = float(after.iloc[0]["Close"])
        predicted_price = float(pred["predicted_price"])
        ref_price = float(pred["reference_price"])
        abs_err = abs(actual_price - predicted_price)
        pct_err = (abs_err / actual_price * 100.0) if actual_price else None
        dir_correct = 1 if np.sign(actual_price - ref_price) == np.sign(predicted_price - ref_price) else 0
        within_int = 1 if float(pred["lower_bound"]) <= actual_price <= float(pred["upper_bound"]) else 0

        repo.save_prediction_result(
            {
                "prediction_id": pred["id"],
                "symbol": sym,
                "target_date": pred["target_date"],
                "predicted_price": predicted_price,
                "actual_price": actual_price,
                "absolute_error": round(abs_err, 4),
                "percentage_error": round(pct_err, 2) if pct_err is not None else None,
                "direction_correct": dir_correct,
                "within_interval": within_int,
            },
            db_path=db_path,
        )
        verified_count += 1

    return verified_count
