import pandas as pd
import pytest

from halo.backtest import run_backtest, run_buy_and_hold
from halo.config import BacktestConfig


def make_candles(rows):
    return pd.DataFrame(
        [
            {
                "date": pd.Timestamp(day, tz="UTC"),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": 1.0,
                "turnover": 1.0,
            }
            for day, open_, high, low, close in rows
        ]
    )


def test_position_fraction_respects_both_caps():
    assert BacktestConfig(stop_loss_pct=0.10).position_fraction == pytest.approx(0.10)
    assert BacktestConfig(stop_loss_pct=0.05).position_fraction == pytest.approx(0.20)
    assert BacktestConfig(stop_loss_pct=None).position_fraction == pytest.approx(0.20)


def test_next_bar_execution_and_no_lookahead():
    candles = make_candles(
        [
            ("2024-01-01", 100, 101, 99, 100),
            ("2024-01-02", 102, 103, 101, 102.5),
            ("2024-01-03", 105, 106, 104, 105),
        ]
    )
    signals = pd.Series([1, 0, 0])
    cfg = BacktestConfig(
        initial_cash=100,
        max_exposure=0.20,
        risk_per_trade=0.01,
        stop_loss_pct=None,
        fee_rate=0,
        slippage_rate=0,
    )
    result = run_backtest(candles, signals, cfg)
    assert len(result.trades) == 1
    trade = result.trades.iloc[0]
    assert trade["entry_date"].strftime("%Y-%m-%d") == "2024-01-02"
    assert trade["exit_date"].strftime("%Y-%m-%d") == "2024-01-03"
    assert trade["entry_price"] == pytest.approx(102)
    assert trade["exit_price"] == pytest.approx(105)
    assert trade["pnl"] == pytest.approx(20 * (105 / 102 - 1))
    assert result.equity_curve["equity"].iloc[0] == pytest.approx(100)
    assert result.equity_curve["position_qty"].iloc[0] == 0


def test_stop_loss_uses_intraday_low():
    candles = make_candles(
        [
            ("2024-01-01", 100, 101, 99, 100),
            ("2024-01-02", 100, 101, 85, 90),
            ("2024-01-03", 90, 91, 89, 90),
        ]
    )
    signals = pd.Series([1, 0, 0])
    cfg = BacktestConfig(
        initial_cash=100,
        max_exposure=0.20,
        risk_per_trade=0.01,
        stop_loss_pct=0.10,
        fee_rate=0,
        slippage_rate=0,
    )
    result = run_backtest(candles, signals, cfg)
    assert len(result.trades) == 1
    trade = result.trades.iloc[0]
    assert trade["exit_reason"] == "stop"
    assert trade["entry_date"].strftime("%Y-%m-%d") == "2024-01-02"
    assert trade["exit_date"].strftime("%Y-%m-%d") == "2024-01-02"
    assert trade["entry_notional"] == pytest.approx(10)
    assert trade["pnl"] == pytest.approx(-1.0)


def test_gap_through_stop_fills_at_open():
    candles = make_candles(
        [
            ("2024-01-01", 100, 101, 99, 100),
            ("2024-01-02", 100, 101, 91, 95),
            ("2024-01-03", 80, 81, 79, 80),
        ]
    )
    signals = pd.Series([1, 1, 0])
    cfg = BacktestConfig(
        initial_cash=100,
        max_exposure=0.20,
        risk_per_trade=0.01,
        stop_loss_pct=0.10,
        fee_rate=0,
        slippage_rate=0,
    )
    result = run_backtest(candles, signals, cfg)
    trade = result.trades.iloc[0]
    # Entry at day 2 open (100), stop at 90; day 3 opens at 80 so gap fill is 80.
    assert trade["exit_reason"] == "stop"
    assert trade["exit_price"] == pytest.approx(80)
    assert trade["pnl"] == pytest.approx(-2.0)


def test_no_pyramiding_and_final_liquidation():
    candles = make_candles(
        [
            ("2024-01-01", 100, 101, 99, 100),
            ("2024-01-02", 100, 102, 99, 101),
            ("2024-01-03", 101, 103, 100, 102),
            ("2024-01-04", 102, 104, 101, 103),
        ]
    )
    signals = pd.Series([1, 1, 1, 1])
    cfg = BacktestConfig(
        initial_cash=100,
        max_exposure=0.20,
        risk_per_trade=0.01,
        stop_loss_pct=None,
        fee_rate=0,
        slippage_rate=0,
    )
    result = run_backtest(candles, signals, cfg)
    assert len(result.trades) == 1
    trade = result.trades.iloc[0]
    assert trade["entry_date"].strftime("%Y-%m-%d") == "2024-01-02"
    assert trade["exit_reason"] == "end_of_data"
    assert trade["exit_date"].strftime("%Y-%m-%d") == "2024-01-04"
    assert result.equity_curve["position_qty"].iloc[-1] == 0


def test_buy_and_hold_marks_first_close():
    candles = make_candles(
        [
            ("2024-01-01", 100, 111, 99, 110),
            ("2024-01-02", 110, 121, 109, 120),
        ]
    )
    cfg = BacktestConfig(fee_rate=0, slippage_rate=0)
    curve = run_buy_and_hold(candles, cfg)
    assert curve["equity"].iloc[0] == pytest.approx(110)
    assert curve["equity"].iloc[-1] == pytest.approx(120)
