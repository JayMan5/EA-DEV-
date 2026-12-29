import math

import pandas as pd
import pytest

from halo.metrics import (
    compute_metrics,
    expected_max_sharpe,
    min_track_record_length,
    probabilistic_sharpe_ratio,
)


def test_known_checks():
    assert round(probabilistic_sharpe_ratio(0.1, 0.0, 100), 2) == 0.84
    assert round(min_track_record_length(0.1, 0.0)) == 273
    assert round(expected_max_sharpe(50, 0.5), 2) == 1.14


def test_drawdown_and_total_return():
    returns = pd.Series([0.10, -0.20, 0.05])
    metrics = compute_metrics(returns, initial_equity=1.0, periods_per_year=3)
    assert metrics["total_return"] == pytest.approx(1.1 * 0.8 * 1.05 - 1)
    assert metrics["max_drawdown"] == pytest.approx(-0.20)
    assert metrics["psr"] is not None
    assert 0.0 <= metrics["psr"] <= 1.0


def test_zero_volatility_is_handled():
    metrics = compute_metrics(pd.Series([0.001] * 100), initial_equity=1.0)
    assert metrics["sharpe"] is None
    assert metrics["psr"] is None
    assert metrics["deflated_prob"] is None
    assert metrics["verdict"] == "no evidence of edge"


def test_trade_stats_and_fees():
    returns = pd.Series([0.01, -0.005, 0.002, 0.003])
    trades = pd.DataFrame(
        [
            {"pnl": 2.0, "return_pct": 0.02, "holding_days": 5, "fees": 0.10},
            {"pnl": -1.0, "return_pct": -0.01, "holding_days": 3, "fees": 0.08},
        ]
    )
    metrics = compute_metrics(returns, trades=trades, initial_equity=100)
    assert metrics["trade_count"] == 2
    assert metrics["win_rate"] == pytest.approx(0.5)
    assert metrics["profit_factor"] == pytest.approx(2.0)
    assert metrics["avg_holding_days"] == pytest.approx(4.0)
    assert metrics["total_fees"] == pytest.approx(0.18)
    assert math.isfinite(metrics["total_return"])
