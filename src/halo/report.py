"""Markdown and JSON report rendering for Phase 1 research."""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .data import order_feasibility


def json_safe(value: Any) -> Any:
    """Convert numpy/pandas values into strict-JSON-friendly Python values."""

    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def _pct(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value * 100:.{digits}f}%"


def _num(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _money(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"${value:,.{digits}f}"


def _prob(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _yes_no(value: bool) -> str:
    return "PASS" if value else "FAIL"


def _segment_labels(segments: dict) -> list[tuple[str, str]]:
    holdout = float(segments.get("holdout_fraction", 0.30))
    return [
        ("full", "Full sample"),
        ("train", f"Train ({1.0 - holdout:.0%})"),
        ("holdout", f"Holdout ({holdout:.0%})"),
    ]


def _segment_table(segments: dict) -> str:
    lines = [
        "| Segment | Period | Obs | Total return | CAGR | Vol | Sharpe | Sortino | Max DD | Calmar | Avg exposure | Ann. turnover |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    labels = _segment_labels(segments)
    for key, label in labels:
        m = segments[key]
        lines.append(
            "| {label} | {start} → {end} | {obs} | {ret} | {cagr} | {vol} | {sharpe} | {sortino} | {mdd} | {calmar} | {exp} | {turn} |".format(
                label=label,
                start=m["start"],
                end=m["end"],
                obs=m["n_obs"],
                ret=_pct(m["total_return"]),
                cagr=_pct(m["cagr"]),
                vol=_pct(m["volatility"]),
                sharpe=_num(m["sharpe"]),
                sortino=_num(m["sortino"]),
                mdd=_pct(m["max_drawdown"]),
                calmar=_num(m["calmar"]),
                exp=_pct(m["avg_exposure"], 1),
                turn=_num(m["annual_turnover"]),
            )
        )
    return "\n".join(lines)


def _stat_table(segments: dict) -> str:
    lines = [
        "| Segment | Sharpe t | p-value | PSR | Deflated prob. | Min TRL (obs) | Min TRL met | Trades | Win rate | Profit factor | Avg trade | Avg hold (days) |",
        "|---|---:|---:|---:|---:|---:|:---:|---:|---:|---:|---:|---:|",
    ]
    labels = _segment_labels(segments)
    for key, label in labels:
        m = segments[key]
        lines.append(
            "| {label} | {t} | {p} | {psr} | {deflated} | {mtrl} | {met} | {trades} | {win} | {pf} | {avgtr} | {hold} |".format(
                label=label,
                t=_num(m["sharpe_t"]),
                p=_num(m["sharpe_p"], 3),
                psr=_prob(m["psr"]),
                deflated=_prob(m["deflated_prob"]),
                mtrl=_num(m["min_track_record_obs"], 0),
                met="yes" if m["min_track_record_met"] else "no",
                trades=m["trade_count"],
                win=_pct(m["win_rate"], 1),
                pf=_num(m["profit_factor"]),
                avgtr=_pct(m["avg_trade_return"]),
                hold=_num(m["avg_holding_days"], 1),
            )
        )
    return "\n".join(lines)


def _benchmark_table(strategy_segments: dict, benchmark_segments: dict) -> str:
    lines = [
        "| Series | Segment | Period | Total return | CAGR | Vol | Sharpe | Max DD | Avg exposure |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    labels = [("full", "Full"), ("train", "Train"), ("holdout", "Holdout")]
    for key, label in labels:
        for name, segments in [
            ("Strategy", strategy_segments),
            ("BTC buy-and-hold", benchmark_segments),
        ]:
            m = segments[key]
            lines.append(
                f"| {name} | {label} | {m['start']} → {m['end']} | {_pct(m['total_return'])} | "
                f"{_pct(m['cagr'])} | {_pct(m['volatility'])} | {_num(m['sharpe'])} | "
                f"{_pct(m['max_drawdown'])} | {_pct(m['avg_exposure'], 1)} |"
            )
    return "\n".join(lines)


def _cost_stress_table(base_segments: dict, stress: dict) -> str:
    lines = [
        "| Scenario | Segment | Total return | CAGR | Sharpe | Max DD | PSR | Deflated prob. | Trades |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for scenario, segments in [
        ("Base costs", base_segments),
        (
            "Stressed costs",
            stress["segments"],
        ),
    ]:
        for key, label in [("full", "Full"), ("holdout", "Holdout")]:
            m = segments[key]
            lines.append(
                f"| {scenario} | {label} | {_pct(m['total_return'])} | {_pct(m['cagr'])} | "
                f"{_num(m['sharpe'])} | {_pct(m['max_drawdown'])} | {_prob(m['psr'])} | "
                f"{_prob(m['deflated_prob'])} | {m['trade_count']} |"
            )
    return "\n".join(lines)


def _sensitivity_table(rows: list[dict]) -> str:
    lines = [
        "| MA window | Train return | Train CAGR | Train Sharpe | Train max DD | Train PSR | Trades | Win rate |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            f"| {row['ma_window']} | {_pct(row['total_return'])} | {_pct(row['cagr'])} | "
            f"{_num(row['sharpe'])} | {_pct(row['max_drawdown'])} | {_prob(row['psr'])} | "
            f"{row['trade_count']} | {_pct(row['win_rate'], 1)} |"
        )
    return "\n".join(lines)


def _gates_table(gates: dict[str, bool]) -> str:
    lines = ["| Gate | Result |", "|---|---|"]
    for name, passed in gates.items():
        lines.append(f"| `{name}` | {_yes_no(passed)} |")
    return "\n".join(lines)


def _instrument_lines(instrument_info: dict | None, cfg: dict) -> list[str]:
    lines = ["## Instrument constraints (public Bybit filters)", ""]
    if not instrument_info:
        lines.extend(
            [
                "Instrument filters were not available for this run. "
                "Run `halo instrument-info` and rerun `halo research`.",
                "",
            ]
        )
        return lines

    filters = instrument_info.get("filters", {})
    lines.extend(
        [
            f"- **Symbol / status:** `{instrument_info.get('symbol')}` / `{instrument_info.get('status')}`",
            f"- **Source:** `{instrument_info.get('source')}` via `{instrument_info.get('base_url')}`",
            f"- **Fetched (UTC):** {instrument_info.get('fetched_at_utc')}",
            f"- **`minOrderAmt` (USDT):** {filters.get('min_order_amt')}",
            f"- **`minOrderQty` (BTC):** {filters.get('min_order_qty')}",
            f"- **`basePrecision`:** {filters.get('base_precision')}",
            f"- **`quotePrecision`:** {filters.get('quote_precision')}",
            f"- **`tickSize` (USDT):** {filters.get('tick_size')}",
            "",
        ]
    )

    rows = order_feasibility(
        instrument_info,
        position_fraction=float(cfg["position_fraction"]),
        fee_rate=float(cfg["fee_rate"]),
    )
    if rows:
        lines.extend(
            [
                "| Starting cash | Position fraction | Budget incl. entry fee | Est. entry notional | Min order amount | Meets minimum? |",
                "|---:|---:|---:|---:|---:|:---:|",
            ]
        )
        for row in rows:
            lines.append(
                f"| ${row['starting_cash']:.2f} | {row['position_fraction']:.1%} | "
                f"${row['budget_including_fee']:.3f} | ${row['estimated_entry_notional']:.3f} | "
                f"${row['min_order_amt']:.2f} | "
                f"{'yes' if row['meets_min_order_amt'] else 'NO'} |"
            )
        fifty = next(
            (row for row in rows if abs(row["starting_cash"] - 50.0) < 1e-9), None
        )
        if fifty is not None and not fifty["meets_min_order_amt"]:
            boundary = (
                "At this configuration, the $50 account's fee-inclusive entry estimate "
                f"(${fifty['estimated_entry_notional']:.3f}) is below the "
                f"{fifty['min_order_amt']:.2f} USDT public minimum; the $100 account "
                "clears it."
            )
        else:
            boundary = (
                "At this configuration, both the $50 and $100 entry estimates clear the "
                "public minimum."
            )
        lines.extend(
            [
                "",
                "The estimate follows the backtester's fee-inclusive sizing: the entry "
                "notional is the cash budget divided by `1 + fee_rate`. "
                f"{boundary} This is not a substitute for the live order check, "
                "account fee tier, or exchange rounding.",
                "",
            ]
        )
    return lines


def render_markdown(summary: dict) -> str:
    data = summary["data"]
    cfg = summary["backtest_config"]
    strategy = summary["strategy"]
    segments = summary["segments"]
    full = segments["full"]
    gates = summary["gates"]
    gate_result = gates["gates"]

    verdict_label = gates["verdict"]
    if verdict_label.startswith("PASS_RESEARCH"):
        verdict_text = "PASS — statistically significant and positive out of sample"
        verdict_note = "Eligible for the paper-trading phase, not for live trading."
    elif verdict_label.startswith("CONDITIONAL_PAPER_ONLY"):
        verdict_text = "CONDITIONAL — positive out of sample but below the 0.975 confidence bar"
        verdict_note = "Eligible only for further paper/research validation, not live trading."
    else:
        verdict_text = "FAIL — the pre-specified baseline does not clear the Phase 1 gates"
        verdict_note = "Do not deploy or paper-trade it as-is. A new hypothesis must be pre-specified on the train segment."

    stop_pct = cfg.get("stop_loss_pct")
    if stop_pct is None:
        sizing_line = (
            f"- **Position fraction:** `max_exposure` = **{cfg['position_fraction']:.1%} "
            "of equity** at entry (no fixed stop configured)."
        )
        stop_line = "- **Stop:** none; only the trend exit and final-bar liquidation apply."
    else:
        sizing_line = (
            f"- **Position fraction:** `min(max_exposure, risk_per_trade / stop_loss_pct)` = "
            f"`min({cfg['max_exposure']:.0%}, {cfg['risk_per_trade']:.1%} / {stop_pct:.0%})` "
            f"= **{cfg['position_fraction']:.1%} of equity** at entry."
        )
        stop_line = (
            f"- **Stop:** {stop_pct:.0%} below entry, checked against each candle's low; "
            "gap-through fills use the open with slippage."
        )

    current_years = full["n_obs"] / 365.0
    min_trl_obs = full["min_track_record_obs"]
    min_trl_years = min_trl_obs / 365.0 if min_trl_obs is not None else None
    benchmark_holdout = summary["benchmark"]["segments"]["holdout"]
    stress_holdout = summary["cost_stress"]["segments"]["holdout"]
    source_metadata = data.get("source_metadata") or {}
    source_line = "- **Source:** Bybit v5 public kline endpoint"
    if source_metadata.get("base_url"):
        source_line += f" via `{source_metadata['base_url']}`"

    stat_gates = [
        gate_result.get("sharpe_t_at_least_2", False),
        gate_result.get("psr_at_least_0_975", False),
        gate_result.get("deflated_prob_at_least_0_975", False),
        gate_result.get("minimum_track_record_met", False),
    ]
    stat_lead = (
        "Statistical confidence clears the 97.5% bar"
        if all(stat_gates)
        else "Statistical confidence is below the 97.5% bar"
    )

    n_trials = summary["research_config"]["n_trials"]
    if n_trials == 1:
        deflation_note = (
            "With one pre-specified baseline, `n_trials = 1`, so the deflated "
            "probability equals PSR."
        )
    else:
        deflation_note = (
            f"With `n_trials = {n_trials}`, the deflated probability applies a "
            "multiple-testing haircut to PSR."
        )

    feasibility_rows = order_feasibility(
        summary.get("instrument_info"),
        position_fraction=float(cfg["position_fraction"]),
        fee_rate=float(cfg["fee_rate"]),
    )
    fifty_row = next(
        (row for row in feasibility_rows if abs(row["starting_cash"] - 50.0) < 1e-9),
        None,
    )
    boundary_check_items: list[str] = []
    if fifty_row is not None and not fifty_row["meets_min_order_amt"]:
        boundary_check_items = [
            "Note the $50 boundary: the fee-inclusive entry estimate is "
            f"${fifty_row['estimated_entry_notional']:.3f}, below the "
            f"{fifty_row['min_order_amt']:.2f} USDT public minimum; use $100, adjust "
            "gross notional sizing, or do not trade."
        ]

    phase0_items = [
        "Confirm Bybit account and demo-trading availability from Nigeria directly, without VPNs.",
        "Read the account's actual spot fee tier and compare it with the 10 bps baseline / 15 bps stress assumption.",
        "Confirm at the account level that the intended risk-sized order clears `minOrderAmt` and obeys base precision and price tick.",
        *boundary_check_items,
        "Create separate read-only/demo keys only when paper trading begins; never enable withdrawals.",
        "Confirm tax/regulatory treatment for crypto trading in Nigeria with a qualified adviser.",
    ]
    phase0_lines = [f"{index}. {item}" for index, item in enumerate(phase0_items, 1)]

    lines = [
        "# Halo Phase 1 research report",
        "",
        f"**Generated:** {summary['generated_at_utc']}  ",
        "**Phase:** 1 — research and backtesting only. No API keys, no private endpoints, no orders.",
        "",
        "## Verdict",
        "",
        f"**{verdict_text}.** {verdict_note}",
        "",
        f"Raw label: `{verdict_label}`",
        "",
        _gates_table(gate_result),
        "",
        "The statistical test is not proof. It can miss look-ahead bias, fill assumptions,",
        "and regime change. Phase 1 never authorizes live trading.",
        "",
        "## Interpretation",
        "",
        f"- Full sample: **{_pct(full['total_return'])}** on {_money(cfg['initial_cash'])} "
        f"({_money(full['final_equity'])} final equity), {full['trade_count']} closed trades, "
        f"profit factor {_num(full['profit_factor'])}.",
        f"- Holdout: **{_pct(segments['holdout']['total_return'])}** "
        f"with Sharpe {_num(segments['holdout']['sharpe'])}; under stressed costs it is "
        f"**{_pct(stress_holdout['total_return'])}**. BTC buy-and-hold returned "
        f"**{_pct(benchmark_holdout['total_return'])}** in the same holdout window.",
        f"- {stat_lead}: PSR **{_prob(full['psr'])}**, "
        f"Sharpe t-stat **{_num(full['sharpe_t'])}**, minimum track record "
        f"**{_num(min_trl_obs, 0)} observations** "
        f"({_num(min_trl_years, 1)} years) versus **{full['n_obs']} observations** "
        f"({_num(current_years, 1)} years) available.",
        f"- The account-level return is small mainly because the position fraction is "
        f"**{cfg['position_fraction']:.1%}**. Raising size to chase return would raise the "
        "loss per stop in the same proportion.",
        "",
        "## Data",
        "",
        f"- **Instrument:** Bybit spot `{data['symbol']}`, `{data['interval']}` candles",
        source_line,
        f"- **Range:** {data['start']} → {data['end']} ({data['rows']} daily bars)",
        f"- **Missing UTC days:** {data['missing_dates']}",
        f"- **File:** `{data['path']}`",
        f"- **SHA-256:** `{data['sha256']}`",
        "- **Incomplete candles:** the current UTC day is excluded.",
        "",
        *_instrument_lines(summary.get("instrument_info"), cfg),
        "## Strategy specification (pre-specified, not tuned on the holdout)",
        "",
        "- **Signal:** long when the daily close is above its "
        f"{strategy['config']['ma_window']}-day simple moving average; flat otherwise.",
        "- **Execution:** signal from a closed candle is applied at the next candle's open.",
        "- **Direction:** long/flat spot only; no leverage, no shorting, no pyramiding.",
        sizing_line,
        stop_line,
        f"- **Costs:** {cfg['fee_rate'] * 10000:.1f} bps fee and {cfg['slippage_rate'] * 10000:.1f} bps "
        "slippage per side, charged on every entry and exit.",
        "- **Exit:** short exit signal at the next open, stop-loss intraday, or final-bar liquidation.",
        f"- **Starting capital:** {_money(cfg['initial_cash'])}",
        "",
        "## Strategy performance",
        "",
        _segment_table(segments),
        "",
        "## Statistical checks",
        "",
        _stat_table(segments),
        "",
        f"PSR and Deflated Prob. are shown as probabilities. {deflation_note} "
        "The 0.975 bar is a 97.5% confidence hurdle (roughly a one-sided 5% false-positive "
        "hurdle under normality), not a guarantee.",
        "",
        "## Benchmark: BTC buy-and-hold",
        "",
        _benchmark_table(segments, summary["benchmark"]["segments"]),
        "",
        "The strategy intentionally runs at a small fraction of equity, so its raw return and "
        "drawdown are not directly comparable to 100% buy-and-hold. Compare Sharpe and drawdown, "
        "and remember that a strategy must still justify its complexity after costs. "
        "Buy-and-hold pays entry costs and is marked to market; no exit cost is charged on the "
        "open benchmark position.",
        "",
        "## Cost stress",
        "",
        f"The stressed scenario uses **{summary['cost_stress']['config']['fee_rate'] * 10000:.1f} bps "
        f"fee + {summary['cost_stress']['config']['slippage_rate'] * 10000:.1f} bps slippage per side**.",
        "",
        _cost_stress_table(segments, summary["cost_stress"]),
        "",
        "## Train-only moving-average sensitivity",
        "",
        "The 50-day window is the pre-specified baseline. The other windows are diagnostic only: "
        "they use the train segment and were not used to choose the baseline or inspect the holdout.",
        "",
        _sensitivity_table(summary["train_sensitivity"]),
        "",
        "## Trade summary (full sample)",
        "",
        f"- Closed trades: **{full['trade_count']}**",
        f"- Win rate: **{_pct(full['win_rate'], 1)}**",
        f"- Profit factor: **{_num(full['profit_factor'])}**",
        f"- Average trade return: **{_pct(full['avg_trade_return'])}**",
        f"- Best / worst trade: **{_pct(full['best_trade'])} / {_pct(full['worst_trade'])}**",
        f"- Average holding period: **{_num(full['avg_holding_days'], 1)} days**",
        f"- Total fees paid: **{_money(full['total_fees'])}**",
        f"- Final equity: **{_money(full['final_equity'])}** from {_money(cfg['initial_cash'])}",
        "",
        "## What this does not prove",
        "",
        "- The Bybit history starts in 2021; it covers only one broad crypto cycle.",
        "- Daily OHLC stop fills are approximated from the candle low, not from an order book.",
        "- Exchange quantity/price rounding, minimum order checks, the account's real fee tier, "
        "and queue/market impact are not modeled; the public filters and a sizing check are "
        "shown above, but the actual account fee tier remains unverified.",
        "- Taxes, funding/withdrawal costs, downtime, and Nigerian access/compliance are not modeled.",
        "- Backtest results are not a promise of future returns.",
        "",
        "## Outstanding Phase 0 checks before any paper or live work",
        "",
        *phase0_lines,
        "",
        "## Files",
        "",
        f"- Equity curve: `{summary['files']['equity_curve']}`",
        f"- Trades: `{summary['files']['trades']}`",
        f"- Summary JSON: `{summary['files']['summary']}`",
        f"- Phase 0 checklist: `{summary['files']['phase0_checklist']}`",
        f"- Instrument filters: `{summary['files'].get('instrument_info', 'n/a')}`",
        "",
    ]
    return "\n".join(lines)


def write_report_outputs(
    out_dir: str | Path,
    summary: dict,
    *,
    equity_curve: pd.DataFrame,
    trades: pd.DataFrame,
) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / "phase1_report.md"
    json_path = out / "phase1_summary.json"
    equity_path = out / "equity_curve.csv"
    trades_path = out / "trades.csv"

    safe_summary = json_safe(summary)
    md_path.write_text(render_markdown(safe_summary), encoding="utf-8")
    json_path.write_text(json.dumps(safe_summary, indent=2), encoding="utf-8")
    equity_curve.to_csv(equity_path, index=False, date_format="%Y-%m-%d")
    trades.to_csv(trades_path, index=False, date_format="%Y-%m-%d")
    return {
        "report": str(md_path),
        "summary": str(json_path),
        "equity_curve": str(equity_path),
        "trades": str(trades_path),
    }
