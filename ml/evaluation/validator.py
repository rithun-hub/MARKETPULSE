"""Chronological train/test split and walk-forward validation for forecasting models."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from ml.models.forecasters import BaseForecaster, get_candidate_models


@dataclass
class ValidationSummary:
    eligible: bool
    reason: str
    selected_model: Optional[str]
    model_comparison: List[Dict[str, Any]]
    best_metrics: Dict[str, Any]
    residual_lower_rel: float
    residual_upper_rel: float
    backtest_series: List[Dict[str, Any]]


def walk_forward_validate(
    history_df: pd.DataFrame,
    horizon_bars: int,
    context_series: Optional[Dict[str, pd.Series]] = None,
    models: Optional[List[BaseForecaster]] = None,
    max_folds: int = 8,
) -> ValidationSummary:
    """
    Evaluate candidate models using chronological expanding-window walk-forward validation.
    Reserves the final portion of history strictly for out-of-sample testing.
    """
    if history_df is None or history_df.empty or "Close" not in history_df.columns:
        return ValidationSummary(
            eligible=False,
            reason="Historical price data is unavailable.",
            selected_model=None,
            model_comparison=[],
            best_metrics={},
            residual_lower_rel=-0.03,
            residual_upper_rel=0.03,
            backtest_series=[],
        )

    df = history_df.sort_index().dropna(subset=["Close"]).copy()
    n_obs = len(df)
    min_required = max(110, horizon_bars * 3 + 65)
    if n_obs < min_required:
        return ValidationSummary(
            eligible=False,
            reason=(
                f"Insufficient historical data for reliable walk-forward validation "
                f"({n_obs} trading days available; at least {min_required} required for a {horizon_bars}-bar horizon)."
            ),
            selected_model=None,
            model_comparison=[],
            best_metrics={},
            residual_lower_rel=-0.03,
            residual_upper_rel=0.03,
            backtest_series=[],
        )

    # Use up to last 750 bars for runtime efficiency while keeping multi-year history
    if n_obs > 750:
        df = df.tail(750)
        n_obs = len(df)

    # Chronological split: initial ~70% train, last ~30% walk-forward test segment
    test_span = max(horizon_bars * 4, int(n_obs * 0.28))
    first_cutoff = n_obs - test_span
    if first_cutoff < 85:
        first_cutoff = 85

    max_origin = n_obs - horizon_bars - 1
    if max_origin <= first_cutoff:
        return ValidationSummary(
            eligible=False,
            reason="Not enough out-of-sample bars after chronological split.",
            selected_model=None,
            model_comparison=[],
            best_metrics={},
            residual_lower_rel=-0.03,
            residual_upper_rel=0.03,
            backtest_series=[],
        )

    available_origins = max_origin - first_cutoff + 1
    step = max(1, available_origins // max_folds)
    origins = list(range(first_cutoff, max_origin + 1, step))[:max_folds]
    if len(origins) < 3:
        return ValidationSummary(
            eligible=False,
            reason="Fewer than 3 out-of-sample validation folds available.",
            selected_model=None,
            model_comparison=[],
            best_metrics={},
            residual_lower_rel=-0.03,
            residual_upper_rel=0.03,
            backtest_series=[],
        )

    candidate_models = models or get_candidate_models()
    model_records: Dict[str, List[Dict[str, Any]]] = {m.name: [] for m in candidate_models}

    for origin_idx in origins:
        train_slice = df.iloc[: origin_idx + 1]
        ref_price = float(train_slice.iloc[-1]["Close"])
        target_idx = origin_idx + horizon_bars
        actual_price = float(df.iloc[target_idx]["Close"])
        target_date = df.index[target_idx].strftime("%Y-%m-%d")

        sliced_ctx = None
        if context_series:
            cutoff_dt = train_slice.index[-1]
            sliced_ctx = {k: v[v.index <= cutoff_dt] for k, v in context_series.items() if v is not None}

        for model in candidate_models:
            try:
                pred_price = float(model.predict(train_slice, horizon_bars, context_series=sliced_ctx))
                if not np.isfinite(pred_price) or pred_price <= 0:
                    continue
                model_records[model.name].append(
                    {
                        "target_date": target_date,
                        "reference_price": ref_price,
                        "predicted_price": pred_price,
                        "actual_price": actual_price,
                    }
                )
            except Exception:
                continue

    comparison: List[Dict[str, Any]] = []
    model_residuals: Dict[str, np.ndarray] = {}

    for model_name, recs in model_records.items():
        if len(recs) < 2:
            continue
        actuals = np.array([r["actual_price"] for r in recs], dtype=float)
        preds = np.array([r["predicted_price"] for r in recs], dtype=float)
        refs = np.array([r["reference_price"] for r in recs], dtype=float)

        errors = actuals - preds
        abs_errors = np.abs(errors)
        mae = float(np.mean(abs_errors))
        rmse = float(np.sqrt(np.mean(errors ** 2)))
        mape = float(np.mean(abs_errors / np.clip(actuals, 1e-8, None)) * 100.0)

        pred_dir = np.sign(preds - refs)
        actual_dir = np.sign(actuals - refs)
        dir_acc = float(np.mean(pred_dir == actual_dir) * 100.0)

        rel_errors = (actuals - preds) / np.clip(preds, 1e-8, None)
        model_residuals[model_name] = rel_errors

        # Empirical 80% interval coverage using out-of-sample residual spread
        q_low = float(np.quantile(rel_errors, 0.10))
        q_high = float(np.quantile(rel_errors, 0.90))
        # Ensure sensible symmetric floor based on RMSE
        min_band = max(0.005, 0.8 * (rmse / float(np.mean(preds))))
        q_low = min(q_low, -min_band)
        q_high = max(q_high, min_band)

        within = np.sum((actuals >= preds * (1.0 + q_low)) & (actuals <= preds * (1.0 + q_high)))
        coverage = float(within / len(recs) * 100.0)

        comparison.append(
            {
                "Model": model_name,
                "Folds": len(recs),
                "MAE": round(mae, 4),
                "RMSE": round(rmse, 4),
                "MAPE (%)": round(mape, 2),
                "Directional Accuracy (%)": round(dir_acc, 1),
                "Empirical Interval Coverage (%)": round(coverage, 1),
                "_q_low": q_low,
                "_q_high": q_high,
            }
        )

    if not comparison:
        return ValidationSummary(
            eligible=False,
            reason="All candidate models failed to produce valid out-of-sample backtest forecasts.",
            selected_model=None,
            model_comparison=[],
            best_metrics={},
            residual_lower_rel=-0.03,
            residual_upper_rel=0.03,
            backtest_series=[],
        )

    comparison.sort(key=lambda row: (row["RMSE"], row["MAE"]))
    best = comparison[0]
    selected_name = best["Model"]
    q_low = float(best.pop("_q_low"))
    q_high = float(best.pop("_q_high"))
    for row in comparison[1:]:
        row.pop("_q_low", None)
        row.pop("_q_high", None)

    return ValidationSummary(
        eligible=True,
        reason="Validated via chronological expanding-window walk-forward testing.",
        selected_model=selected_name,
        model_comparison=comparison,
        best_metrics=best,
        residual_lower_rel=q_low,
        residual_upper_rel=q_high,
        backtest_series=model_records[selected_name],
    )
