"""Pre-specified spot trend baseline."""

from __future__ import annotations

import pandas as pd

from .config import StrategyConfig
from .indicators import sma


def trend_signal(candles: pd.DataFrame, config: StrategyConfig) -> pd.DataFrame:
    """Return a close-based long/flat signal aligned to the input candles.

    A value of 1 means the daily close is above the moving average and the
    strategy wants to be long. The backtester applies this signal at the NEXT
    bar's open, so no same-bar look-ahead is introduced here.
    """

    if "date" not in candles.columns or "close" not in candles.columns:
        raise ValueError("candles must contain date and close columns")

    out = candles[["date", "close"]].copy()
    out["sma"] = sma(out["close"], config.ma_window)
    out["signal"] = (
        out["sma"].notna() & (out["close"].astype(float) > out["sma"])
    ).astype(int)
    return out
