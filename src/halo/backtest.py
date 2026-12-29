"""Deterministic, next-bar spot backtester.

Rules enforced here:
- A signal is computed from a closed candle and executed at the next candle's open.
- Only long/flat spot positions; no leverage, shorts, or pyramiding.
- Entry and exit fees and slippage are charged explicitly.
- A stop is checked against the candle low; gap-through fills use the open.
- At most one position is open at a time.
- Any position still open on the final bar is liquidated at that bar's close.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .config import BacktestConfig

TRADE_COLUMNS = [
    "trade_id",
    "entry_date",
    "exit_date",
    "entry_price",
    "exit_price",
    "qty",
    "entry_notional",
    "exit_notional",
    "entry_fee",
    "exit_fee",
    "fees",
    "pnl",
    "return_pct",
    "exit_reason",
    "stop_price",
    "holding_days",
    "bars_held",
]

EQUITY_COLUMNS = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "sma",
    "signal",
    "target_position",
    "position_qty",
    "cash",
    "equity",
    "exposure",
    "daily_return",
    "drawdown",
    "turnover",
    "fees_paid",
]


@dataclass
class BacktestResult:
    equity_curve: pd.DataFrame
    trades: pd.DataFrame
    config: BacktestConfig


def _empty_trades() -> pd.DataFrame:
    return pd.DataFrame(columns=TRADE_COLUMNS)


def _close_trade(
    *,
    qty: float,
    entry: dict,
    exit_price: float,
    exit_date: pd.Timestamp,
    exit_index: int,
    reason: str,
    config: BacktestConfig,
    trade_id: int,
) -> tuple[float, dict, float, float]:
    exit_notional = qty * exit_price
    exit_fee = exit_notional * config.fee_rate
    exit_proceeds = exit_notional - exit_fee
    pnl = exit_proceeds - entry["entry_total"]
    entry_total = entry["entry_total"]
    trade = {
        "trade_id": trade_id,
        "entry_date": entry["entry_date"],
        "exit_date": exit_date,
        "entry_price": entry["entry_price"],
        "exit_price": exit_price,
        "qty": qty,
        "entry_notional": entry["entry_notional"],
        "exit_notional": exit_notional,
        "entry_fee": entry["entry_fee"],
        "exit_fee": exit_fee,
        "fees": entry["entry_fee"] + exit_fee,
        "pnl": pnl,
        "return_pct": pnl / entry_total if entry_total > 0 else 0.0,
        "exit_reason": reason,
        "stop_price": entry["stop_price"],
        "holding_days": (exit_date - entry["entry_date"]).days,
        "bars_held": exit_index - entry["entry_index"],
    }
    return exit_proceeds, trade, exit_fee, exit_notional


def run_backtest(
    candles: pd.DataFrame,
    signals: pd.Series,
    config: BacktestConfig,
) -> BacktestResult:
    """Run the spot long/flat backtest and return equity curve and trades."""

    if candles.empty:
        raise ValueError("candles cannot be empty")
    frame = candles.sort_values("date").reset_index(drop=True).copy()
    if len(frame) < 2:
        raise ValueError("need at least two candles")
    if len(signals) != len(frame):
        raise ValueError("signals must be the same length as candles")

    signal_series = pd.Series(signals).reset_index(drop=True)
    if signal_series.isna().any():
        signal_series = signal_series.fillna(0)
    signal_series = signal_series.astype(int).clip(0, 1)
    sma_series = (
        frame["sma"].reset_index(drop=True)
        if "sma" in frame.columns
        else pd.Series([None] * len(frame))
    )

    cash = float(config.initial_cash)
    qty = 0.0
    entry: dict | None = None
    trade_id = 0
    trades: list[dict] = []
    rows: list[dict] = []
    prev_equity = cash
    peak = cash

    for i in range(len(frame)):
        row = frame.iloc[i]
        date = row["date"]
        open_price = float(row["open"])
        high_price = float(row["high"])
        low_price = float(row["low"])
        close_price = float(row["close"])

        # Use yesterday's close signal. On the first bar there is no signal.
        target = int(signal_series.iloc[i - 1]) if i > 0 else 0
        fee_today = 0.0
        traded_notional = 0.0

        # 1) Exit an existing position at the open when the target is flat.
        if qty > 0 and target == 0:
            exit_price = open_price * (1.0 - config.slippage_rate)
            proceeds, trade, exit_fee, exit_notional = _close_trade(
                qty=qty,
                entry=entry,  # type: ignore[arg-type]
                exit_price=exit_price,
                exit_date=date,
                exit_index=i,
                reason="signal",
                config=config,
                trade_id=trade_id,
            )
            trade_id += 1
            cash += proceeds
            fee_today += exit_fee
            traded_notional += exit_notional
            trades.append(trade)
            qty = 0.0
            entry = None

        # 2) Enter at the open when flat and the prior close wanted long.
        if qty == 0 and target == 1:
            exec_price = open_price * (1.0 + config.slippage_rate)
            budget = cash * config.position_fraction
            new_qty = budget / (exec_price * (1.0 + config.fee_rate))
            if new_qty > 0:
                notional = new_qty * exec_price
                fee = notional * config.fee_rate
                total_cost = notional + fee
                if total_cost > cash:
                    scale = cash / total_cost
                    new_qty *= scale
                    notional *= scale
                    fee *= scale
                    total_cost = cash
                cash -= total_cost
                qty = new_qty
                stop_price = (
                    exec_price * (1.0 - config.stop_loss_pct)
                    if config.stop_loss_pct is not None
                    else None
                )
                entry = {
                    "entry_date": date,
                    "entry_index": i,
                    "entry_price": exec_price,
                    "entry_notional": notional,
                    "entry_fee": fee,
                    "entry_total": total_cost,
                    "stop_price": stop_price,
                }
                fee_today += fee
                traded_notional += notional

        # 3) Check the stop against the bar's low. A gap below the stop fills at
        # the open, not at the stop price.
        if (
            qty > 0
            and entry is not None
            and entry["stop_price"] is not None
            and low_price <= entry["stop_price"]
        ):
            stop_price = entry["stop_price"]
            if open_price <= stop_price:
                exit_price = open_price * (1.0 - config.slippage_rate)
            else:
                exit_price = stop_price * (1.0 - config.slippage_rate)
            proceeds, trade, exit_fee, exit_notional = _close_trade(
                qty=qty,
                entry=entry,
                exit_price=exit_price,
                exit_date=date,
                exit_index=i,
                reason="stop",
                config=config,
                trade_id=trade_id,
            )
            trade_id += 1
            cash += proceeds
            fee_today += exit_fee
            traded_notional += exit_notional
            trades.append(trade)
            qty = 0.0
            entry = None

        # 4) Liquidate any remaining open position at the final close so every
        # trade has a realized result and the final equity includes exit costs.
        if i == len(frame) - 1 and qty > 0 and entry is not None:
            exit_price = close_price * (1.0 - config.slippage_rate)
            proceeds, trade, exit_fee, exit_notional = _close_trade(
                qty=qty,
                entry=entry,
                exit_price=exit_price,
                exit_date=date,
                exit_index=i,
                reason="end_of_data",
                config=config,
                trade_id=trade_id,
            )
            trade_id += 1
            cash += proceeds
            fee_today += exit_fee
            traded_notional += exit_notional
            trades.append(trade)
            qty = 0.0
            entry = None

        equity = cash + qty * close_price
        daily_return = equity / prev_equity - 1.0 if prev_equity > 0 else 0.0
        peak = max(peak, equity)
        drawdown = equity / peak - 1.0 if peak > 0 else 0.0
        exposure = (qty * close_price / equity) if equity > 0 else 0.0
        turnover = traded_notional / prev_equity if prev_equity > 0 else 0.0

        rows.append(
            {
                "date": date,
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "close": close_price,
                "sma": sma_series.iloc[i],
                "signal": int(signal_series.iloc[i]),
                "target_position": target,
                "position_qty": qty,
                "cash": cash,
                "equity": equity,
                "exposure": exposure,
                "daily_return": daily_return,
                "drawdown": drawdown,
                "turnover": turnover,
                "fees_paid": fee_today,
            }
        )
        prev_equity = equity

    equity_curve = pd.DataFrame.from_records(rows, columns=EQUITY_COLUMNS)
    trade_frame = pd.DataFrame.from_records(trades, columns=TRADE_COLUMNS)
    return BacktestResult(equity_curve=equity_curve, trades=trade_frame, config=config)


def run_buy_and_hold(
    candles: pd.DataFrame,
    config: BacktestConfig,
) -> pd.DataFrame:
    """Fully invested BTC buy-and-hold benchmark with the same entry costs."""

    if candles.empty:
        raise ValueError("candles cannot be empty")
    frame = candles.sort_values("date").reset_index(drop=True).copy()
    first_open = float(frame.iloc[0]["open"])
    exec_price = first_open * (1.0 + config.slippage_rate)
    qty = config.initial_cash / (exec_price * (1.0 + config.fee_rate))
    notional = qty * exec_price
    fee = notional * config.fee_rate
    cash = config.initial_cash - notional - fee

    rows = []
    prev_equity = config.initial_cash
    peak = config.initial_cash
    for _, row in frame.iterrows():
        close_price = float(row["close"])
        equity = cash + qty * close_price
        daily_return = equity / prev_equity - 1.0 if prev_equity > 0 else 0.0
        peak = max(peak, equity)
        drawdown = equity / peak - 1.0 if peak > 0 else 0.0
        rows.append(
            {
                "date": row["date"],
                "close": close_price,
                "position_qty": qty,
                "cash": cash,
                "equity": equity,
                "exposure": (qty * close_price / equity) if equity > 0 else 0.0,
                "daily_return": daily_return,
                "drawdown": drawdown,
                "turnover": (notional / config.initial_cash) if len(rows) == 0 else 0.0,
                "fees_paid": fee if len(rows) == 0 else 0.0,
            }
        )
        prev_equity = equity

    return pd.DataFrame.from_records(rows)
