import pandas as pd
import pytest

from halo.backtest import BacktestResult
from halo.config import BacktestConfig
from halo.validation import evaluate_gates, evaluate_segments, split_index


def make_equity_curve():
    dates = pd.date_range("2024-01-01", periods=10, freq="D", tz="UTC")
    returns = [0.0, 0.01, -0.02, 0.005, 0.01, -0.005, 0.004, 0.006, -0.01, 0.003]
    equity = 100 * pd.Series([1 + r for r in returns]).cumprod()
    return pd.DataFrame(
        {
            "date": dates,
            "equity": equity,
            "daily_return": returns,
            "turnover": [0.0] + [0.1] * 9,
            "exposure": [0.0] + [0.1] * 9,
            "cash": 90.0,
            "position_qty": 0.0,
            "close": 100.0,
        }
    )


def test_split_index():
    assert split_index(100, 0.30) == 70
    assert split_index(3, 0.30) == 2


def test_segments_split_dates_and_returns():
    curve = make_equity_curve()
    result = BacktestResult(
        equity_curve=curve,
        trades=pd.DataFrame(columns=["exit_date"]),
        config=BacktestConfig(),
    )
    segments = evaluate_segments(result, holdout_fraction=0.30)
    assert segments["split_index"] == 7
    assert segments["train"]["start"] == "2024-01-01"
    assert segments["train"]["end"] == "2024-01-07"
    assert segments["holdout"]["start"] == "2024-01-08"
    assert segments["holdout"]["end"] == "2024-01-10"
    assert segments["holdout"]["total_return"] == pytest.approx(
        (1 + 0.006) * (1 - 0.01) * (1 + 0.003) - 1
    )


def test_gates_never_authorize_live():
    flat = {
        "total_return": 0.0,
        "sharpe": None,
        "sharpe_t": None,
        "psr": None,
        "deflated_prob": None,
        "min_track_record_met": False,
        "n_obs": 10,
        "trade_count": 0,
    }
    segments = {"full": flat, "holdout": flat}
    cost = {"segments": {"holdout": flat}}
    gates = evaluate_gates(segments, cost)
    assert gates["live_ready"] is False
    assert gates["verdict"].startswith("FAIL")
    assert gates["paper_candidate"] is False
