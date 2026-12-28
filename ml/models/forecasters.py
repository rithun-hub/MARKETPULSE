"""Baseline and ML price forecasters for MARKETPULSE."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from typing import Dict, Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from xgboost import XGBRegressor

from ml.preprocessing.features import build_feature_matrix


@dataclass
class ModelForecast:
    model_name: str
    predicted_price: float


class BaseForecaster:
    name: str = "Base"

    def predict(
        self,
        history_df: pd.DataFrame,
        horizon_bars: int,
        context_series: Optional[Dict[str, pd.Series]] = None,
    ) -> float:
        raise NotImplementedError


class MovingAverageDriftForecaster(BaseForecaster):
    """Baseline combining short/medium moving-average slope and damped historical drift."""

    name = "Moving Average & Drift"

    def predict(
        self,
        history_df: pd.DataFrame,
        horizon_bars: int,
        context_series: Optional[Dict[str, pd.Series]] = None,
    ) -> float:
        close = history_df["Close"].astype(float).dropna()
        last_price = float(close.iloc[-1])
        log_ret = np.log(close / close.shift(1)).dropna()
        recent_drift = float(log_ret.tail(min(60, len(log_ret))).mean()) if not log_ret.empty else 0.0

        sma_short = float(close.tail(min(10, len(close))).mean())
        sma_long = float(close.tail(min(30, len(close))).mean())
        ma_gap = np.log(max(sma_short, 1e-8) / max(sma_long, 1e-8)) / 20.0

        # Conservative damped step return
        step_log_ret = np.clip(0.5 * recent_drift + 0.5 * ma_gap, -0.02, 0.02)
        damping = sum(0.92 ** k for k in range(horizon_bars))
        return float(last_price * np.exp(step_log_ret * damping))


class ExponentialSmoothingForecaster(BaseForecaster):
    """Holt-Winters damped additive trend model on log-prices."""

    name = "Exponential Smoothing (ETS)"

    def predict(
        self,
        history_df: pd.DataFrame,
        horizon_bars: int,
        context_series: Optional[Dict[str, pd.Series]] = None,
    ) -> float:
        close = history_df["Close"].astype(float).dropna().tail(365)
        last_price = float(close.iloc[-1])
        log_series = np.log(close.clip(lower=1e-8)).reset_index(drop=True)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                model = ExponentialSmoothing(
                    log_series,
                    trend="add",
                    damped_trend=True,
                    seasonal=None,
                    initialization_method="estimated",
                )
                fit = model.fit(optimized=True)
                fcast = fit.forecast(horizon_bars)
                pred_log = float(fcast.iloc[-1])
                pred_price = float(np.exp(pred_log))
                if not np.isfinite(pred_price) or pred_price <= 0:
                    return last_price
                return pred_price
        except Exception:
            return MovingAverageDriftForecaster().predict(history_df, horizon_bars, context_series)


class ARIMAForecaster(BaseForecaster):
    """ARIMA(1,1,1) model on log-prices with safe fallback to ARIMA(1,1,0)."""

    name = "ARIMA"

    def predict(
        self,
        history_df: pd.DataFrame,
        horizon_bars: int,
        context_series: Optional[Dict[str, pd.Series]] = None,
    ) -> float:
        close = history_df["Close"].astype(float).dropna().tail(400)
        last_price = float(close.iloc[-1])
        log_series = np.log(close.clip(lower=1e-8)).reset_index(drop=True)
        for order in [(1, 1, 1), (1, 1, 0), (0, 1, 1)]:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    fit = ARIMA(log_series, order=order).fit()
                    fcast = fit.forecast(steps=horizon_bars)
                    pred_price = float(np.exp(float(fcast.iloc[-1])))
                    if np.isfinite(pred_price) and pred_price > 0:
                        return pred_price
            except Exception:
                continue
        return last_price


class RandomForestReturnForecaster(BaseForecaster):
    """Random Forest predicting forward h-bar log-returns from technical & context features."""

    name = "Random Forest"

    def predict(
        self,
        history_df: pd.DataFrame,
        horizon_bars: int,
        context_series: Optional[Dict[str, pd.Series]] = None,
    ) -> float:
        close = history_df["Close"].astype(float).dropna()
        last_price = float(close.iloc[-1])
        X, y, latest_row = build_feature_matrix(history_df, horizon_bars=horizon_bars, context_series=context_series)
        if len(X) < 35 or latest_row.empty:
            return MovingAverageDriftForecaster().predict(history_df, horizon_bars, context_series)

        model = RandomForestRegressor(
            n_estimators=120,
            max_depth=6,
            min_samples_leaf=5,
            random_state=42,
            n_jobs=1,
        )
        model.fit(X, y)
        pred_log_ret = float(model.predict(latest_row)[0])
        # Clip extreme extrapolated log returns to 3x historical horizon std
        y_std = float(y.std()) if len(y) > 5 else 0.05
        bound = max(0.03, 3.0 * y_std)
        pred_log_ret = float(np.clip(pred_log_ret, -bound, bound))
        return float(last_price * np.exp(pred_log_ret))


class XGBoostReturnForecaster(BaseForecaster):
    """Regularized XGBoost regressor predicting forward h-bar log-returns."""

    name = "XGBoost"

    def predict(
        self,
        history_df: pd.DataFrame,
        horizon_bars: int,
        context_series: Optional[Dict[str, pd.Series]] = None,
    ) -> float:
        close = history_df["Close"].astype(float).dropna()
        last_price = float(close.iloc[-1])
        X, y, latest_row = build_feature_matrix(history_df, horizon_bars=horizon_bars, context_series=context_series)
        if len(X) < 35 or latest_row.empty:
            return MovingAverageDriftForecaster().predict(history_df, horizon_bars, context_series)

        model = XGBRegressor(
            n_estimators=110,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_lambda=2.0,
            random_state=42,
            n_jobs=1,
            verbosity=0,
        )
        model.fit(X, y)
        pred_log_ret = float(model.predict(latest_row)[0])
        y_std = float(y.std()) if len(y) > 5 else 0.05
        bound = max(0.03, 3.0 * y_std)
        pred_log_ret = float(np.clip(pred_log_ret, -bound, bound))
        return float(last_price * np.exp(pred_log_ret))


def get_candidate_models() -> list[BaseForecaster]:
    return [
        MovingAverageDriftForecaster(),
        ExponentialSmoothingForecaster(),
        ARIMAForecaster(),
        RandomForestReturnForecaster(),
        XGBoostReturnForecaster(),
    ]
