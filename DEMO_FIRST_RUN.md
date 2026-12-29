# First Real Bybit Demo `--execute` Run — Agent Instructions

This file is for the agent executing the **first real paper-only run** against
Bybit Demo Trading. It is not a strategy change and not a live-trading guide.

## 1. Hard rules (do not violate)

- Use **Bybit Demo Trading only**: `https://api-demo.bybit.com`.
  The demo host is fixed in `src/halo/bybit_demo.py`; never bypass the endpoint
  guard or use a live/mainnet host.
- **Never** use live/mainnet keys, place real orders, enable withdrawals, or
  use VPN/geo-block workarounds. Stop if asked to do any of these.
- Credentials must come only from the environment variables
  `BYBIT_DEMO_API_KEY` and `BYBIT_DEMO_API_SECRET`.
  - Do **not** ask the user to paste keys into chat.
  - Do **not** print, echo, log, or write the key/secret values anywhere.
  - Do **not** create or edit a `.env` file in the repo.
  - Check presence with `test -n` only; never `echo "$BYBIT_DEMO_API_KEY"`.
- Keep the strategy frozen: `BTCUSDT` spot, daily closed candles, SMA(50),
  long/flat, 10% position fraction, 10% stop, $100 paper allocation.
  Do not force a trade or manually place an order.
- If any command prints `FAIL CLOSED`, nonzero-exits, reports `pending`, or
  reports an ambiguous/failed order: **stop and report**. Do not clear state,
  delete `paper_state/`, retry blindly, or remove `pending_intent`.
- Do not use `--now` with `--execute` (the CLI rejects this).
- Do not pass `--allow-late` unless the user explicitly approves a late fill.
- Do not use `STOP` removal as a retry mechanism. Leave `STOP` in place until
  manual review is complete.

## 2. Workspace and preconditions

Run from the repository root:

```bash
cd /home/var/Documents/Halo
```

Confirm the local package works and the test suite passes:

```bash
.venv/bin/pytest -q
.venv/bin/halo --help
```

Confirm there is no existing state and no active kill switch:

```bash
test ! -e paper_state && echo "paper_state is absent (expected for first run)" || echo "paper_state already exists: STOP and inspect"
test ! -e STOP && test ! -e paper_state/STOP && echo "no STOP file" || echo "STOP file present: STOP"
```

If `paper_state` already exists, do not delete it. Run
`.venv/bin/halo paper-status --state-dir paper_state` and report to the user;
the first real run should start from a fresh state directory unless the user
explicitly says otherwise.

Confirm demo credentials are present **without revealing them**:

```bash
test -n "${BYBIT_DEMO_API_KEY:-}" \
  && test -n "${BYBIT_DEMO_API_SECRET:-}" \
  && echo "demo credentials present in environment" \
  || echo "MISSING demo credentials: stop and ask user to set env vars"
```

If missing, stop. Ask the user to export them in their own environment (outside
the repo), then rerun these instructions. Do not ask for the values in chat.

## 3. Timing window

The daily step plans from the latest **closed** UTC daily candle and executes on
the next UTC day. The default allowed window is **00:00–01:00 UTC**.

Check the clock:

```bash
date -u
```

- Ideal: run between **00:00 and 01:00 UTC**.
- If outside that window, wait for the next 00:00 UTC boundary.
- Only pass `--allow-late` if the user explicitly authorizes a late paper fill;
  record that approval in `PROGRESS.md`.
- Do not pass `--now` with `--execute`.

## 4. Read-only demo API preflight (no orders)

Before running `paper-step --execute`, verify demo authentication, fee parsing,
balances, and open-order state using read-only calls. This snippet prints only
fee rates, available balances, and an open-order count; it never prints keys.

```bash
.venv/bin/python - <<'PY'
from halo.bybit_demo import BybitDemoClient

client = BybitDemoClient.from_env(symbol="BTCUSDT")
fees = client.get_fee_rates()
print(
    f"maker_fee_rate={fees['maker_fee_rate']:.6f} "
    f"taker_fee_rate={fees['taker_fee_rate']:.6f}"
)
balances = client.get_available_balances()
print(
    f"available_USDT={float(balances.get('USDT', 0.0)):.6f} "
    f"available_BTC={float(balances.get('BTC', 0.0)):.8f}"
)
print(f"open_orders={len(client.get_open_orders())}")
PY
```

Acceptance checks:

- Auth/API call succeeds and endpoint stays `https://api-demo.bybit.com`.
- `taker_fee_rate` is greater than `0` and at most `0.0015` (15 bps stress
  ceiling). Record maker/taker rates and the UTC date for the docs.
- `open_orders` must be `0`. If not, stop and report; do not cancel orders
  without user approval.
- Demo available `USDT` must cover an entry (roughly $10 at default sizing);
  available `BTC` must cover an exit if a position exists.
- If auth errors (`10003`, `10004`, `10005`) or endpoint rejection occurs:
  stop, report, and verify the user supplied **Demo Trading** keys, not mainnet
  keys.

## 5. Offline/staged dry-run first

Run the exact same daily step **without** `--execute` and inspect the plan:

```bash
.venv/bin/halo paper-step --state-dir paper_state --json
```

Notes:

- Omit `--data` for the real run so fresh public daily candles and instrument
  filters are fetched. The cached `data/raw/btc_usdt_1d.csv` may be stale.
- If public `api.bybit.com` does not resolve from your network, you may use the
  documented public-data-only override:
  `--base-url https://api.bytick.com`. This affects **public market data only**;
  the demo API host remains fixed.
- Confirm the output shows:
  - `Execution date` equals today's UTC date,
  - latest closed candle is yesterday UTC,
  - no `FAIL CLOSED` message,
  - no `state.json` was written by the dry-run:
    `test ! -e paper_state/state.json && echo "dry-run wrote no state"`.
- Inspect `action`:
  - `entry` or `exit`: an order will be submitted on `--execute`.
  - `hold`: the frozen signal is flat/no action. `--execute` will only record
    the processed signal and will **not** place an order. This is valid; do not
    force a trade.
  - `none`/`no_new_candle`: unexpected for a fresh state; stop and report.

Record the dry-run signal date, signal value, close, SMA, and planned action.

## 6. Execute the first real demo step

Only after Sections 2–5 pass, and ideally within 00:00–01:00 UTC:

```bash
.venv/bin/halo paper-step --state-dir paper_state --execute
```

Do **not** add `--now`. Do not add `--allow-late` without explicit approval.

### If the result is `filled`

1. Inspect paper state:
   ```bash
   .venv/bin/halo paper-status --state-dir paper_state
   .venv/bin/halo paper-status --state-dir paper_state --json
   ```
2. Verify `state.json` and `trades.csv` exist and the journal contains
   `order_planned`, `order_submitted`, `order_filled`, and (for entry/exit)
   `fee_check`/`balance_check` events.
3. Reconcile the demo order/executions read-only using the `orderLinkId` from
   the latest `order_filled` journal event:
   ```bash
   .venv/bin/python - <<'PY'
   import json
   from pathlib import Path
   from halo.bybit_demo import BybitDemoClient

   events = [
       json.loads(line)
       for line in Path("paper_state/journal.jsonl").read_text().splitlines()
       if line.strip()
   ]
   filled = [e for e in events if e.get("event") == "order_filled"]
   if not filled:
       print("No order_filled event: this run recorded a hold/no-order step.")
   else:
       link_id = filled[-1]["order_link_id"]
       client = BybitDemoClient.from_env(symbol="BTCUSDT")
       order = client.get_order_status(link_id)
       executions = client.get_executions(link_id)
       print(
           "order_link_id=", link_id,
           "orderStatus=", (order or {}).get("orderStatus"),
           "cumExecQty=", (order or {}).get("cumExecQty"),
           "avgPrice=", (order or {}).get("avgPrice"),
       )
       for row in executions:
           print(
               "execQty=", row.get("execQty"),
               "execPrice=", row.get("execPrice"),
               "execFee=", row.get("execFee"),
               "feeCurrency=", row.get("feeCurrency"),
           )
   PY
   ```
4. Check `pending_intent` is `null` in state. If it is still present, stop and
   report; do not rerun or clear it.
5. Confirm paper accounting: cash/qty reflect the actual demo fill and fees;
   entry/exit quantities obey `basePrecision`; no live/mainnet calls occurred.

### If the result is `processed` with `hold`

This means no order was placed because the frozen signal is flat/no action.
Verify:

- `pending_intent` is `null`.
- `last_processed_signal_date` is the latest closed UTC date.
- `trade_count` and position are unchanged.
- Do not create a manual/test order to force API verification. Report that the
  API preflight passed and the strategy is flat; actual order acceptance remains
  to be observed when a later signal fires.

### If the result is `pending`, `halted`, `FAIL CLOSED`, or nonzero exit

Stop immediately and report the exact message. Preserve
`paper_state/{state.json,trades.csv,journal.jsonl}` for review. Do not delete
state, edit `pending_intent`, remove `STOP`, or resubmit.

Common cases:

| Message/status | Action |
|---|---|
| `Missing demo credentials` | Stop; user must export demo env variables outside repo |
| `Refusing non-demo endpoint` | Stop; never work around the demo guard |
| Auth/permission errors (`10003`/`10004`/`10005`) | Stop; verify Demo Trading keys and permissions |
| `Execution day mismatch` / late window error | Wait for next 00:00 UTC or get explicit `--allow-late` approval |
| `Missed daily schedule` / stale data | Stop; refresh public data / inspect state |
| Taker fee outside `(0, 0.0015]` | Stop; review fee assumption before paper trading |
| Open orders exist | Stop; report to user; do not cancel without approval |
| Insufficient demo balance | Stop; report; do not resize outside frozen rules |
| `Rejected` / `Cancelled` / `Deactivated` order | Stop; preserve pending intent for manual review |
| Ambiguous submit timeout / `refusing to resubmit blindly` | Stop; check demo account manually; never resubmit blindly |
| `STOP` file present | Kill switch active; no new orders; remove only after manual review |

## 7. Post-run recording

After a successful run, update `PROGRESS.md` with:

- UTC timestamp and command used.
- Observed demo maker/taker fee rates (and whether account-specific live rate is
  still unverified).
- Dry-run plan details and final status (`filled` or `processed`/`hold`).
- If filled: `orderLinkId`, side, qty, fill price(s), fee currency/amount, and
  resulting paper cash/qty; confirm `pending_intent` is null.
- If no order was placed: state explicitly that the strategy was flat and no
  demo order/execution fields could be verified yet.
- Any deviations, warnings, or manual approvals (`--allow-late`).

Do not commit secrets or `paper_state/`; it is ignored by git. Do not hand-edit
generated `reports/phase0_checklist.md`; update `PROGRESS.md` (and code templates
plus regenerate if a generated checklist change is actually required).

## 8. Definition of a successful first run

- Preflight read-only demo calls succeeded without exposing secrets.
- No live/mainnet endpoint or real order was used.
- `halo paper-step --execute` exited `0` with either:
  - `status=filled`, state/trades/journal reconciled against demo executions, or
  - `status=processed` (`hold`) with no forced trade.
- `pending_intent` is null, `live_ready` remains `false`, and `paper_state/` is
  intact for inspection.
