"""Command-line entry points for Phase 0/1 research and Phase 2 paper trading.

Research commands use only public market data. Paper commands are dry-run by
default; ``--execute`` uses Bybit Demo Trading only via ``bybit_demo.py``.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .backtest import BacktestResult, run_backtest, run_buy_and_hold
from .bybit_demo import BybitDemoClient
from .config import BacktestConfig, ResearchConfig, StrategyConfig
from .data import (
    fetch_bybit_klines,
    fetch_instrument_info,
    load_candles,
    missing_dates,
    order_feasibility,
    save_candles,
    sha256_file,
)
from .paper import (
    PaperError,
    StateError,
    ensure_utc,
    load_state,
    paper_status_summary,
    run_paper_step,
)
from .report import write_report_outputs
from .strategy import trend_signal
from .validation import (
    evaluate_gates,
    evaluate_segments,
    run_cost_stress,
    run_train_sensitivity,
)

EMPTY_TRADES = pd.DataFrame(columns=["exit_date"])
DEFAULT_BASE_URL = "https://api.bybit.com"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="halo",
        description="Halo: research-only Bybit spot engine (Phase 0/1)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="Fetch public Bybit spot daily candles")
    fetch.add_argument("--symbol", default="BTCUSDT")
    fetch.add_argument("--interval", default="D", choices=["D"])
    fetch.add_argument("--start", default="2021-07-05")
    fetch.add_argument("--end", default=None)
    fetch.add_argument("--out", default="data/raw/btc_usdt_1d.csv")
    fetch.add_argument(
        "--base-url",
        default=os.environ.get("BYBIT_BASE_URL", DEFAULT_BASE_URL),
        help="Bybit public API base URL (default: https://api.bybit.com)",
    )
    fetch.add_argument("--force", action="store_true", help="Overwrite an existing CSV")

    instrument = sub.add_parser(
        "instrument-info",
        help="Fetch and save public Bybit spot instrument filters",
    )
    instrument.add_argument("--symbol", default="BTCUSDT")
    instrument.add_argument(
        "--out", default="data/raw/btcusdt_instrument.json"
    )
    instrument.add_argument(
        "--base-url",
        default=os.environ.get("BYBIT_BASE_URL", DEFAULT_BASE_URL),
        help="Bybit public API base URL (default: https://api.bybit.com)",
    )
    instrument.add_argument(
        "--force", action="store_true", help="Overwrite an existing JSON file"
    )

    research = sub.add_parser(
        "research", help="Run the pre-specified baseline and write a research report"
    )
    research.add_argument("--data", default="data/raw/btc_usdt_1d.csv")
    research.add_argument(
        "--instrument-info", default="data/raw/btcusdt_instrument.json"
    )
    research.add_argument("--out-dir", default="reports")
    research.add_argument("--initial-cash", type=float, default=100.0)
    research.add_argument("--max-exposure", type=float, default=0.20)
    research.add_argument("--risk-per-trade", type=float, default=0.01)
    research.add_argument(
        "--stop-loss",
        type=float,
        default=0.10,
        help="Stop distance as a decimal; use 0 to disable the stop",
    )
    research.add_argument("--ma-window", type=int, default=50)
    research.add_argument("--fee-rate", type=float, default=0.0010)
    research.add_argument("--slippage-rate", type=float, default=0.0005)
    research.add_argument("--holdout", type=float, default=0.30)
    research.add_argument("--trials", type=int, default=1)
    research.add_argument(
        "--no-sensitivity",
        action="store_true",
        help="Skip the train-only moving-average sensitivity diagnostic",
    )

    paper_step = sub.add_parser(
        "paper-step",
        help="Run one closed-candle paper step; dry-run unless --execute",
    )
    paper_step.add_argument("--state-dir", default="paper_state")
    paper_step.add_argument("--symbol", default="BTCUSDT")
    paper_step.add_argument(
        "--data",
        default=None,
        help="Optional cached daily-candle CSV for an offline dry run",
    )
    paper_step.add_argument(
        "--instrument-info",
        default=None,
        help="Optional instrument-info JSON (defaults to cached file for --data runs)",
    )
    paper_step.add_argument(
        "--base-url",
        default=os.environ.get("BYBIT_BASE_URL", DEFAULT_BASE_URL),
        help="Bybit public API base URL for market data (default: https://api.bybit.com)",
    )
    paper_step.add_argument("--initial-cash", type=float, default=100.0)
    paper_step.add_argument(
        "--execute",
        action="store_true",
        help="Place/reconcile orders on Bybit Demo Trading (requires demo keys in env)",
    )
    paper_step.add_argument(
        "--allow-late",
        action="store_true",
        help="Explicitly allow a late daily execution inside the execution window check",
    )
    paper_step.add_argument("--max-delay-minutes", type=float, default=60.0)
    paper_step.add_argument(
        "--now",
        default=None,
        help="ISO-8601 UTC time for offline dry-run only; rejected with --execute",
    )
    paper_step.add_argument("--json", action="store_true", dest="as_json")

    paper_status = sub.add_parser(
        "paper-status", help="Show persistent paper-trading state and trade count"
    )
    paper_status.add_argument("--state-dir", default="paper_state")
    paper_status.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _metadata_path(csv_path: Path) -> Path:
    return csv_path.with_suffix(".meta.json")


def _write_fetch_metadata(
    csv_path: Path,
    *,
    base_url: str,
    symbol: str,
    interval: str,
    requested_start: str,
    requested_end: str | None,
    frame: pd.DataFrame,
    missing_count: int,
) -> None:
    metadata = {
        "source": "bybit_v5_public_kline",
        "base_url": base_url,
        "symbol": symbol,
        "interval": interval,
        "requested_start": requested_start,
        "requested_end": requested_end,
        "fetched_at_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "rows": int(len(frame)),
        "start": str(frame["date"].iloc[0].date()),
        "end": str(frame["date"].iloc[-1].date()),
        "missing_utc_days": int(missing_count),
        "path": str(csv_path),
        "sha256": sha256_file(csv_path),
    }
    _metadata_path(csv_path).write_text(json.dumps(metadata, indent=2), encoding="utf-8")


def command_fetch(args: argparse.Namespace) -> int:
    out_path = Path(args.out)
    if out_path.exists() and not args.force:
        frame = load_candles(out_path)
        gaps = missing_dates(frame)
        print(
            f"Using existing {out_path}: {len(frame)} bars "
            f"{frame['date'].iloc[0].date()} -> {frame['date'].iloc[-1].date()}, "
            f"missing UTC days: {len(gaps)}"
        )
        return 0

    print(f"Fetching Bybit spot {args.symbol} {args.interval} from {args.base_url} ...")
    frame = fetch_bybit_klines(
        base_url=args.base_url,
        symbol=args.symbol,
        interval=args.interval,
        start_date=args.start,
        end_date=args.end,
    )
    saved = save_candles(frame, out_path)
    gaps = missing_dates(frame)
    _write_fetch_metadata(
        saved,
        base_url=args.base_url,
        symbol=args.symbol,
        interval=args.interval,
        requested_start=args.start,
        requested_end=args.end,
        frame=frame,
        missing_count=len(gaps),
    )
    print(
        f"Saved {saved}: {len(frame)} bars "
        f"{frame['date'].iloc[0].date()} -> {frame['date'].iloc[-1].date()}, "
        f"missing UTC days: {len(gaps)}"
    )
    return 0


def command_instrument_info(args: argparse.Namespace) -> int:
    out_path = Path(args.out)
    if out_path.exists() and not args.force:
        info = json.loads(out_path.read_text(encoding="utf-8"))
        print(f"Using existing {out_path}")
    else:
        print(
            f"Fetching Bybit spot {args.symbol} instrument filters "
            f"from {args.base_url} ..."
        )
        info = fetch_instrument_info(
            base_url=args.base_url,
            symbol=args.symbol,
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(info, indent=2), encoding="utf-8")
        print(f"Saved {out_path}")

    filters = info.get("filters", {})
    print(
        f"status={info.get('status')}, "
        f"minOrderAmt={filters.get('min_order_amt')}, "
        f"minOrderQty={filters.get('min_order_qty')}, "
        f"basePrecision={filters.get('base_precision')}, "
        f"tickSize={filters.get('tick_size')}"
    )
    return 0


def _write_phase0_checklist(
    path: Path,
    *,
    instrument_info: dict | None,
    backtest_config: BacktestConfig,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Phase 0 verification checklist",
        "",
        "Public filters can be checked without keys. Account eligibility, fee tier,",
        "demo access, and key safety require the user's live Bybit account and are",
        "intentionally not automated here. Do not use a VPN or restriction workaround.",
        "",
    ]

    if instrument_info:
        filters = instrument_info.get("filters", {})
        lines.extend(
            [
                "## Public endpoint checks completed",
                "",
                f"- **Source:** `{instrument_info.get('source')}` via `{instrument_info.get('base_url')}`",
                f"- **Fetched (UTC):** {instrument_info.get('fetched_at_utc')}",
                f"- **Symbol / status:** `{instrument_info.get('symbol')}` / `{instrument_info.get('status')}`",
                f"- **`lotSizeFilter.minOrderAmt` (USDT):** {filters.get('min_order_amt')}",
                f"- **`lotSizeFilter.minOrderQty` (BTC):** {filters.get('min_order_qty')}",
                f"- **`lotSizeFilter.basePrecision`:** {filters.get('base_precision')}",
                f"- **`lotSizeFilter.quotePrecision`:** {filters.get('quote_precision')}",
                f"- **`priceFilter.tickSize` (USDT):** {filters.get('tick_size')}",
                "",
                "### Baseline order-size check against public filters",
                "",
                "| Starting cash | Position fraction | Budget incl. entry fee | Est. entry notional | Min order amount | Meets minimum? |",
                "|---:|---:|---:|---:|---:|:---:|",
            ]
        )
        feasibility_rows = order_feasibility(
            instrument_info,
            position_fraction=backtest_config.position_fraction,
            fee_rate=backtest_config.fee_rate,
        )
        for row in feasibility_rows:
            lines.append(
                f"| ${row['starting_cash']:.2f} | {row['position_fraction']:.1%} | "
                f"${row['budget_including_fee']:.3f} | ${row['estimated_entry_notional']:.3f} | "
                f"${row['min_order_amt']:.2f} | "
                f"{'yes' if row['meets_min_order_amt'] else 'NO'} |"
            )
        fifty = next(
            (
                row
                for row in feasibility_rows
                if abs(row["starting_cash"] - 50.0) < 1e-9
            ),
            None,
        )
        if fifty is not None and not fifty["meets_min_order_amt"]:
            boundary_note = (
                "With this sizing, a $50 account's fee-inclusive entry budget produces "
                f"an estimated entry notional of ${fifty['estimated_entry_notional']:.3f}, "
                f"just below the {fifty['min_order_amt']:.2f} USDT public minimum. "
                "A $100 account clears it."
            )
        else:
            boundary_note = (
                "With this sizing, both the $50 and $100 entry estimates clear the "
                "public minimum."
            )
        lines.extend(
            [
                "",
                f"{boundary_note} This is an estimate; confirm the live order check and "
                "rounding with the account's actual fee tier.",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "## Public endpoint checks still needed",
                "",
                "- [ ] Run `halo instrument-info` and record Bybit spot `BTCUSDT` filters.",
                "",
            ]
        )

    lines.extend(
        [
            "## Public documentation and reachability checks (no keys used)",
            "",
            "- **Mainnet REST hosts:** Bybit v5 docs list `https://api.bybit.com` and `https://api.bytick.com` as mainnet endpoints. During this verification run, `api.bytick.com` served public data while `api.bybit.com` did not resolve in this environment.",
            "- **Demo Trading Service:** Bybit v5 docs confirm demo trading uses an independent demo account and REST host `https://api-demo.bybit.com`, created by switching a mainnet account to Demo Trading and generating a separate demo key (`https://bybit-exchange.github.io/docs/v5/demo`).",
            "- **Fee tier:** `GET /v5/account/fee-rate?category=spot&symbol=BTCUSDT` returns `takerFeeRate` and `makerFeeRate`, but requires authenticated account access (`https://bybit-exchange.github.io/docs/v5/account/fee-rate`). It was not called in this research phase.",
            "- **Sandbox limit:** `api-demo.bybit.com` did not resolve from this environment, so demo-account access and demo order checks must be verified from the user's own network and account.",
            "",
            "## Account and user checks",
            "",
            "- [x] User confirmed Bybit access from Nigeria works directly (no VPN).",
            "- [x] User confirmed Demo Trading access works and authorized Phase 2 paper-only validation against the Bybit demo API.",
            "- [x] User explicitly accepts the conditional paper-only verdict (`CONDITIONAL_PAPER_ONLY`, not live-ready).",
            "- [ ] Record the account's actual spot fee tier (maker/taker) for `BTCUSDT` and compare it with the 10 bps baseline / 15 bps stress assumptions. The build spec reports Non-VIP published spot rates of 10 bps maker / 10 bps taker, but the account-specific `BTCUSDT` rate is still unconfirmed; baseline assumptions remain in force until then.",
            "- [ ] Complete the account-level demo order check on the first paper execution: confirm `minOrderAmt`, base precision, price tick, and record the rounded quantity/price.",
            "- [x] User accepted demo/paper key policy: separate demo keys, trade-only (withdrawals disabled), IP-whitelisted, and stored only in environment variables outside the repo.",
            "- [x] User accepted responsibility for confirming tax/regulatory treatment for crypto trading in Nigeria with a qualified adviser.",
            "",
            "Paper-only demo trading may start once demo credentials are present in the environment (`BYBIT_DEMO_API_KEY` / `BYBIT_DEMO_API_SECRET`). Live trading remains prohibited: no live keys, mainnet private endpoints, or real orders.",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def command_research(args: argparse.Namespace) -> int:
    data_path = Path(args.data)
    candles = load_candles(data_path)
    gaps = missing_dates(candles)

    stop_loss = None if args.stop_loss == 0 else args.stop_loss
    backtest_config = BacktestConfig(
        initial_cash=args.initial_cash,
        max_exposure=args.max_exposure,
        risk_per_trade=args.risk_per_trade,
        stop_loss_pct=stop_loss,
        fee_rate=args.fee_rate,
        slippage_rate=args.slippage_rate,
    )
    strategy_config = StrategyConfig(ma_window=args.ma_window)
    research_config = ResearchConfig(
        symbol="BTCUSDT",
        interval="D",
        start_date=str(candles["date"].iloc[0].date()),
        holdout_fraction=args.holdout,
        periods_per_year=365.0,
        n_trials=args.trials,
    )

    signals = trend_signal(candles, strategy_config)
    result = run_backtest(candles, signals["signal"], backtest_config)
    segments = evaluate_segments(
        result,
        holdout_fraction=research_config.holdout_fraction,
        periods_per_year=research_config.periods_per_year,
        n_trials=research_config.n_trials,
    )
    benchmark_equity = run_buy_and_hold(candles, backtest_config)
    benchmark_result = BacktestResult(
        equity_curve=benchmark_equity,
        trades=EMPTY_TRADES.copy(),
        config=backtest_config,
    )
    benchmark_segments = evaluate_segments(
        benchmark_result,
        holdout_fraction=research_config.holdout_fraction,
        periods_per_year=research_config.periods_per_year,
        n_trials=research_config.n_trials,
        skip_first_return=False,
    )

    cost_stress = run_cost_stress(
        candles,
        strategy_config,
        backtest_config,
        holdout_fraction=research_config.holdout_fraction,
        periods_per_year=research_config.periods_per_year,
        n_trials=research_config.n_trials,
    )
    sensitivity = (
        []
        if args.no_sensitivity
        else run_train_sensitivity(
            candles,
            backtest_config,
            holdout_fraction=research_config.holdout_fraction,
            periods_per_year=research_config.periods_per_year,
            n_trials=research_config.n_trials,
        )
    )
    gates = evaluate_gates(segments, cost_stress, n_trials=research_config.n_trials)

    out_dir = Path(args.out_dir)
    metadata_path = _metadata_path(data_path)
    source_metadata = None
    if metadata_path.exists():
        source_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

    instrument_path = Path(args.instrument_info)
    instrument_info = None
    if instrument_path.exists():
        instrument_info = json.loads(instrument_path.read_text(encoding="utf-8"))

    files = {
        "report": str(out_dir / "phase1_report.md"),
        "summary": str(out_dir / "phase1_summary.json"),
        "equity_curve": str(out_dir / "equity_curve.csv"),
        "trades": str(out_dir / "trades.csv"),
        "phase0_checklist": str(out_dir / "phase0_checklist.md"),
        "instrument_info": str(instrument_path),
    }

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "phase": "Phase 1 research only; no API keys, private endpoints, or orders",
        "data": {
            "symbol": research_config.symbol,
            "interval": research_config.interval,
            "path": str(data_path),
            "sha256": sha256_file(data_path),
            "rows": int(len(candles)),
            "start": candles["date"].iloc[0].strftime("%Y-%m-%d"),
            "end": candles["date"].iloc[-1].strftime("%Y-%m-%d"),
            "missing_dates": int(len(gaps)),
            "source_metadata": source_metadata,
        },
        "instrument_info": instrument_info,
        "research_config": research_config.to_dict(),
        "strategy": {
            "name": "close_above_sma_long_flat",
            "config": strategy_config.to_dict(),
            "pre_specified": True,
        },
        "backtest_config": backtest_config.to_dict(),
        "segments": segments,
        "benchmark": {
            "name": "BTCUSDT buy-and-hold",
            "segments": benchmark_segments,
        },
        "cost_stress": cost_stress,
        "train_sensitivity": sensitivity,
        "gates": gates,
        "files": files,
    }
    _write_phase0_checklist(
        Path(files["phase0_checklist"]),
        instrument_info=instrument_info,
        backtest_config=backtest_config,
    )
    written = write_report_outputs(
        out_dir,
        summary,
        equity_curve=result.equity_curve,
        trades=result.trades,
    )

    def _pct(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.2%}"

    def _num(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.2f}"

    full = segments["full"]
    holdout = segments["holdout"]
    print("")
    print("=" * 78)
    print("HALO PHASE 1 RESEARCH SUMMARY")
    print("=" * 78)
    print(f"Data: {summary['data']['start']} -> {summary['data']['end']} ({summary['data']['rows']} bars)")
    print(f"Position fraction at entry: {backtest_config.position_fraction:.1%}")
    print(
        f"Full sample:   return {_pct(full['total_return'])}, CAGR {_pct(full['cagr'])}, "
        f"Sharpe {_num(full['sharpe'])}, max DD {_pct(full['max_drawdown'])}, "
        f"trades {full['trade_count']}, PSR {_pct(full['psr'])}"
    )
    print(
        f"Holdout:       return {_pct(holdout['total_return'])}, CAGR {_pct(holdout['cagr'])}, "
        f"Sharpe {_num(holdout['sharpe'])}, max DD {_pct(holdout['max_drawdown'])}, "
        f"trades {holdout['trade_count']}, PSR {_pct(holdout['psr'])}"
    )
    print(f"Verdict: {gates['verdict']}")
    print(f"Report: {written['report']}")
    print("=" * 78)
    return 0


def _load_paper_inputs(
    args: argparse.Namespace, now: datetime
) -> tuple[pd.DataFrame, dict]:
    if args.symbol != "BTCUSDT":
        raise PaperError("Phase 2 paper trading is restricted to BTCUSDT")
    if args.data:
        candles = load_candles(Path(args.data))
        if args.instrument_info:
            info_path = Path(args.instrument_info)
            if not info_path.exists():
                raise PaperError(f"Instrument info file not found: {info_path}")
            info = json.loads(info_path.read_text(encoding="utf-8"))
        else:
            cached = Path("data/raw/btcusdt_instrument.json")
            if cached.exists():
                info = json.loads(cached.read_text(encoding="utf-8"))
            else:
                info = fetch_instrument_info(
                    base_url=args.base_url, symbol=args.symbol
                )
    else:
        start = (pd.Timestamp(now) - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
        candles = fetch_bybit_klines(
            base_url=args.base_url,
            symbol=args.symbol,
            interval="D",
            start_date=start,
            now=pd.Timestamp(now),
        )
        info = fetch_instrument_info(base_url=args.base_url, symbol=args.symbol)
    if info.get("symbol") != args.symbol:
        raise PaperError(
            f"Instrument info symbol {info.get('symbol')!r} does not match {args.symbol!r}"
        )
    if info.get("status") != "Trading":
        raise PaperError(
            f"Bybit spot {args.symbol} is not Trading (status={info.get('status')!r})"
        )
    return candles, info


def _print_paper_result(result: dict) -> None:
    lines = [
        f"Paper step status: {result.get('status')}",
        f"Executed: {result.get('executed')}",
    ]
    if result.get("signal_date"):
        lines.append(
            f"Latest closed candle: {result['signal_date']} "
            f"signal={result.get('signal')} close={result.get('close')} "
            f"sma={result.get('sma')}"
        )
    if result.get("execution_date"):
        lines.append(f"Execution date: {result['execution_date']}")
    if result.get("action"):
        lines.append(f"Action: {result['action']} ({result.get('reason')})")
    if result.get("late_minutes"):
        lines.append(f"Late execution: {result['late_minutes']} minutes")
    if result.get("stop_file"):
        lines.append(f"Stop file: {result['stop_file']}")
    intent = result.get("intent") or result.get("pending_intent")
    if intent:
        lines.append(
            "Order intent: "
            f"{intent['side']} {intent['qty_str']} {intent.get('symbol', 'BTCUSDT')} "
            f"orderLinkId={intent['order_link_id']} reason={intent.get('reason')}"
        )
        lines.append(
            f"  reference_price={intent.get('reference_price')} "
            f"estimated_notional={intent.get('estimated_notional')}"
        )
    if result.get("state"):
        state = result["state"]
        lines.append(
            f"Paper state: cash=${state['cash']:.2f} qty={state['qty']:.8f} "
            f"entry={'yes' if state.get('entry') else 'no'} "
            f"trades={state['trade_count']} last_signal_date={state.get('last_processed_signal_date')}"
        )
    if result.get("message"):
        lines.append(result["message"])
    print("\n".join(lines))


def command_paper_step(args: argparse.Namespace) -> int:
    try:
        if args.execute and args.now:
            raise PaperError("--now is only allowed for offline dry runs, not with --execute")
        now = (
            ensure_utc(pd.Timestamp(args.now))
            if args.now
            else datetime.now(timezone.utc)
        )
        client = (
            BybitDemoClient.from_env(symbol=args.symbol) if args.execute else None
        )
        candles, info = _load_paper_inputs(args, now)
        backtest_config = BacktestConfig(initial_cash=args.initial_cash)
        strategy_config = StrategyConfig()
        result = run_paper_step(
            args.state_dir,
            candles,
            info,
            backtest_config,
            strategy_config,
            now_utc=now,
            client=client,
            execute=args.execute,
            allow_late=args.allow_late,
            max_delay_minutes=args.max_delay_minutes,
        )
    except PaperError as exc:
        print(f"FAIL CLOSED: {exc}")
        return 1
    if args.as_json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_paper_result(result)
    return 0


def command_paper_status(args: argparse.Namespace) -> int:
    try:
        state = load_state(args.state_dir)
    except StateError as exc:
        print(f"No usable paper state: {exc}")
        return 1
    summary = paper_status_summary(state)
    if args.as_json:
        print(json.dumps(summary, indent=2, default=str))
    else:
        entry = summary.get("entry")
        print(f"Mode: {summary['mode']} (live_ready={summary['live_ready']})")
        print(f"Symbol: {summary['symbol']}")
        print(
            f"Cash: ${summary['cash']:.2f}  Qty: {summary['qty']:.8f}  "
            f"Equity: ${float(summary.get('last_equity') or 0.0):.2f}"
        )
        print(
            f"Entry: {'open' if entry else 'flat'}  "
            f"stop={entry.get('stop_price') if entry else None}"
        )
        print(
            f"Last processed signal date: {summary['last_processed_signal_date']}  "
            f"pending intent: {'yes' if summary.get('pending_intent') else 'no'}"
        )
        print(
            f"Closed trades: {summary['trade_count']}  "
            f"Realized PnL: ${summary['realized_pnl']:.2f}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "fetch":
        return command_fetch(args)
    if args.command == "instrument-info":
        return command_instrument_info(args)
    if args.command == "research":
        return command_research(args)
    if args.command == "paper-step":
        return command_paper_step(args)
    if args.command == "paper-status":
        return command_paper_status(args)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
