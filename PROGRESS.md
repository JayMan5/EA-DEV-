# PROGRESS.md — Halo Project Status

**Last updated:** 2026-12-29  
**Latest Phase 1 report generated:** 2026-12-23T20:58:33+00:00 UTC (Phase 1 numbers unchanged; reproduced 2026-12-29 on baseline code)  
**Current phase:** Phase 0/1 complete; Phase 2 **paper-only** demo engine implemented, awaiting user-side demo verification/first execution; **BTC+ETH research, vol-targeted sizing, and GitHub Actions daily automation approved 2026-12-29**  
**Current verdict:** `CONDITIONAL_PAPER_ONLY` — positive out of sample, below the 0.975 statistical confidence bar; **not live-ready**.

This file is the running status log. Update it whenever meaningful work lands,
results change, a decision is made, or a blocker appears. Do not rewrite history
to make progress look cleaner; add dated notes.

## 1. Status at a glance

| Area | Status | Notes |
|---|---|---|
| Problem framing and constraints | Complete | Nigeria, $50–100, Bybit spot only; no leverage or restriction bypass |
| Repo/tool research | Complete | Custom lightweight Python engine selected over heavy frameworks |
| Local environment | Complete | `.venv`, Python 3.14.10; pandas/numpy/requests/pytest installed |
| Phase 0 public candle checks | Complete | Bybit v5 public data; 1,996 daily bars, 0 missing UTC days |
| Phase 0 public instrument filters | Complete | Re-verified 2026-12-23: `minOrderAmt=5 USDT`, `minOrderQty=0.000001`, `tickSize=0.1` |
| Phase 0 account-level checks | Partially complete | User confirmed Bybit access from Nigeria, Demo Trading access, conditional verdict, key policy, and tax/regulatory responsibility; **actual fee tier still pending** |
| Phase 1 baseline implementation | Complete | SMA(50), next-open, long/flat, fees/slippage/stops |
| Phase 1 validation and report | Complete | Full/train/holdout, cost stress, train-only sensitivity, gates |
| Automated tests | Complete | **38 passed** with `.venv/bin/pytest -q` on 2026-12-29 (local `.venv` rebuilt on disk; 38 passed on VPS Python 3.12 too) |
| Git baseline | Complete | `main` initialized; baseline commit + tag before Phase 3 work |
| ETH data (approved 2026-12-29) | Complete | `eth_usdt_1d.csv`: 2,003 bars 2021-07-05 → 2026-12-28, 0 missing days; filters `minOrderAmt=5`, `minOrderQty=0.00001`, `basePrecision=0.00001`, `tickSize=0.01` |
| Daily paper automation | Active on local PC cron | `~/.config/halo/run-paper-daily.sh` at 01:07 WAT / 00:07 UTC; Telegram alerts verified; GitHub Actions blocked by Bybit 403 on US runners (manual dispatch only in `.github/workflows/paper-daily.yml`); US VPS also 403 |
| Phase 2 paper-only broker | Implemented; verification pending | `paper.py` + `bybit_demo.py`, dry-run default, demo-only `--execute`, mock-tested; no real demo order yet |
| Live trading | **Prohibited in current phase** | No live/mainnet private endpoints, real keys, or real orders in repo |

## 2. Current Phase 1 results

Data: Bybit spot `BTCUSDT`, daily, **2021-07-05 → 2026-12-21 UTC**, 1,996 bars,
zero missing UTC days. Current incomplete UTC day excluded.

Baseline: close > SMA(50), next-open execution, 10% position fraction, 10%
stop-loss, 10 bps fee + 5 bps slippage per side.

| Metric | Full sample | Train (first 70%) | Holdout (last 30%) |
|---|---:|---:|---:|
| Period | 2021-07-05 → 2026-12-21 | 2021-07-05 → 2025-05-01 | 2025-05-02 → 2026-12-21 |
| Observations | 1,995 | 1,396 | 599 |
| Total return | +11.29% | +10.21% | +0.97% |
| CAGR | 1.98% | 2.58% | 0.59% |
| Sharpe | 0.50 | 0.59 | 0.21 |
| Max drawdown | -8.84% | -8.84% | -3.87% |
| Closed trades | 56 | 38 | 18 |
| Win rate | 23.2% | 21.1% | 27.8% |
| Profit factor | 1.66 | 1.66 | 1.64 |
| PSR | 87.8% | 87.5% | 60.7% |
| Deflated probability | 87.8% | 87.5% | 60.7% |
| Sharpe t-stat | 1.17 | 1.15 | 0.27 |
| MinTRL (observations) | 3,980 | 2,842 | 21,998 |
| MinTRL met? | No | No | No |

Additional checks:

- **Cost-stressed holdout** (15 bps fee + 10 bps slippage/side): **+0.62%**,
  Sharpe 0.14, max drawdown -4.05%, 18 trades.
- **BTC buy-and-hold holdout:** **-53.31%**, Sharpe -0.83, max drawdown -65.44%
  at 100% exposure; not directly comparable to the 10%-sized strategy.
- **Full-sample buy-and-hold:** +27.68%, Sharpe 0.35, max drawdown -76.61%.
- **Final equity:** $111.29 from $100.00; total fees $1.17.
- **Best / worst trade:** +53.96% / -10.22%; average holding 17.6 days.
- **Average exposure:** 5.7% of equity; annualized turnover 2.06.

### Gate status

| Gate | Result |
|---|---|
| `positive_full_return` | PASS |
| `positive_holdout_return` | PASS |
| `positive_holdout_sharpe` | PASS |
| `positive_cost_stress_holdout_return` | PASS |
| `sharpe_t_at_least_2` | FAIL |
| `psr_at_least_0_975` | FAIL |
| `deflated_prob_at_least_0_975` | FAIL |
| `at_least_60_observations` | PASS |
| `minimum_track_record_met` | FAIL |
| `at_least_20_closed_trades_full_sample` | PASS |

Interpretation: `paper_candidate = true`, `statistically_real = false`,
`live_ready = false`. The baseline is positive out of sample and survives
higher costs, but the available history is too short to prove the edge at the
chosen statistical bar.

## 3. Completed work log

### Research and design

- [x] Read the original brief `t` and recorded constraints.
- [x] Studied requested repositories and adjacent tools:
  `awesome-claude-trading`, `quant-trading-math`, `awesome-chatgpt-trading`,
  Hummingbot, plus Freqtrade/Jesse/NautilusTrader/vectorbt/backtesting.py and
  AI-trading frameworks.
- [x] Chose a small custom Python engine: deterministic, auditable, low cost.
- [x] Rejected LLM/agent execution paths, leverage, shorting, altcoins, VPNs,
  and heavy live infrastructure for the current phase.
- [x] Kept Freqtrade only as a possible later independent dry-run/backtest
  cross-check; no core dependency.

### Implementation

- [x] Created package metadata: `pyproject.toml`, `requirements.txt`,
  `.gitignore`, `README.md`, `src/halo/`.
- [x] Implemented configuration dataclasses and position sizing.
- [x] Implemented Bybit v5 public kline fetch, pagination, validation, caching,
  metadata, and SHA-256 provenance.
- [x] Implemented SMA indicator and pre-specified close-above-SMA signal.
- [x] Implemented deterministic next-bar backtester with fees, slippage,
  stop-loss, gap-through fills, one-position rule, and final liquidation.
- [x] Implemented buy-and-hold benchmark with entry costs.
- [x] Implemented return/risk/trade metrics plus PSR, DSR-style deflation,
  Sharpe t-stat, p-value, MinTRL, and drawdown/underwater diagnostics.
- [x] Implemented 70/30 split, cost stress, train-only MA sensitivity, and
  fail-closed Phase 1 gates (`live_ready=false`).
- [x] Implemented Markdown/JSON/CSV report generation and CLI commands
  (`fetch`, `instrument-info`, `research`).
- [x] Added public instrument filter fetch and baseline order-size feasibility
  check.
- [x] Added offline unit tests covering data parsing/validation, execution,
  stops/gaps, sizing, metrics, splits, gates, instrument filters, and checklist
  output.
- [x] Pre-paper public re-verification (2026-12-23): refreshed `BTCUSDT` spot
  filters via `https://api.bytick.com` (unchanged), checked official Bybit v5
  docs for Demo Trading Service (`api-demo.bybit.com`) and the authenticated
  spot fee-rate endpoint (`GET /v5/account/fee-rate`), documented sandbox
  reachability limits, and expanded the checklist with account-side evidence
  required before paper trading.
- [x] Implemented Phase 2 paper-only engine (`src/halo/paper.py`): fee-inclusive
  deterministic sizing, `basePrecision`/`tickSize` rounding, pre-submit
  `minOrderQty`/`minOrderAmt` checks ($50 fails, $100 passes), deterministic
  `orderLinkId`, closed-candle planning, stop/exit planning, persistent state +
  trades + append-only journal, pending-intent reconciliation, actual demo
  execution/fee summarization, and fail-closed guards (fee ceiling, open orders,
  demo balances, failed/unknown order status, schedule gaps, state integrity).
- [x] Implemented demo-only Bybit adapter (`src/halo/bybit_demo.py`) using
  `pybit.unified_trading.HTTP(demo=True)`, env-only credentials, fixed
  `https://api-demo.bybit.com` endpoint check, pagination, strict execution
  matching, and terminal-status history queries.
- [x] Added CLI `halo paper-step` (dry-run default; offline `--data`; `--execute`
  requires env demo keys and rejects `--now`) and `halo paper-status`; added
  mocked tests for paper behavior, CLI paper commands, and the demo adapter.
- [x] Declared `pybit>=5.18` in `pyproject.toml`/`requirements.txt` and ignored
  runtime `paper_state/` in `.gitignore`.
- [x] Updated `AGENT.md`, `APPENDIX.md`, `README.md`, and the generated Phase 0
  checklist for Phase 2 paper-only rules and user confirmations.
- [x] Reviewed the new external build spec (`bybit-trading-bot-spec(1).md`) and
  adopted only its safe plumbing pieces: `STOP` kill-switch file (blocks new
  orders, no auto-sell), explicit `submission_attempted` guard so an ambiguous
  submit timeout is never blindly retried, and the published Non-VIP 10/10 bps
  fee context (account-specific rate still unconfirmed). Did not adopt its 1h
  SMA(20/50) strategy, testnet/live modes, WebSocket layer, SQLite store, or new
  risk caps without a separate user decision.

### Phase 3 approvals and automation (2026-12-29)

- [x] User approved **BTC+ETH spot research** (no other altcoins without a new
  decision); fetched ETHUSDT daily candles and public instrument filters.
- [x] User approved **volatility-targeted sizing** for new pre-registered
  candidates, capped at 20% per asset / 30% total gross exposure; frozen
  baseline stays 10% fixed sizing.
- [x] User chose **free GitHub Actions** as the daily paper runner (VPS cron
  fallback). Added `.github/workflows/paper-daily.yml`: 00:07 UTC schedule +
  manual dispatch, restores/commits `paper_state/` on `paper-state` branch,
  uses `--execute --allow-late`, optional Telegram status/failure alerts.
- [x] Migrated runner attempts on 2026-12-29: pushed repo to private
  `JayMan5/EA-DEV-` branch `halo-paper` (default branch), verified Telegram
  alerts. GitHub Actions dry run failed with HTTP 403 from `api.bybit.com`
  (US runner geo-block); US VPS `135.126.219.248` failed the same way on
  `api-demo.bybit.com`. Removed the workflow schedule (`fd41800`) and kept
  local PC cron as active runner (`~/.config/halo/run-paper-daily.sh`,
  01:07 WAT = 00:07 UTC, logs `paper_state/daily.log`, Telegram alerts).
- [x] Rebuilt test environment on 2026-12-29; `38 passed`; `halo research`
  reproduced the Phase 1 numbers unchanged (only `generated_at_utc`/`files`
  metadata differ); dry-run `paper-step` works.
- [x] Initialized git `main` and committed the baseline (code unchanged).
- [x] Updated `AGENT.md`, `README.md`, `APPENDIX.md`, `PROGRESS.md` with the
  approvals and automation rules.
- [x] First demo `--execute` run (2026-12-29 21:38 UTC, late execution explicitly
  approved once by user): preflight passed (`maker=taker=0.001`, USDT=50,000,
  BTC=1.0, open orders=0); dry-run and execution status `processed` / `hold`
  (`signal=0`, close 49019.3 < SMA 55094.4, latest closed candle 2026-12-28,
  execution date 2026-12-29, `late_minutes=1298.08`); no order placed because
  strategy is flat; `paper_state/` created with `live_ready=false`,
  `pending_intent=null`. Actual order acceptance still unobserved until a signal
  fires.
- [ ] Add GitHub remote (private repo), push, and configure Actions secrets.
- [ ] Pre-register Phase 3 candidate hypotheses (BTC+ETH trend, vol-targeted
  sizing, exits) in the research log before testing; count every trial.

### Data and reports

- [x] Fetched public BTCUSDT daily candles through `https://api.bytick.com`
  (sandbox override because `api.bybit.com` DNS was blocked).
- [x] Fetched public BTCUSDT spot instrument filters; saved
  `data/raw/btcusdt_instrument.json`.
- [x] Ran baseline research and generated all report artifacts.
- [x] Added `AGENT.md`, `APPENDIX.md`, and `PROGRESS.md` (this file).

## 4. Artifacts

| Artifact | Purpose |
|---|---|
| `AGENT.md` | Operating rules for all agents working in the repo |
| `APPENDIX.md` | Architecture, formulas, build notes, design decisions, limitations |
| `PROGRESS.md` | Current status, results, blockers, and next steps |
| `README.md` | User-facing quick start and current verdict |
| `reports/phase1_report.md` | Full Phase 1 report and interpretation |
| `reports/phase1_summary.json` | Machine-readable full result snapshot |
| `reports/equity_curve.csv` | Daily strategy state and equity |
| `reports/trades.csv` | Closed trade ledger |
| `reports/phase0_checklist.md` | Public filter results + remaining account checks |
| `data/raw/btc_usdt_1d.csv` | Cached validated daily candles |
| `data/raw/btc_usdt_1d.meta.json` | Candle fetch provenance and hash |
| `data/raw/btcusdt_instrument.json` | Public spot instrument filters |

Commands used to verify current state:

```bash
.venv/bin/pytest -q
.venv/bin/halo research --data data/raw/btc_usdt_1d.csv --out-dir reports
.venv/bin/halo paper-step --data data/raw/btc_usdt_1d.csv \
  --instrument-info data/raw/btcusdt_instrument.json \
  --now 2026-12-22T00:05:00+00:00
```

Current test result: **38 passed**.

## 5. Important findings and decisions

- **No edge is proven yet.** Positive holdout and cost-stress results are
  encouraging but PSR 87.8%, t-stat 1.17, and MinTRL ~3,980 vs 1,995 available
  fail the 0.975 confidence gate.
- **$50 is below the practical order minimum at default sizing.** With the
  fee-inclusive 10% entry budget, estimated entry notional is `$4.995`, just
  below the public 5 USDT `minOrderAmt`. At $100 it is `$9.990` and clears.
- **Sensitivity is diagnostic only.** Train-only MA(100/200) looked better than
  MA(50), but the baseline was not changed after seeing holdout or sensitivity;
  changes to the hypothesis require a new pre-specified test and trial count.
- **Costs matter and are modeled.** Baseline and stress assumptions are both
  reported; do not evaluate raw price returns in isolation.
- **Phase 2 is paper-only and demo-only.** Private API use is restricted to
  `https://api-demo.bybit.com` via `bybit_demo.py`, with demo credentials from
  environment variables. No live keys, mainnet private endpoints, real orders,
  or withdrawals exist. Paper steps are dry-run unless `--execute` is passed.
- **Paper ledger is separate from demo balance.** The paper state starts from an
  explicit `$100` allocation and applies actual demo fills/fees; demo virtual
  funds are used only as a pre-submit balance sanity check.
- **Paper stop timing differs from the backtest.** The paper loop checks stops
  on closed daily candles and exits at the next UTC open (no resting exchange
  stop order); the backtest uses intrabar stop-price fills. Paper results are
  expected to differ and are measured from actual demo fills.
- **Demo behavior remains unverified from this sandbox.** `pybit` `demo=True`
  was confirmed to target `https://api-demo.bybit.com`, but that host does not
  resolve here. The first user-side `--execute` run must confirm fee response,
  wallet parsing, order acceptance, and execution/fee fields.
- **$50 remains below the practical minimum at default sizing.** Paper sizing
  now fails closed on `minOrderAmt`; use $100 or make an explicit reviewed
  sizing change.
- **External build spec is advisory, not a baseline change.** It reports
  Non-VIP published spot fees of 10 bps maker / 10 bps taker (account-specific
  `BTCUSDT` still needs confirmation) and proposes a separate 1h SMA(20/50)
  strategy, 20/50/5 USDT risk caps, testnet/live environments, WebSocket
  streaming, and SQLite storage. None of those change the frozen daily SMA(50)
  paper baseline unless the user explicitly decides to open a new phase.
- **Kill switch and timeout guard are in place.** `paper_state/STOP` (or `./STOP`)
  blocks new paper orders without auto-selling; an ambiguous submit timeout
  persists `submission_attempted` and refuses automatic resubmission.

## 6. Open issues and blockers

| Item | Owner | Impact |
|---|---|---|
| Confirm actual Bybit spot fee tier (maker/taker) | Done (demo) | Demo account returned maker=0.001 / taker=0.001 on 2026-12-29; live account-specific tier remains unverified (live trading not enabled) |
| First user-side demo `--execute` verification | Done (2026-12-29) | Auth, fee (10/10 bps), wallet parse, open-order check, and hold step verified; actual order acceptance/fill/qty rounding remains to be observed when signal fires |
| Confirm account-level demo order clears `minOrderAmt` at intended capital ($100) | User | $50 fails at default sizing; $100 clears |
| Statistical confidence below 0.975; MinTRL ~3,980 observations | Project | Baseline should not be treated as proven |
| Only ~5.5 years of Bybit history, one broad crypto cycle | Project | Regime risk remains untested |
| Daily OHLC stop fills; paper stop exits next UTC open, no resting exchange stop order | Project | Paper/backtest/live fills will differ |
| Sandbox DNS blocks `api.bybit.com` and `api-demo.bybit.com`; alternate public host used | Environment | Keep documented override; demo access/order checks remain user-side |
| Taxes, funding/withdrawal frictions, downtime, and Nigerian compliance | User / future phase | Not modeled; user accepted responsibility for tax/regulatory confirmation. External spec flags third-party claims about Nigeria registration/telecom blocking; verify against official sources |
| Decide whether to adopt external spec risk caps (20 USDT order / 50 USDT position / 5 USDT daily-loss halt), WebSockets/SQLite, or testnet/live modes | User | Current paper defaults stay frozen; no live mode exists |
| No live trading approval | Project | Live remains prohibited; separately gated after paper evidence |

## 7. Next steps

### Priority 0 — user-side demo verification

1. Record the actual Bybit spot fee tier and compare with 10 bps baseline /
   15 bps stress assumptions.
2. Export `BYBIT_DEMO_API_KEY` and `BYBIT_DEMO_API_SECRET` outside the repo and
   run the first `halo paper-step --state-dir paper_state --execute` shortly
   after 00:00 UTC (within the 60-minute window).
3. Confirm the demo fee response, wallet parsing, order acceptance, rounded
   quantity/price, and execution/fee fields; treat any failure or pending intent
   as a manual-review item rather than retrying blindly.

### Priority 1 — forward paper validation

- Run the frozen baseline paper-only over a meaningful forward sample using
  `halo paper-step` / `halo paper-status`.
- Compare actual demo fills, fees, and slippage with backtest assumptions.
- Keep the research engine untouched/version changes explicitly so the frozen
  baseline remains reproducible.
- Add paper monitoring/gates only if they do not alter the frozen strategy.

### Priority 2 — evidence before any live discussion

- Accumulate forward paper evidence and resolve operational incidents.
- Require a separate, explicit live-readiness review; `live_ready` remains
  false until then. No real keys or mainnet orders without explicit approval.

## 8. Change log

| Date | Change |
|---|---|
| 2026-12-22/23 | Completed Phase 0/1 research engine: public Bybit candles/filters, deterministic backtester, metrics/validation, reports, 20 tests, and conditional paper-only verdict. |
| 2026-12-23 | Added `AGENT.md` operating rules, `APPENDIX.md` architecture/build notes, and this `PROGRESS.md`; refreshed report remains at 2026-12-22T23:40:09+00:00 UTC. |
| 2026-12-23 | Ran pre-paper public checks: re-fetched `BTCUSDT` filters via `api.bytick.com` (unchanged), recorded Bybit docs for demo API and authenticated fee-rate endpoint, documented sandbox reachability gaps, expanded Phase 0 checklist, added checklist test, and regenerated reports at 2026-12-23T00:45:07+00:00 UTC. Account-level checks remain pending user. |
| 2026-12-23 | User confirmed Bybit access from Nigeria, Demo Trading access, conditional paper-only verdict, key policy, and tax/regulatory responsibility; actual fee tier remains unverified. Implemented Phase 2 paper-only engine (`paper.py`, `bybit_demo.py`), CLI `paper-step`/`paper-status`, mocked tests, `pybit>=5.18` dependency, and updated docs/checklist. First real demo execution/verification remains pending user. |
| 2026-12-23 | Reviewed external build spec `bybit-trading-bot-spec(1).md`; added `STOP` kill-switch handling and no-blind-resubmit guard for ambiguous submit timeouts, recorded Non-VIP 10/10 bps fee context, updated docs/checklist, and regenerated reports. Automated tests: 38 passed. |
| 2026-12-29 | User approved BTC+ETH spot research, vol-targeted sizing (≤20% per asset / ≤30% total), and GitHub Actions daily paper automation. Later: GitHub Actions and US VPS both geo-blocked by Bybit (403), so local PC cron is active runner; repo pushed to private JayMan5/EA-DEV- `halo-paper`; Telegram alerts verified; workflow schedule disabled. Rebuilt env, 38 tests passed, baseline reproduced, ETH data fetched, workflow added, git initialized, docs updated. DNS switched to 8.8.8.8 via NetworkManager (Bybit hosts resolved). First demo `--execute` with one-time user-approved `--allow-late` processed a hold (`signal=0`); fees 10/10 bps, demo balances 50,000 USDT / 1 BTC, no order placed; `paper_state/` initialized. |
