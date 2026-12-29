# AGENT.md — Operating Instructions for Halo

This file applies to **every agent** with access to this repository: coding,
research, review, documentation, or automation agents. Read it before making
changes. Also read `APPENDIX.md` for architecture and `PROGRESS.md` for the
current state and next gates.

If a request appears to require breaking a rule below, stop and ask the user
instead of working around it.

## 1. Mission and current phase

Halo is a research project working toward an honest, auditable autonomous
trading engine for a small **Bybit spot** account. The long-term goal is to
learn whether a strategy has a real, cost-aware edge — not to force a backtest
to look profitable.

**Current phase: Phase 0/1 complete; Phase 2 paper-only demo engine implemented;
Phase 3 research/automation opened by user approvals on 2026-12-29.**

- The Phase 1 baseline verdict is `CONDITIONAL_PAPER_ONLY`.
- `live_ready` is `false`.
- The user authorized **paper-only** validation against the Bybit Demo Trading
  API (`https://api-demo.bybit.com`) on top of the frozen baseline.
- On 2026-12-29 the user explicitly approved **BTC+ETH spot research**,
  **volatility-targeted sizing** for new pre-registered candidates (within the
  caps in section 2), and a daily paper runner. GitHub Actions was preferred
  but US-hosted GitHub/VPS IPs are geo-blocked by Bybit (HTTP 403), so the
  active runner is a **local PC cron at 00:07 UTC** (`~/.config/halo/run-paper-daily.sh`).
  The frozen SMA(50) BTCUSDT baseline and its 10% sizing do not change.
- Private endpoints and order placement exist **only** in the demo-only paper
  path (`bybit_demo.py` + `paper.py`). There is **no live trading, no mainnet
  private endpoint, no real order placement, and no withdrawal code**. Keep it
  that way unless the user explicitly opens a later phase and completes the
  required gates.

## 2. Non-negotiable constraints

1. **User constraints:** Country **Nigeria**, capital **$50–100**, **spot only**,
   exchange **Bybit**.
2. **Allowed market:** `BTCUSDT` and `ETHUSDT` spot (ETH approved 2026-12-29),
   daily/swing horizon, long/flat, low turnover, no leverage. Do not add other
   altcoins, illiquid pairs, shorting, margin, futures, options, or pyramiding
   without explicit approval. Per-asset exposure ≤ 20% and total gross exposure
   ≤ 30% of equity for any new multi-asset/vol-targeted candidate; the frozen
   BTCUSDT baseline stays one-position, 10% sizing.
3. **No restriction bypass:** Never suggest or implement VPNs, fake residency,
   or anything that evades exchange or jurisdictional restrictions. Bybit
   availability from Nigeria must be verified by the user directly.
4. **Demo-only execution in Phase 2:** Private API use is restricted to the
   Bybit Demo Trading host `https://api-demo.bybit.com` through
   `bybit_demo.py`. Credentials must come from `BYBIT_DEMO_API_KEY` and
   `BYBIT_DEMO_API_SECRET` environment variables and must never be written to
   files, logs, state, or the repo. Never ask for real/mainnet keys. Do not add
   mainnet private endpoints, live order placement, withdrawal permissions, or
   live account mutation. Any non-demo endpoint must fail closed.
5. **No LLM/agent in the trading path:** Do not use LLM agents, FinRL, Qlib,
   TradingAgents, or similar frameworks to generate or execute orders.
6. **Keep costs near zero:** Do not add paid infrastructure, VPS, data feeds,
   or LLM spend before there is validated evidence.
7. **Be honest:** Never claim guaranteed profit, “makes money,” or statistical
   proof. A backtest pass is evidence, not proof. Report negative results and
   limitations plainly.
8. **Respect risk limits:** Do not raise position size, exposure, or risk per
   trade to inflate returns. The frozen baseline sizing is
   `min(max_exposure, risk_per_trade / stop_loss_pct)` = **10% of equity**.
   **Volatility-targeted sizing** is approved for new candidates pre-registered
   before testing, capped at **20% per asset** and **30% total gross exposure**
   of equity; pre-specify the vol estimate, lookback, target, cap, and rebalance
   cadence, and count every trial. These caps require a new explicit user
   approval to raise.
9. **Respect small-capital reality:** Public `BTCUSDT` spot `minOrderAmt` is
   **5 USDT**. The default $50 fee-inclusive entry is about `$4.995` and is
   below that minimum; $100 is about `$9.990`. Do not hide this issue. The
   paper engine sizes orders deterministically and must fail closed below the
   minimum; paper state defaults to an explicit **$100** allocation.
10. **Separate paper ledger from demo balance:** Track the paper allocation
    (`initial_cash`, cash, qty, trades) independently from the demo account's
    virtual balance. Use actual demo fills/fees for the ledger, and never treat
    the demo account's virtual funds as real capital or as the paper allocation.

## 3. Research and strategy integrity

- The baseline is **pre-specified**: long when daily close > SMA(50), flat
  otherwise; execute at the **next candle’s open**.
- Do not use future candles or same-bar close execution. Signals and
  indicators must be computed only from data available at that bar.
- The final **30%** of bars is the holdout. Do not tune parameters, filters, or
  thresholds on it. The moving-average sensitivity table is **train-only and
  diagnostic**; it must not be used to silently change the baseline.
- If you propose a new hypothesis, pre-specify it on the train segment, record
  the trial count (`n_trials`), and explain the multiple-testing implications.
  Do not retrofit a story after seeing holdout performance.
- Always model fees and slippage on entry and exit. The default is 10 bps fee +
  5 bps slippage per side; cost stress is 15 bps + 10 bps per side.
- Keep the deterministic accounting rules: one position, cash earns 0, stop
  checked against the daily low with gap-through fills at the open, final open
  position liquidated at the final close.
- Do not describe the strategy as “statistically proven.” Current full-sample
  PSR is 87.8%, Sharpe t-stat 1.17, and minimum track record is ~3,980
  observations versus 1,995 available.

## 4. Data rules

- Public market data only. Default base URL is `https://api.bybit.com`; use
  `--base-url` or `BYBIT_BASE_URL` for an alternate reachable host. Do not
  hardcode `https://api.bytick.com` as the default.
- The sandbox previously used `https://api.bytick.com` because
  `api.bybit.com` DNS was blocked there. Keep this as a documented override, not
  as a silent permanent change.
- Exclude the current incomplete UTC day from daily candles. Validate ascending
  timestamps, no duplicates, positive OHLC, and valid high/low relationships.
- Do not hand-edit cached CSVs, metadata, instrument JSON, or report numbers.
  Regenerate them with the CLI and keep provenance fields intact.
- Never commit secrets or `.env` files. `.venv/`, `.env`, and `paper_state/` are
  ignored. Demo API keys live only in the user's environment.
- The demo API host is fixed to `https://api-demo.bybit.com`; the public market
  data host rules above still apply to candles and instrument filters.
- Approved ETH data files: `data/raw/eth_usdt_1d.csv` (+ `.meta.json`) and
  `data/raw/ethusdt_instrument.json`. Keep BTC and ETH provenance separate.
- Active daily paper runner: local PC cron at 01:07 WAT (00:07 UTC) running
  `~/.config/halo/run-paper-daily.sh`, which sources `~/.config/halo/demo.env`
  (keys/Telegram token never in repo), runs `halo paper-step --state-dir
  paper_state --execute`, logs to `paper_state/daily.log`, and sends a Telegram
  status message. Paper state stays local in `paper_state/` (gitignored).
- `.github/workflows/paper-daily.yml` is kept manual-dispatch only for testing.
  US-hosted GitHub Actions runners get HTTP 403 from `api.bybit.com`
  (`ip is from the usa`), so GitHub Actions cannot run Bybit calls; the US VPS
  (`135.126.219.248`) is blocked the same way. Do not use VPN/proxy workarounds;
  only relocate to a permitted-region runner if cloud scheduling is required.
  Never point any workflow at mainnet.

## 5. Required workflow

1. Read `AGENT.md`, `APPENDIX.md`, `PROGRESS.md`, `README.md`, and the latest
   `reports/phase1_report.md` before substantive work.
2. Inspect existing files and preserve unrelated user work. Do not delete or
   overwrite generated artifacts unless the task requires regeneration.
3. Make the smallest coherent change. Keep functions deterministic, typed, and
   auditable.
4. Add or update tests for behavior changes. Network calls must be mocked in
   tests; tests must not require live APIs or API keys.
5. Run the full test suite:
   ```bash
   .venv/bin/pytest -q
   ```
6. If code, data, risk settings, or assumptions affect results, regenerate:
   ```bash
   .venv/bin/halo research --data data/raw/btc_usdt_1d.csv --out-dir reports
   ```
7. Update `PROGRESS.md` for meaningful progress, decisions, changed results, or
   new blockers. Update `APPENDIX.md` if architecture, commands, data flow, or
   formulas change. Update `README.md` and `reports/phase1_report.md` when
   user-facing results or instructions change.
8. Report exactly what changed, what commands ran, test results, and any
   unresolved limitations.

## 6. Common commands

```bash
.venv/bin/pytest -q

# Public data only
.venv/bin/halo fetch --start 2021-07-05 --out data/raw/btc_usdt_1d.csv
.venv/bin/halo instrument-info --out data/raw/btcusdt_instrument.json

# Alternate reachable host (sandbox example)
.venv/bin/halo fetch --base-url https://api.bytick.com \
  --start 2021-07-05 --out data/raw/btc_usdt_1d.csv --force
.venv/bin/halo instrument-info --base-url https://api.bytick.com \
  --out data/raw/btcusdt_instrument.json --force

# Research / report generation (offline; reads cached data)
.venv/bin/halo research --data data/raw/btc_usdt_1d.csv --out-dir reports

# Phase 2 paper-only (dry-run by default; offline dry-run with cached inputs)
.venv/bin/halo paper-step --data data/raw/btc_usdt_1d.csv \
  --instrument-info data/raw/btcusdt_instrument.json \
  --now 2026-12-22T00:05:00+00:00
.venv/bin/halo paper-status --state-dir paper_state

# Demo execution (only after exporting demo keys in the environment; never in files)
# export BYBIT_DEMO_API_KEY=...  BYBIT_DEMO_API_SECRET=...
# Run shortly after 00:00 UTC, within the 60-minute default window.
.venv/bin/halo paper-step --state-dir paper_state --execute

# Emergency stop: create paper_state/STOP (or ./STOP) to block new orders;
# it does not auto-sell. Remove it only after manual review.
```

Only Python 3.11+ standard library plus `pandas`, `numpy`, `requests`, `pybit`
(demo adapter only), and `pytest`. Do not add dependencies without updating
`pyproject.toml` and `requirements.txt` and explaining why.

## 7. Code and report standards

- Keep modules small and single-purpose. Respect the existing layout:
  `config`, `data`, `indicators`, `strategy`, `backtest`, `metrics`,
  `validation`, `report`, `cli`, plus the Phase 2 paper modules `paper` and
  `bybit_demo`.
- Use explicit validation and clear error messages for malformed data or
  invalid configuration.
- Preserve snapshot-style JSON output and deterministic report fields. Use
  `json_safe` where needed; do not leak NumPy/pandas scalars into JSON.
- Never remove or weaken tests or safety gates to make a run pass.
- Do not edit the original brief `t` unless the user explicitly asks.
- No heavy frameworks (Freqtrade, Jesse, NautilusTrader, Hummingbot) in the
  core engine unless the user explicitly approves a change in direction.
  Freqtrade may only be used later as an optional independent dry-run/backtest
  cross-check.
- `pybit` is used **only** through `bybit_demo.py`, which enforces the demo
  endpoint and env-only credentials. Do not call `pybit` private methods
  elsewhere, and never add live/mainnet execution. Paper behavior must remain
  deterministic, fail-closed, testable with mocked sessions, and idempotent via
  `orderLinkId`.
- Paper execution must honour the `STOP` kill-switch file in the state
  directory or working directory: it blocks new orders and never auto-sells.
  Do not bypass or silently remove it.
- On an order submission timeout/error, never resubmit blindly: query by
  `orderLinkId`, and if a previous submission attempt is still unresolved, fail
  closed for manual review.
- The external build specification's 1-hour SMA(20/50) idea is **not** the
  frozen baseline. Do not switch strategy, timeframe, or risk limits without an
  explicit user decision and pre-specified validation.

## 8. Stop and ask when

- A task would require live keys, private endpoints, real orders, withdrawals,
  leverage, shorting, or a non-spot product.
- A task would tune the baseline on the holdout or hide failed gates.
- A task would change the $50–100 risk constraints or bypass Bybit/Nigeria
  eligibility checks.
- The user asks for a result that contradicts the data; state the conflict and
  explain what additional evidence or validation would be needed.

## 9. Definition of done

A change is complete only when:

- The behavior is implemented and consistent with the constraints above.
- Relevant tests exist and `.venv/bin/pytest -q` passes.
- Generated reports/summary are regenerated when results are affected.
- `PROGRESS.md` reflects the new state, and `APPENDIX.md`/`README.md` are updated
  if architecture, commands, or public results changed.
- Phase 2 changes keep demo-only guards, fail-closed behavior, and mocked tests.
- The final response states the test result, artifacts, and remaining caveats.
