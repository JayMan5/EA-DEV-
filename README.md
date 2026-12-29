# Halo

Research and paper-only Bybit spot trading engine — **Phase 0/1 complete, Phase 2 paper-only**.

This repository contains a public-data fetch pipeline, a deterministic
long/flat backtester, statistical validation, a Phase 1 report, and a
**paper-only** execution loop against the Bybit Demo Trading API.

It has **no live trading, no mainnet private endpoints, no real order
placement, and no withdrawal code**. Demo execution is opt-in (`--execute`),
uses only `BYBIT_DEMO_API_KEY` / `BYBIT_DEMO_API_SECRET` from the environment,
and refuses any non-demo endpoint.

## Current Phase 1 result

- **Data:** Bybit spot `BTCUSDT`, daily candles, 2021-07-05 → 2026-12-21 (1,996 bars, no missing UTC days)
- **Pre-specified baseline:** long when close > 50-day SMA, flat otherwise; next-bar execution; 10% position fraction (1% risk / 10% stop, capped at 20% exposure); 10 bps fee + 5 bps slippage per side
- **Full sample:** +11.29%, CAGR 1.98%, Sharpe 0.50, max drawdown -8.84%, 56 trades, PSR 87.8%
- **Holdout (last 30%):** +0.97%, Sharpe 0.21, max drawdown -3.87%, 18 trades
- **Cost-stressed holdout:** +0.62%
- **BTC buy-and-hold holdout:** -53.31% (100% exposure; not directly comparable)
- **Public instrument filters:** `BTCUSDT` spot `minOrderAmt` 5 USDT, `minOrderQty` 0.000001 BTC, `basePrecision` 0.000001, `tickSize` 0.1 USDT
- **$50 boundary:** the default baseline's fee-inclusive 10% entry budget gives an estimated entry notional of about $4.995, just below the 5 USDT public minimum; $100 gives about $9.990 and clears it

**Verdict: conditional paper validation only.** The baseline is positive out of
sample and survives higher costs, but it is **not statistically proven**:
Sharpe t-stat 1.17, PSR 87.8%, and the minimum track record is about 3,980
observations versus 1,995 available. Do not deploy it live.

Read the full report: [`reports/phase1_report.md`](reports/phase1_report.md).
Public-filter findings and user/account verification status are in
[`reports/phase0_checklist.md`](reports/phase0_checklist.md).

## Phase 2 paper-only validation

The paper engine wraps the frozen baseline without changing its signal or risk
defaults:

- **Broker:** Bybit Demo Trading API only, `https://api-demo.bybit.com`, via the
  official `pybit` client. Any other endpoint is rejected.
- **Ledger:** starts from a separate `$100` paper allocation (not the demo
  account's virtual balance); actual demo fills, quantities, and fees update
  `paper_state/state.json` and `trades.csv`.
- **Sizing:** fee-inclusive 10% entry budget, deterministic rounding to
  `basePrecision`, and pre-submit `minOrderQty` / `minOrderAmt` checks. `$50`
  fails the 5 USDT minimum at default sizing; `$100` clears it.
- **Idempotency:** deterministic `orderLinkId` (`halo-YYYYMMDD-entry|exit`),
  pending intent persisted before submit, order status/execution reconciliation,
  and no duplicate submission on reruns.
- **Fail-closed guards:** rejects taker fees above the 15 bps stress ceiling,
  existing open orders for the symbol, insufficient demo balances, unknown order
  statuses, stale/missed daily schedules, and corrupt state. A `STOP` file in
  `paper_state/` or the working directory blocks new orders without auto-selling,
  and an ambiguous submit timeout is never blindly retried.
- **Stop handling:** checked on closed daily candles; a breach queues a market
  exit at the next UTC open. This can differ from the backtest's intrabar stop
  fill.
- **Status:** implemented and tested with mocked responses; not yet exercised
  against a real demo account because `api-demo.bybit.com` was unreachable from
  the build sandbox. Actual fee tier remains unrecorded.

Paper trading is **not** a promise of profit; backtests remain conditional and
`live_ready` stays `false`. Agent instructions for the first real demo
`--execute` run are in [`DEMO_FIRST_RUN.md`](DEMO_FIRST_RUN.md).

## Research expansion and daily automation (approved 2026-12-29)

- **Universe:** `BTCUSDT` + `ETHUSDT` spot research approved. ETH daily candles
  and instrument filters are cached in `data/raw/eth_usdt_1d.csv` and
  `data/raw/ethusdt_instrument.json` (same 2021-07-05 start, 0 missing days).
- **Sizing:** volatility-targeted sizing approved for new candidates
  pre-registered before testing, capped at **20% per asset / 30% total gross
  exposure**. The frozen SMA(50) baseline stays at 10% fixed sizing.
- **Automation:** the active daily runner is a local PC cron at 00:07 UTC
  (01:07 WAT) executing `~/.config/halo/run-paper-daily.sh` (runs `halo
  paper-step --execute` from `paper_state/`, logs to `paper_state/daily.log`,
  sends Telegram alerts). GitHub Actions (`.github/workflows/paper-daily.yml`)
  is manual-dispatch only: US-hosted GitHub runners receive HTTP 403 from
  Bybit, and the US VPS is blocked the same way. Cloud scheduling requires a
  permitted-region runner; no VPN/proxy workaround.
- No live/mainnet trading. `live_ready` remains `false`.

## Quick start

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# Fetch public daily candles (no API key required)
.venv/bin/halo fetch --start 2021-07-05 --out data/raw/btc_usdt_1d.csv

# Fetch public instrument filters (no API key required)
.venv/bin/halo instrument-info --out data/raw/btcusdt_instrument.json

# If api.bybit.com is unavailable in your environment, the alternate public
# Bybit host below was reachable from the sandbox:
# .venv/bin/halo fetch --base-url https://api.bytick.com --start 2021-07-05 --out data/raw/btc_usdt_1d.csv
# .venv/bin/halo instrument-info --base-url https://api.bytick.com --out data/raw/btcusdt_instrument.json

# Run the pre-specified baseline and write reports
.venv/bin/halo research --data data/raw/btc_usdt_1d.csv --out-dir reports

# Phase 2 offline dry run (no keys, no state written)
.venv/bin/halo paper-step \
  --data data/raw/btc_usdt_1d.csv \
  --instrument-info data/raw/btcusdt_instrument.json \
  --now 2026-12-22T00:05:00+00:00

# Tests
.venv/bin/pytest -q
```

Demo execution is separate and opt-in. Export demo keys only in your shell or
another secret manager, never in a file in this repo:

```bash
export BYBIT_DEMO_API_KEY=...
export BYBIT_DEMO_API_SECRET=...
# Run shortly after 00:00 UTC; default window is 60 minutes.
.venv/bin/halo paper-step --state-dir paper_state --execute
.venv/bin/halo paper-status --state-dir paper_state
```

`paper-step` defaults to dry-run. `--now` is only allowed for offline dry runs.
`paper_state/` is ignored by git and contains `state.json`, `trades.csv`, and an
append-only `journal.jsonl`. Use a new state directory if you want a different
paper allocation. Create `paper_state/STOP` (or `./STOP`) as an emergency kill
switch: it blocks new orders and does not auto-sell.

The default public API base URL is `https://api.bybit.com`. Override it with
`--base-url` or the `BYBIT_BASE_URL` environment variable. No API keys are used
for public candles or instrument filters. `halo research` reads
`data/raw/btcusdt_instrument.json` by default if present; override with
`--instrument-info`.

## What is enforced

- Signals are computed from closed candles and executed at the **next candle's open**.
- Spot long/flat only; no leverage, shorting, or pyramiding; one position at a time.
- Fees and slippage are charged on every entry and exit.
- Stops use the daily low; gap-through fills use the open with slippage.
- The final 30% of bars is held out. The baseline is pre-specified and not tuned on it.
- PSR, deflated probability, Sharpe t-stat, and minimum track record checks are reported.
- The cost-stress run raises fees/slippage to 15 bps + 10 bps per side.
- Moving-average sensitivity is **train-only** and diagnostic; it is not used to pick the baseline.
- Public Bybit instrument filters are saved and checked against the baseline order size.
- Paper execution is demo-only, env-key-only, idempotent, and fail-closed; it
  never authorizes live trading (`live_ready: false`).

## Layout

```text
src/halo/
  config.py       risk, cost, strategy, and research settings
  data.py         Bybit v5 public kline/instrument fetch, validation, order-size check
  indicators.py   SMA
  strategy.py     pre-specified close-above-SMA signal
  backtest.py     deterministic next-bar long/flat backtester
  metrics.py      performance, trade, PSR/DSR, t-stat, drawdown metrics
  validation.py   train/holdout split, cost stress, sensitivity, gates
  report.py       Markdown/JSON output
  paper.py        paper sizing/rounding, daily plan, state machine, ledger, reconciliation
  bybit_demo.py   demo-only Bybit adapter (env keys, fixed api-demo.bybit.com host)
  cli.py          `halo fetch`, `instrument-info`, `research`, `paper-step`, `paper-status`

data/raw/         cached public candles, fetch metadata, public instrument filters
reports/          Phase 1 report, summary JSON, trades, equity curve, Phase 0 checklist
paper_state/      local ignored paper state, trades, and journal (created by --execute)
tests/            offline tests for data, execution, metrics, validation, checklist, and paper demo path
```

## Next steps

1. Record the actual Bybit spot fee tier and complete the user-side demo
   verification in [`reports/phase0_checklist.md`](reports/phase0_checklist.md).
2. On the first demo `--execute` run, confirm the demo fee response, wallet
   parsing, order acceptance, rounded quantity, and execution/fee fields.
3. Run the frozen baseline paper-only over a meaningful forward sample; compare
   demo fills/fees with backtest assumptions. Treat errors or pending intents as
   review items, not retries.
4. Respect the $50 boundary: the default paper order is just below the 5 USDT
   public minimum. Use $100, adjust gross-notional sizing only through an
   explicit reviewed change, or do not trade.
5. Keep infrastructure/API/LLM spend near zero until there is evidence; no live
   keys or mainnet orders without a separate explicit approval and gates.

This is research software, not financial advice. Backtests are not a promise of
future returns.
