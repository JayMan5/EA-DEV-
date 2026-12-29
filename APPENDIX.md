# APPENDIX.md — Halo Architecture and Build Notes

This appendix explains how the current Phase 0/1 research engine is organized,
how data flows through it, how it was built, and where later phases can attach
without compromising the research rules in `AGENT.md`.

## 1. Scope and status

- **Project:** Halo, a research and paper-only Bybit spot trading engine.
- **Current version:** `0.1.0`.
- **Current phase:** Phase 0/1 complete; Phase 2 **paper-only** demo engine
  implemented on the frozen baseline. Awaiting user-side demo credentials and
  first execution/reconciliation checks.
- **Current verdict:** `CONDITIONAL_PAPER_ONLY`; `live_ready = false`.
- **Not present:** live/mainnet private endpoints, real order placement,
  withdrawals, live account state, leverage, shorting, or LLM trading agents.
- **Local environment:** Python `3.14.10` in `.venv`; `pandas 3.1.2`,
  `numpy 2.5.5`, `requests 2.34.2`, `pybit 5.18.0`, `pytest 9.2.0`. The package
  declares `requires-python >= 3.11`.

## 2. High-level architecture

```text
                    Bybit public v5 API
              (kline + instruments-info, no keys)
                              |
                              v
+------------------------+  +-----------------------------+
| data/raw/*.csv         |  | data/raw/*.json             |
| validated daily candles|  | instrument filters + query  |
| + .meta.json provenance|  | metadata                    |
+-----------+------------+  +--------------+--------------+
            |                              |
            v                              |
   +-------------------+                   |
   | indicators.py     |                   |
   | SMA               |                   |
   +---------+---------+                   |
             v                             |
   +-------------------+                   |
   | strategy.py       |                   |
   | pre-specified     |                   |
   | close > SMA long  |                   |
   +---------+---------+                   |
             | signal (next bar)           |
             v                             |
   +-------------------+    +---------------+
   | backtest.py       |    | config.py     |
   | next-open, fees,  |<---| risk / costs  |
   | slippage, stops   |    | / research    |
   +---------+---------+    +---------------+
             |
      equity curve + trades
             |
             v
   +-------------------+      +-------------------+
   | validation.py     |----->| metrics.py        |
   | split, stress,    |      | returns, risk,    |
   | sensitivity, gates|      | PSR/DSR, trades   |
   +---------+---------+      +-------------------+
             |
             v
   +-------------------+      +-------------------+
   | report.py         |----->| reports/          |
   | Markdown + JSON   |      | report, summary,  |
   | rendering         |      | CSV, checklist    |
   +-------------------+      +-------------------+

   cli.py orchestrates: `halo fetch`, `halo instrument-info`, `halo research`
```

Phase 2 adds a separate paper-only path around the frozen strategy:

```text
Bybit public candles + instrument filters
              |
              v
   paper.py: signal context -> deterministic plan/sizing
              |
              v
   paper_state/state.json (pending_intent saved before submit)
              |
              v
   bybit_demo.py: pybit HTTP(demo=True) -> https://api-demo.bybit.com
              |
              v
   order status + executions -> actual demo fills/fees
              |
              v
   paper_state/{state.json, trades.csv, journal.jsonl}
```

The design is intentionally small: pure calculation modules, explicit
configuration, deterministic output, and no network access during `research`.
Paper steps are dry-run by default; only `--execute` with demo env keys reaches
the demo API.

## 3. Module map

| Path | Responsibility | Key symbols |
|---|---|---|
| `src/halo/config.py` | Frozen dataclasses for backtest risk/costs, strategy, and research settings | `BacktestConfig`, `StrategyConfig`, `ResearchConfig` |
| `src/halo/data.py` | Bybit v5 public kline/instrument fetch, parsing, validation, metadata, order-size feasibility | `fetch_bybit_klines`, `parse_klines`, `fetch_instrument_info`, `parse_instrument_info`, `order_feasibility`, `validate_candles`, `missing_dates` |
| `src/halo/indicators.py` | Minimal technical indicators | `sma` |
| `src/halo/strategy.py` | Pre-specified close-above-SMA long/flat signal | `trend_signal` |
| `src/halo/backtest.py` | Deterministic next-bar spot backtester and buy-and-hold benchmark | `run_backtest`, `run_buy_and_hold`, `BacktestResult` |
| `src/halo/metrics.py` | Performance, risk, trade, and statistical-edge metrics | `compute_metrics`, `probabilistic_sharpe_ratio`, `expected_max_sharpe`, `min_track_record_length` |
| `src/halo/validation.py` | Train/holdout split, cost stress, train-only sensitivity, Phase 1 gates | `evaluate_segments`, `run_cost_stress`, `run_train_sensitivity`, `evaluate_gates` |
| `src/halo/report.py` | Markdown/JSON report and CSV export, strict JSON conversion | `render_markdown`, `write_report_outputs`, `json_safe` |
| `src/halo/paper.py` | Paper-only sizing/rounding, daily planning, state machine, ledger, reconciliation, fail-closed guards | `size_entry_order`, `size_exit_order`, `plan_daily_step`, `run_paper_step`, `summarize_executions`, `load_state`, `save_state` |
| `src/halo/bybit_demo.py` | Demo-only Bybit adapter; env credentials; fixed `api-demo.bybit.com` host; strict response/status/execution handling | `BybitDemoClient` |
| `src/halo/cli.py` | CLI entry point and orchestration | `main`, `command_fetch`, `command_instrument_info`, `command_research`, `command_paper_step`, `command_paper_status` |
| `tests/` | Offline unit tests for data, execution, metrics, validation, checklist, paper state machine, kill switch, ambiguous-timeout handling, and demo adapter | 38 tests |

## 4. Data pipeline

### Daily candles

- **Endpoint:** `GET /v5/market/kline?category=spot&symbol=BTCUSDT&interval=D&start=<ms>&limit=1000`.
- **Default host:** `https://api.bybit.com`.
- **Sandbox override:** `https://api.bytick.com` was reachable when
  `api.bybit.com` DNS failed. This is an override, not the code default.
- **Pagination:** forward from `start_date`; Bybit returns newest-first within a
  page, so `parse_klines` sorts ascending and de-duplicates. The next cursor is
  the page maximum timestamp plus one daily interval.
- **Incomplete candle rule:** the current UTC day is excluded
  (`date < today_start`). The cached run ends at `2026-12-21` UTC.
- **Validation:** required columns, UTC timestamps, strictly increasing order,
  no duplicates, positive OHLC, valid `high`/`low` relationships.
- **Storage:** `data/raw/btc_usdt_1d.csv` plus
  `data/raw/btc_usdt_1d.meta.json` with source host, requested range, fetch
  time, row count, gap count, and SHA-256.

Current cached sample:

| Property | Value |
|---|---|
| Symbol / interval | `BTCUSDT` / `D` |
| Range | `2021-07-05` → `2026-12-21` UTC |
| Rows | 1,996 |
| Missing UTC days | 0 |
| Candle SHA-256 | `cbfdadf266190d18cc4d6dfb3c148c918d569fe7caf1bdf17832ade88a7bb45b` |

Candle columns: `date, open, high, low, close, volume, turnover`.

### Instrument filters

- **Endpoint:** `GET /v5/market/instruments-info?category=spot&symbol=BTCUSDT`.
- **Saved artifact:** `data/raw/btcusdt_instrument.json`.
- **Normalized fields:** `min_order_amt`, `min_order_qty`, `base_precision`,
  `quote_precision`, `tick_size`, plus raw filter payload.
- **Fetched values:** `status=Trading`, `minOrderAmt=5 USDT`,
  `minOrderQty=0.000001 BTC`, `basePrecision=0.000001`,
  `quotePrecision=0.0000001`, `tickSize=0.1 USDT`.
- **Order-size check:** `order_feasibility` mirrors the backtester’s
  fee-inclusive sizing (`estimated notional = cash * position_fraction / (1 + fee_rate)`).
  At defaults, `$50 -> $4.995` (below 5 USDT minimum) and `$100 -> $9.990`
  (clears it).

## 5. Strategy and backtest model

### Baseline specification

- Long when the daily close is strictly above the 50-day simple moving average;
  flat otherwise.
- The signal uses only the current closed candle. The backtester applies it on
  the **next candle’s open**.
- Spot long/flat only; one position at a time; no pyramiding, leverage, or
  shorting.
- Any open position is liquidated at the final close so every trade is realized
  and final equity includes exit costs.

### Defaults

| Setting | Default |
|---|---:|
| `initial_cash` | `$100.00` |
| `max_exposure` | `20%` |
| `risk_per_trade` | `1%` |
| `stop_loss_pct` | `10%` |
| Position fraction | `min(0.20, 0.01 / 0.10) = 10%` |
| `fee_rate` | `10 bps` per side |
| `slippage_rate` | `5 bps` per side |
| `ma_window` | `50` |
| `holdout_fraction` | `30%` |
| `periods_per_year` | `365` |
| `n_trials` | `1` (pre-specified baseline) |

### Execution and accounting

- Entry price: next open with positive slippage.
- Entry budget: `cash * position_fraction`; quantity is sized so notional plus
  entry fee fits the budget.
- Exit on a flat signal: next open with negative slippage.
- Stop: checked against each candle’s low; if the open is already at/below the
  stop, the gap fill uses the open with slippage instead of the stop price.
- Costs: explicit entry and exit fees plus slippage on every fill.
- Cash earns 0; equity is cash plus marked-to-market position value.
- A stop can exit an entry on the same candle if the low breaches the stop.
- `run_buy_and_hold` invests 100% at the first open with entry costs, marks to
  market daily, and charges no exit cost on the still-open benchmark position.

Data outputs:

- `reports/equity_curve.csv`: date, OHLC, SMA, signal, target, position, cash,
  equity, exposure, daily return, drawdown, turnover, fees paid.
- `reports/trades.csv`: entry/exit dates and prices, quantity, notional, fees,
  PnL, return, exit reason, stop price, holding days/bars.

## 6. Metrics and validation

### Metrics

- Total return, final equity, CAGR, annualized volatility.
- Annualized Sharpe (`sqrt(365)` scaling), Sortino, max drawdown, longest
  underwater period, Calmar.
- Average exposure, exposure time, annualized turnover, total fees.
- Trade count, win rate, profit factor, average/best/worst trade return,
  average holding days.
- Skew and raw kurtosis (normal = 3) for PSR/DSR formulas.

### Statistical checks

- **PSR:** probability the true per-period Sharpe exceeds a benchmark, using
  skew and raw kurtosis (Bailey & López de Prado style).
- **Deflated probability:** when `n_trials > 1`, PSR against expected maximum
  Sharpe of `n_trials` worthless trials; with the single pre-specified baseline
  (`n_trials = 1`), it equals PSR.
- **Sharpe t-stat:** per-period Sharpe times `sqrt(n_obs)`; p-value is a normal
  two-sided approximation.
- **MinTRL:** observations needed to reach the configured confidence (default
  `0.95`) at the observed per-period Sharpe.
- **Threshold constants:** `REAL_PROB = 0.975`, `PROMISING_PROB = 0.80`,
  `MIN_OBS = 60`.

### Segments and gates

- Full sample, train (first 70%), holdout (last 30% of bars).
- Strategy returns exclude the first zero-return bar; buy-and-hold includes it.
- Trades are assigned to train/holdout by exit date for trade statistics.
- Cost stress reruns the same pre-specified strategy at 15 bps fee + 10 bps
  slippage per side.
- Moving-average sensitivity (`20, 50, 100, 200`) is **train-only and
  diagnostic**; it is not used to select the baseline or inspect holdout.
- Phase 1 gates check positive full/holdout/stress returns, positive holdout
  Sharpe, Sharpe t-stat >= 2, PSR and deflated probability >= 0.975, at least
  60 observations, MinTRL met, and at least 20 closed trades.
- `evaluate_gates` always returns `live_ready = false`; it only distinguishes
  research pass, conditional paper candidate, or fail.

## 7. CLI and generated artifacts

| Command | Network? | Purpose |
|---|---|---|
| `halo fetch` | Yes, public only | Fetch/validate/cache daily candles and metadata |
| `halo instrument-info` | Yes, public only | Fetch/save public spot instrument filters |
| `halo research` | No | Run baseline, validation, stress/sensitivity, gates, reports |
| `halo paper-step` | Dry-run: no (with `--data`), or public data fetch; `--execute`: demo API | Plan or execute one idempotent daily paper step; `--execute` requires env demo keys |
| `halo paper-status` | No | Show paper state summary and pending-intent status |

`halo research` reads `data/raw/btcusdt_instrument.json` by default if present;
override with `--instrument-info`. It writes:

- `reports/phase1_report.md` — human-readable verdict, tables, assumptions,
  instrument filters, limitations, outstanding checks.
- `reports/phase1_summary.json` — full machine-readable snapshot.
- `reports/equity_curve.csv` — daily strategy state.
- `reports/trades.csv` — closed trade ledger.
- `reports/phase0_checklist.md` — public-filter/doc/reachability findings and
  user/account verification status.

`halo paper-step` writes nothing in dry-run mode. With `--execute`, or when
reconciling a saved pending intent, it writes to `--state-dir` (default
`paper_state/`): `state.json`, `trades.csv`, and append-only `journal.jsonl`.
`--now` is allowed only for offline dry runs and is rejected with `--execute`.

## 8. Phase 2 paper-only engine

The Phase 2 engine is intentionally a small state machine around the frozen
baseline. It never changes the signal or risk defaults and never contacts a
mainnet private endpoint.

### Scope and credentials

- Market: `BTCUSDT` spot only; daily closed candles; long/flat; one position.
- Broker host: `https://api-demo.bybit.com` only, enforced in
  `BybitDemoClient.__init__` by rejecting any other `session.endpoint`.
- Credentials: read only from `BYBIT_DEMO_API_KEY` and
  `BYBIT_DEMO_API_SECRET`. Missing keys fail closed. Keys are never written to
  state, journal, logs, or the repo.
- Execution is opt-in with `--execute`; otherwise `paper-step` only plans.
- The paper ledger starts from an explicit `initial_cash` allocation (default
  `$100`) that is separate from the demo account's virtual balance. Actual demo
  fill prices, quantities, and fees update the paper ledger; the demo balance is
  checked only as a pre-submit sanity check (`USDT` for buys, `BTC` for sells).

### Sizing, rounding, and minimums

- Entry budget is `paper_cash * position_fraction` (default 10%), fee-inclusive
  using the baseline fee assumption when estimating quantity.
- Entry quantity is floored to `basePrecision`; pre-submit checks enforce
  `minOrderQty` and `minOrderAmt` using the latest closed candle close as the
  reference price. At defaults `$50` fails the 5 USDT minimum (`~$4.995`);
  `$100` clears it (`~$9.990`).
- Exit quantity is the held paper quantity floored to `basePrecision`, checked
  against `minOrderQty`/`minOrderAmt`. Residual unsold quantity is accepted only
  if it is at most one base precision step (dust); a larger residual fails
  closed.
- The entry stop price is `entry_avg_price * (1 - stop_loss_pct)` rounded to
  `tickSize`.
- Bybit spot market orders are sent with `category=spot`, `orderType=Market`,
  `marketUnit=baseCoin`, `timeInForce=IOC`, `isLeverage=0`, and a deterministic
  `orderLinkId` (`halo-YYYYMMDD-entry` or `halo-YYYYMMDD-exit`).

### Daily schedule and stop handling

- A closed UTC daily candle on date `S` plans an action for the next UTC day
  `S+1`; the run time's UTC date must equal `S+1`.
- Runs more than `max_delay_minutes` (default 60) after `00:00 UTC` fail closed
  unless `--allow-late` is passed and recorded in the journal.
- Missing daily candles, stale candle data, or an execution-day mismatch fail
  closed rather than skipping signals.
- The stop is evaluated on the latest closed candle low, and a breach queues a
  market exit at the next UTC day open. This differs from the backtester's
  intrabar stop-price fill; paper results use actual demo fills and are expected
  to differ. No resting exchange stop order is placed in Phase 2.
- Re-running the same closed candle is a no-op and never submits a duplicate
  order.

### State, reconciliation, and fail-closed checks

- `pending_intent` is persisted before submission, and `submission_attempted`
  is saved before the API call. Reconciliation checks open orders, then order
  history, then a terminal-status history query for
  `Cancelled,Rejected,Deactivated` so failed orders are not mistaken for missing
  orders. An order is never duplicated if the deterministic `orderLinkId`
  already exists. If a previous submission attempt is unresolved, the engine
  refuses to resubmit blindly and requires manual review.
- **Kill switch:** a `STOP` file in the state directory or working directory
  blocks new paper orders and planning (dry-run reports `halted`). It never
  auto-sells. In `--execute` mode it may still reconcile an already-existing
  order with `allow_submit=False`, but it will not place a new one. Remove
  `STOP` only after manual review.
- Filled orders are summarized from execution rows (`execQty`, `execPrice`,
  `execFee`, `feeCurrency`), supporting base-coin and quote-coin fees. Unknown
  fee currencies fail closed.
- Pre-submit checks fail closed on: taker fee outside `(0, 0.0015]` (the 15 bps
  stress ceiling), any existing open order for the symbol, or insufficient demo
  available balance for the intent.
- Rejected/cancelled orders leave the pending intent in place for review rather
  than resubmitting or silently clearing it. Unknown order statuses fail closed.
- State validation enforces `mode=bybit_demo`, `live_ready=false`, immutable
  `initial_cash`, non-negative cash/qty, consistent `qty`/`entry`, and a valid
  pending-intent shape.
- State files: `state.json` (authoritative snapshot), `trades.csv` (closed
  paper trades), `journal.jsonl` (append-only events: fee/balance checks, order
  planned/submitted/filled/pending/failed, signal processed). `paper_state/` is
  ignored by git.

### Commands

```bash
# Offline dry run using cached public inputs (no keys)
.venv/bin/halo paper-step --data data/raw/btc_usdt_1d.csv \
  --instrument-info data/raw/btcusdt_instrument.json \
  --now 2026-12-22T00:05:00+00:00

# Demo execution: export demo keys outside the repo first, run after 00:00 UTC
export BYBIT_DEMO_API_KEY=...
export BYBIT_DEMO_API_SECRET=...
.venv/bin/halo paper-step --state-dir paper_state --execute

# Inspect paper state
.venv/bin/halo paper-status --state-dir paper_state
```

### Current paper verification status

- Implemented and covered by mocked tests; `pybit.unified_trading.HTTP(demo=True)`
  was verified locally to target `https://api-demo.bybit.com`.
- Not yet verified against a real demo account from this sandbox because
  `api-demo.bybit.com` does not resolve here. The first user-side `--execute`
  run must confirm the demo fee response, demo wallet parsing, order acceptance,
  and execution/fee fields.
- Actual Bybit account fee tier remains unrecorded. The external build spec
  reports the account tier as Non-VIP with published standard spot rates of
  10 bps maker / 10 bps taker, while the account-specific `BTCUSDT` rate still
  needs confirmation via `GET /v5/account/fee-rate`. Baseline 10 bps / stress
  15 bps assumptions remain in force and the demo taker fee check enforces the
  15 bps ceiling.

## 9. How the project was built

1. **Problem framing:** started from the original brief in `t` and the user’s
   constraints: Nigeria, $50–100, Bybit spot only, no leverage or restriction
   bypass, zero/low spend.
2. **Repository study:** reviewed the requested repos
   (`awesome-claude-trading`, `quant-trading-math`, `awesome-chatgpt-trading`,
   `Hummingbot`) and surveyed adjacent tools. Borrowed next-bar/cost-aware
   backtest patterns, PSR/DSR/MinTRL checks, holdout discipline, and fail-closed
   safety ideas. Rejected heavy frameworks and LLM-driven trading systems for
   the core.
3. **Environment and data validation:** created the local `.venv`, installed
   lightweight dependencies, confirmed Bybit v5 public data access, discovered
   the sandbox DNS block on `api.bybit.com`, and used `https://api.bytick.com`
   through an override for local research fetches. Confirmed `BTCUSDT` daily
   history begins `2021-07-05` and that the current incomplete UTC day must be
   excluded.
4. **Implementation order:**
   - configuration dataclasses and position sizing;
   - public candle fetch/parse/validate/cache;
   - SMA indicator and pre-specified trend signal;
   - deterministic backtester and buy-and-hold benchmark;
   - metrics and statistical checks;
   - train/holdout split, cost stress, train-only sensitivity, gates;
   - Markdown/JSON/CSV reporting and CLI;
   - public instrument filters and order-size feasibility;
   - offline unit tests.
5. **Iterative corrections:** fixed early test issues around stop-loss/re-entry
   semantics, hardened zero-volatility handling in metrics, and added tests for
   next-bar execution, gap-through stops, final liquidation, PSR/DSR helpers,
   segment splitting, and instrument filters.
6. **Phase 1 run:** fetched 1,996 clean daily bars, ran the pre-specified
   baseline, generated the report, and recorded the conditional paper-only
   verdict. The $50 order-minimum boundary was found during the Phase 0 filter
   check and is now explicit in the report and checklist.
7. **Pre-paper verification pass (2026-12-23):** re-fetched public `BTCUSDT`
   spot filters (unchanged), confirmed Bybit v5 docs for the Demo Trading
   Service and authenticated spot fee-rate endpoint, documented sandbox
   reachability limits (`api-demo.bybit.com` unreachable), added checklist
   guidance for account-side evidence, and kept the conditional paper-only
   verdict with `live_ready = false`.
8. **Phase 2 paper-only implementation (2026-12-23):** added `paper.py` (sizing,
   rounding, daily plan, state machine, ledger, reconciliation) and
   `bybit_demo.py` (demo-only `pybit` adapter with env credentials and fixed
   demo host), added CLI `paper-step`/`paper-status`, declared `pybit>=5.18`, and
   added mocked tests for paper behavior and the demo adapter. `live_ready`
   remains `false`; no live/mainnet execution exists.
9. **External build spec review (2026-12-23):** reviewed
   `bybit-trading-bot-spec(1).md` against the frozen baseline. Adopted the
   `STOP` kill switch, explicit no-blind-resubmit guard on ambiguous submission
   timeouts, and the published Non-VIP 10/10 bps fee context (pending
   account-specific confirmation). Did not adopt the spec's 1h SMA(20/50)
   strategy, testnet/live modes, WebSocket layer, or new risk limits without a
   separate user decision.

### Key design decisions

- **Custom Python engine over a framework:** keeps logic small, inspectable,
  and reproducible; avoids operating heavy infrastructure for a $50–100 R&D
  account.
- **No Freqtrade in the core:** retained only as a possible later independent
  dry-run/backtest cross-check.
- **`pybit` demo-only adapter:** official `pybit` is used only in
  `bybit_demo.py` against `https://api-demo.bybit.com`, with env-only demo keys
  and explicit rejection of any other endpoint. No live integration exists.
- **No LLM agents in trading/execution:** agents may help developers, not place
  or size trades.
- **Pre-specified baseline:** the 50-day SMA choice is stated before seeing the
  holdout; sensitivity is diagnostic and train-only.
- **Fail-closed gates:** `live_ready` is hard-coded false in Phase 1.
- **External spec is advisory:** `bybit-trading-bot-spec(1).md` informs safety
  plumbing (kill switch, timeout handling, fee notes) but official Bybit docs
  and the frozen baseline take precedence; it does not authorize live trading or
  a strategy/timeframe change.

## 10. Known limitations and risks

- Only ~5.5 years of Bybit history; limited bull/bear regime coverage.
- Daily OHLC stop fills in the backtest are approximations, not order-book
  fills. In paper mode the stop is checked on closed daily candles and exits at
  the next UTC open, which can differ from the backtest stop-price path.
- Research still does not model exchange rounding, queue position, or market
  impact. Paper mode adds base-precision/tick rounding and minimum-order checks
  and uses actual demo fills/fees.
- The default $50 fee-inclusive entry is just below the public 5 USDT minimum
  order amount; $100 clears it. Paper sizing fails closed below the minimum.
- Demo API access from the sandbox remains unverified because
  `api-demo.bybit.com` does not resolve here; user-side demo verification and
  the actual account spot fee tier are still pending.
- The demo account's virtual balance is not the $100 paper allocation; only the
  paper ledger tracks that allocation, and demo liquidity/fills may differ from
  a small real account.
- Taxes, funding/withdrawal frictions, downtime, and regulatory treatment are
  not modeled; the sandbox cannot verify Nigeria-specific account or tax status.
- Statistical confidence is below the 97.5% gate; backtest results are not
  proof or a promise.
- `https://api.bytick.com` was used only as an environment-specific public-host
  workaround; the source default remains `https://api.bybit.com`.
- Phase 2 has not yet accumulated forward paper evidence; one pending-order
  failure or partial-fill cancellation requires manual review by design. An
  ambiguous submission timeout also halts automatic resubmission until reviewed.
- The external spec's proposed risk caps (20 USDT max order, 50 USDT max
  position, 5 USDT daily loss halt), WebSocket streaming, SQLite store, and
  1h SMA(20/50) strategy are not implemented; current defaults stay frozen at
  daily SMA(50) with 10% sizing and $100 paper allocation.

## 11. From paper to any future live discussion (not implemented)

- Run paper trading over a meaningful forward sample and compare demo fills,
  fees, and slippage with backtest assumptions.
- Add paper gates/monitoring and review operational incidents before any live
  discussion.
- Any live phase would require a separate explicit user approval and new safety
  review; no live keys, mainnet private endpoints, or real orders exist here.

## 12. Research expansion and daily automation (2026-12-29)

Explicit user approvals opened two research directions and one automation path;
the frozen BTCUSDT SMA(50) baseline is unchanged:

- **BTC+ETH spot research** — `data/raw/eth_usdt_1d.csv` (2,003 daily bars,
  2021-07-05 → 2026-12-28, 0 missing UTC days) and
  `data/raw/ethusdt_instrument.json` fetched from `https://api.bytick.com`.
- **Volatility-targeted sizing** — allowed only for candidates pre-registered
  before testing, capped at 20% per asset and 30% total gross exposure. The
  vol estimator, lookback, target, cap, and rebalance cadence must be written
  down first and every trial counted.
- **Daily paper runner** — `.github/workflows/paper-daily.yml`: 00:07 UTC cron
  plus `workflow_dispatch`; restores/commits `paper_state/` on the
  `paper-state` branch; uses `--execute --allow-late` (late runs record
  `late_minutes`); optional Telegram notification on every run. Keys come only
  from GitHub Actions secrets injected as env vars. GitHub cron can be delayed;
  a VPS cron (`halo paper-step --state-dir paper_state --execute --allow-late`)
  is the fallback.

Reproduce from scratch:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/halo fetch --base-url https://api.bytick.com \
  --start 2021-07-05 --out data/raw/btc_usdt_1d.csv --force
.venv/bin/halo instrument-info --base-url https://api.bytick.com \
  --out data/raw/btcusdt_instrument.json --force
.venv/bin/halo research --data data/raw/btc_usdt_1d.csv --out-dir reports
.venv/bin/pytest -q
```
