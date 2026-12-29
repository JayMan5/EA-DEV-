# Halo Phase 1 research report

**Generated:** 2026-12-23T20:58:33+00:00  
**Phase:** 1 — research and backtesting only. No API keys, no private endpoints, no orders.

## Verdict

**CONDITIONAL — positive out of sample but below the 0.975 confidence bar.** Eligible only for further paper/research validation, not live trading.

Raw label: `CONDITIONAL_PAPER_ONLY: positive out of sample but statistical confidence is below the 0.975 bar; paper validation only`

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

The statistical test is not proof. It can miss look-ahead bias, fill assumptions,
and regime change. Phase 1 never authorizes live trading.

## Interpretation

- Full sample: **11.29%** on $100.00 ($111.29 final equity), 56 closed trades, profit factor 1.66.
- Holdout: **0.97%** with Sharpe 0.21; under stressed costs it is **0.62%**. BTC buy-and-hold returned **-53.31%** in the same holdout window.
- Statistical confidence is below the 97.5% bar: PSR **87.8%**, Sharpe t-stat **1.17**, minimum track record **3980 observations** (10.9 years) versus **1995 observations** (5.5 years) available.
- The account-level return is small mainly because the position fraction is **10.0%**. Raising size to chase return would raise the loss per stop in the same proportion.

## Data

- **Instrument:** Bybit spot `BTCUSDT`, `D` candles
- **Source:** Bybit v5 public kline endpoint via `https://api.bytick.com`
- **Range:** 2021-07-05 → 2026-12-21 (1996 daily bars)
- **Missing UTC days:** 0
- **File:** `data/raw/btc_usdt_1d.csv`
- **SHA-256:** `cbfdadf266190d18cc4d6dfb3c148c918d569fe7caf1bdf17832ade88a7bb45b`
- **Incomplete candles:** the current UTC day is excluded.

## Instrument constraints (public Bybit filters)

- **Symbol / status:** `BTCUSDT` / `Trading`
- **Source:** `bybit_v5_public_instruments_info` via `https://api.bytick.com`
- **Fetched (UTC):** 2026-12-23T00:43:24+00:00
- **`minOrderAmt` (USDT):** 5
- **`minOrderQty` (BTC):** 0.000001
- **`basePrecision`:** 0.000001
- **`quotePrecision`:** 0.0000001
- **`tickSize` (USDT):** 0.1

| Starting cash | Position fraction | Budget incl. entry fee | Est. entry notional | Min order amount | Meets minimum? |
|---:|---:|---:|---:|---:|:---:|
| $50.00 | 10.0% | $5.000 | $4.995 | $5.00 | NO |
| $100.00 | 10.0% | $10.000 | $9.990 | $5.00 | yes |

The estimate follows the backtester's fee-inclusive sizing: the entry notional is the cash budget divided by `1 + fee_rate`. At this configuration, the $50 account's fee-inclusive entry estimate ($4.995) is below the 5.00 USDT public minimum; the $100 account clears it. This is not a substitute for the live order check, account fee tier, or exchange rounding.

## Strategy specification (pre-specified, not tuned on the holdout)

- **Signal:** long when the daily close is above its 50-day simple moving average; flat otherwise.
- **Execution:** signal from a closed candle is applied at the next candle's open.
- **Direction:** long/flat spot only; no leverage, no shorting, no pyramiding.
- **Position fraction:** `min(max_exposure, risk_per_trade / stop_loss_pct)` = `min(20%, 1.0% / 10%)` = **10.0% of equity** at entry.
- **Stop:** 10% below entry, checked against each candle's low; gap-through fills use the open with slippage.
- **Costs:** 10.0 bps fee and 5.0 bps slippage per side, charged on every entry and exit.
- **Exit:** short exit signal at the next open, stop-loss intraday, or final-bar liquidation.
- **Starting capital:** $100.00

## Strategy performance

| Segment | Period | Obs | Total return | CAGR | Vol | Sharpe | Sortino | Max DD | Calmar | Avg exposure | Ann. turnover |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Full sample | 2021-07-05 → 2026-12-21 | 1995 | 11.29% | 1.98% | 4.09% | 0.50 | 0.38 | -8.84% | 0.22 | 5.7% | 2.06 |
| Train (70%) | 2021-07-05 → 2025-05-01 | 1396 | 10.21% | 2.58% | 4.48% | 0.59 | 0.45 | -8.84% | 0.29 | 5.8% | 2.03 |
| Holdout (30%) | 2025-05-02 → 2026-12-21 | 599 | 0.97% | 0.59% | 2.98% | 0.21 | 0.16 | -3.87% | 0.15 | 5.6% | 2.14 |

## Statistical checks

| Segment | Sharpe t | p-value | PSR | Deflated prob. | Min TRL (obs) | Min TRL met | Trades | Win rate | Profit factor | Avg trade | Avg hold (days) |
|---|---:|---:|---:|---:|---:|:---:|---:|---:|---:|---:|---:|
| Full sample | 1.17 | 0.243 | 87.8% | 87.8% | 3980 | no | 56 | 23.2% | 1.66 | 2.01% | 17.6 |
| Train (70%) | 1.15 | 0.248 | 87.5% | 87.5% | 2842 | no | 38 | 21.1% | 1.66 | 2.34% | 17.6 |
| Holdout (30%) | 0.27 | 0.785 | 60.7% | 60.7% | 21998 | no | 18 | 27.8% | 1.64 | 1.32% | 17.5 |

PSR and Deflated Prob. are shown as probabilities. With one pre-specified baseline, `n_trials = 1`, so the deflated probability equals PSR. The 0.975 bar is a 97.5% confidence hurdle (roughly a one-sided 5% false-positive hurdle under normality), not a guarantee.

## Benchmark: BTC buy-and-hold

| Series | Segment | Period | Total return | CAGR | Vol | Sharpe | Max DD | Avg exposure |
|---|---|---|---:|---:|---:|---:|---:|---:|
| Strategy | Full | 2021-07-05 → 2026-12-21 | 11.29% | 1.98% | 4.09% | 0.50 | -8.84% | 5.7% |
| BTC buy-and-hold | Full | 2021-07-05 → 2026-12-21 | 27.68% | 4.57% | 52.55% | 0.35 | -76.61% | 100.0% |
| Strategy | Train | 2021-07-05 → 2025-05-01 | 10.21% | 2.58% | 4.48% | 0.59 | -8.84% | 5.8% |
| BTC buy-and-hold | Train | 2021-07-05 → 2025-05-01 | 173.47% | 30.06% | 55.71% | 0.75 | -76.61% | 100.0% |
| Strategy | Holdout | 2025-05-02 → 2026-12-21 | 0.97% | 0.59% | 2.98% | 0.21 | -3.87% | 5.6% |
| BTC buy-and-hold | Holdout | 2025-05-02 → 2026-12-21 | -53.31% | -37.13% | 44.22% | -0.83 | -65.44% | 100.0% |

The strategy intentionally runs at a small fraction of equity, so its raw return and drawdown are not directly comparable to 100% buy-and-hold. Compare Sharpe and drawdown, and remember that a strategy must still justify its complexity after costs. Buy-and-hold pays entry costs and is marked to market; no exit cost is charged on the open benchmark position.

## Cost stress

The stressed scenario uses **15.0 bps fee + 10.0 bps slippage per side**.

| Scenario | Segment | Total return | CAGR | Sharpe | Max DD | PSR | Deflated prob. | Trades |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Base costs | Full | 11.29% | 1.98% | 0.50 | -8.84% | 87.8% | 87.8% | 56 |
| Base costs | Holdout | 0.97% | 0.59% | 0.21 | -3.87% | 60.7% | 60.7% | 18 |
| Stressed costs | Full | 10.05% | 1.77% | 0.45 | -9.04% | 85.3% | 85.3% | 56 |
| Stressed costs | Holdout | 0.62% | 0.38% | 0.14 | -4.05% | 57.2% | 57.2% | 18 |

## Train-only moving-average sensitivity

The 50-day window is the pre-specified baseline. The other windows are diagnostic only: they use the train segment and were not used to choose the baseline or inspect the holdout.

| MA window | Train return | Train CAGR | Train Sharpe | Train max DD | Train PSR | Trades | Win rate |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 20 | 6.80% | 1.73% | 0.43 | -9.04% | 80.0% | 78 | 25.6% |
| 50 | 10.21% | 2.58% | 0.59 | -8.84% | 87.5% | 38 | 21.1% |
| 100 | 12.25% | 3.07% | 0.64 | -6.63% | 89.6% | 25 | 20.0% |
| 200 | 14.38% | 3.57% | 0.70 | -5.37% | 91.8% | 12 | 33.3% |

## Trade summary (full sample)

- Closed trades: **56**
- Win rate: **23.2%**
- Profit factor: **1.66**
- Average trade return: **2.01%**
- Best / worst trade: **53.96% / -10.22%**
- Average holding period: **17.6 days**
- Total fees paid: **$1.17**
- Final equity: **$111.29** from $100.00

## What this does not prove

- The Bybit history starts in 2021; it covers only one broad crypto cycle.
- Daily OHLC stop fills are approximated from the candle low, not from an order book.
- Exchange quantity/price rounding, minimum order checks, the account's real fee tier, and queue/market impact are not modeled; the public filters and a sizing check are shown above, but the actual account fee tier remains unverified.
- Taxes, funding/withdrawal costs, downtime, and Nigerian access/compliance are not modeled.
- Backtest results are not a promise of future returns.

## Outstanding Phase 0 checks before any paper or live work

1. Confirm Bybit account and demo-trading availability from Nigeria directly, without VPNs.
2. Read the account's actual spot fee tier and compare it with the 10 bps baseline / 15 bps stress assumption.
3. Confirm at the account level that the intended risk-sized order clears `minOrderAmt` and obeys base precision and price tick.
4. Note the $50 boundary: the fee-inclusive entry estimate is $4.995, below the 5.00 USDT public minimum; use $100, adjust gross notional sizing, or do not trade.
5. Create separate read-only/demo keys only when paper trading begins; never enable withdrawals.
6. Confirm tax/regulatory treatment for crypto trading in Nigeria with a qualified adviser.

## Files

- Equity curve: `reports/equity_curve.csv`
- Trades: `reports/trades.csv`
- Summary JSON: `reports/phase1_summary.json`
- Phase 0 checklist: `reports/phase0_checklist.md`
- Instrument filters: `data/raw/btcusdt_instrument.json`
