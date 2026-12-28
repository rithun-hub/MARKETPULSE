"""Shared pytest fixtures for MARKETPULSE."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from database.schema import init_db


@pytest.fixture()
def temp_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test_marketpulse.db"
    init_db(db_path=db_path)
    return db_path


@pytest.fixture()
def sample_price_df() -> pd.DataFrame:
    """Deterministic 260-day OHLCV time series for testing charts and ML pipelines."""
    rng = np.random.default_rng(42)
    n = 260
    dates = pd.bdate_range(end=datetime(2026, 12, 20), periods=n)
    rets = rng.normal(0.0005, 0.012, size=n)
    closes = 100.0 * np.exp(np.cumsum(rets))
    opens = closes * (1.0 + rng.normal(0.0, 0.003, size=n))
    highs = np.maximum(opens, closes) * (1.0 + np.abs(rng.normal(0.004, 0.003, size=n)))
    lows = np.minimum(opens, closes) * (1.0 - np.abs(rng.normal(0.004, 0.003, size=n)))
    vols = rng.integers(100_000, 900_000, size=n).astype(float)
    df = pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols},
        index=dates,
    )
    df.index.name = "Date"
    return df
