"""Small, explicit technical indicators."""

from __future__ import annotations

import pandas as pd


def sma(values: pd.Series, window: int) -> pd.Series:
    """Simple moving average that is NaN until a full window is available."""

    if window < 1:
        raise ValueError("window must be positive")
    return values.astype(float).rolling(window=window, min_periods=window).mean()
