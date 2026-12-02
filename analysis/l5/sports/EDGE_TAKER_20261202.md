# Edge taker: round-trip entry and SELL exit inside the best-bid brain (2 Dec 2026, development only)

Branch `dev/l5-edge-taker`, from `dev/l5-hybrid-integ` @ `8a1f43262`.
No order, no credential, no Railway call, no deploy. **Default OFF.**

The signal agent found that the external-intl-CLOB edge pays only as a **taker**
(`EXTERNAL_EDGE_SIGNAL_20261202.md`, `external_edge_20261202/`).

## Switches and limits

* Two switches must both be on: `PMUS_EDGE_TAKER=1` and the existing final-gate authorization
  `PMUS_TWO_SIDED_ALLOW_TAKER=1`.
  * Either one alone sends nothing that is not post-only: `final_gate` returns `taker_not_authorized`.
  * Nothing in the final gate is bypassed. The **0.97 pair-cost guard is unchanged**; there is no exception.
* Every entry passes every final-gate check:
  * clip;
  * pair cost;
  * per-market and campaign spend / unpaired ceilings;
  * $3 campaign stop counting resting orders;
  * daily and portfolio stops;
  * account limit, fail-closed;
  * emergency halt;
  * lock / window;
  * safety latch.
* `PMUS_EDGE_TAKER_MAX_TRADES` caps entries per process, default 20.

**Maximum exposure:**

| Scope | Bound |
|---|---|
| Per trade | ≤ $1 notional: size ≤ min(2, $1/ask), and ≤ displayed ask and bid sizes |
| Per market | One position at a time, so ≤ $1, and also inside the existing $12 per-market / $1 residual caps |
| Campaign | ≤ 20 entries. Entries stop at the $3 campaign stop (counting resting orders) and the account limit. With MAX_MARKETS = 1: ≤ $1 at risk at a time |

## Entry formula (defaults)

**Usable fair:** an intl CLOB band.

* Its source must contain `intl`; Kalshi only confirms.
* hi − lo ≤ 5c.
* Its age must be known and ≤ 10 s.

For side s:

```
gross edge  = fair_s - ask_s - entry_fee/ct                                   >= thr
exp. exit   = bid_s + CATCHUP x (fair_s - mid_s) - SLIP          (the executable bid leg)
round trip  = exp. exit - ask_s - entry_fee/ct - exit_fee/ct(at exp. exit)     >= MIN_RT
fee         = 0.0695 x p(1-p) x C, banker's-rounded per fill (src/pmus_fees.taker_fee_order); no rebate
size        = min(2, $1 / ask, clip, displayed ask size, displayed bid size)
```

| Parameter | Default | Basis |
|---|---|---|
| thr | US sports (nba, nfl, nhl, mlb, cfb, cbb, wnba) 3c; tennis singles (atp, wta, itfme, itfwo) 2c; esports / doubles / everything else **never** | Signal agent's rule B |
| CATCHUP | 0.6 | Below the signal's 30 s slope lower CI of 0.64 (pooled +0.85) |
| SLIP | 0.5c | Latency allowance |
| MIN_RT | 0.5c | |

**Order:** a limit BUY at the ask, `post_only=False`, stage `edge_taker_open`. The remainder is cancelled on
the next pass, which emulates IOC; the wrapper has no IOC flag.

## Exit: an actual SELL

* The exit is a position-reducing **SELL** of the held side at its bid:
  * `ORDER_ACTION_SELL` with the same `outcomeSide`;
  * venue intents `SELL_LONG` / `SELL_SHORT`;
  * stage `edge_taker_exit`.
* Trigger: the remaining edge (fair − bid) is ≤ 0; or 30 s have passed and it is below +1c; or 5 min have passed.
* Implementation:
  * `l5_order_body.build(action=...)`: the default BUY body is byte-identical.
  * `pmus_micro_executor.place_limit_buy(action="SELL")`:
    * always previewed;
    * refused if post-only;
    * stale-price check against the fresh bid.
  * `Venue.place(action=...)`.
  * `Engine.place(action="SELL")` skips only the new-exposure checks: account risk, combined, at-risk, depth, scope, open pace. It keeps the lease, latch, halt, lock, account freshness and `final_gate`.
  * `final_gate(action="SELL")`:
    * only for `edge_taker_exit`;
    * only with `ALLOW_TAKER`;
    * size ≤ clip;
    * qty + same-side open SELLs ≤ held.
  * `_record_fill`: a SELL fill reduces the position and takes its proceeds off cost. The market's cost − pos × payout therefore remains its true worst case.
* **SELL is not yet proven on this account by the bot.** SELL_LONG appears on the owner's manual sells (25 Nov). The preview echoes every SELL before it is sent.
* **Unsupported cases:** none that are taken. A SELL that the venue rejects or that fails a check leaves the position held inside the $1 residual cap; it is retried every pass and settles at worst. There is no fallback buy of the other side.

## Logging

* `TAKER_TRADE` lines, by status: `submitted`, `filled`, `no_fill`, `refused`, `exit_submitted` (with the
  reason), `exit_filled` (net after both fees, "realized once the venue's cash rows reconcile"),
  `exit_refused`.
* Every `TAKER_TRADE` line carries:
  * edge, both fees, expected exit bid and round trip;
  * fair p and fair age;
  * `send_latency_s` and `fair_to_send_s`.
* `CANDIDATE_EVAL` lines at stage `taker_entry` / `taker_exit`.

## Round-trip economics with the full-cost rule

SIMULATED. Script `edge_taker_20261202/sim.py`, outputs `result.json` / `output.txt`.

**Method.**

* The same rule and parameters as the engine.
* The entry fills at the **next** tape sample's ask and the exit at the next sample's bid (one-sample latency).
* Size uses the displayed sizes; both taker fees are paid; one position per market.

| Split | Trades | Markets traded / eligible | Contracts | Net/ct [90% CI by market] | Win | Mean hold | $/market-hour |
|---|---|---|---|---|---|---|---|
| FIT, 28 Nov tapes (US sports) | 401 | 63 / 86 | 611 | **+4.9c** [+4.3, +5.5] | 0.81 | 29 s | **+$0.099** (303 eligible market-h) |
| TEST, 29 Nov tapes (tennis singles; the US spreads/totals tape has no intl fair) | 106 | 13 / 25 | 40 | **+4.8c** [+4.5, +5.2] | 0.83 | 34 s | **+$0.106** (18 market-h) |

**Reading.**

* About **$0.10 per eligible market-hour** at $1 per trade.
* Realised net (≈ 4.9c) exceeds the expected round trip at entry (1.4–1.7c), because CATCHUP and SLIP are conservative.
* Caveats:
  * the queue is ignored (a taker takes the displayed touch);
  * the tape cadence sets the latency;
  * the TEST US-sports sample is empty.

## Evidence (engine)

**Tests: `tests/test_pmus_edge_taker.py`, 20.**

* Flag or `ALLOW_TAKER` off: no non-post-only send.
* Entry only when both the gross edge and the round trip clear. Each of these is refused:
  * gross 4.3c with a −1c round trip;
  * a stale, unknown-age, wide, Kalshi-only or market fair;
  * esports or doubles.
* Size 1.78 = $1 / 0.56.
* Exit is a SELL at the bid:
  * edge gone → `edge_gone`; the closed position keeps its realised loss in cost (1.78 × 1c);
  * hold while ≥ 1c until 5 min;
  * 30 s exit below 1c.
* The SELL is bounded to the held quantity, allowed only for `edge_taker_exit`, and refused without `ALLOW_TAKER`. The pair-cost guard is untouched.
* The BUY body is byte-identical; the SELL body differs only in `action`.
* Max trades and the campaign stop halt entries; the emergency halt and the latch prevent entries.

**Full-path harness** (`E2E_SCENARIO=taker`; real Engine, fake venue; four US-sports markets in a static book):

* 3 round trips: BUY 0.56 × 1.78, then SELL 0.55 × 1.78.
* Exit reasons, in order: `max_hold`, `edge_gone`, `exit_timer`.
* Market 3 has a 4.3c gross edge but a negative round trip, so it has no entry.
* Each round trip nets −$0.078 (1c spread + 2 fees). The book never moves in this world, which is the point of the check.
* Taker off: 0 non-post-only sends.
* Caps checked every tick; 0 error kinds.

## Regression

| Check | Result |
|---|---|
| Full suite, sequential | 26 failed, 8,547 passed, 27 skipped, 1 xfailed. The failing set is **identical** to the 26 baseline ids |
| Flag-off harness qa1–qa4 | **4/4 byte-identical** |
| Route B stream / stdout vs `rb2_rcwt` | **identical / identical** |
| Route B with `PMUS_EDGE_TAKER`, `ALLOW_TAKER` and `PMUS_EDGE_ACCUM` on | PASS, zero error kinds |
| Reward-campaign e2e incl. the `taker` round-trip scenario (on and off) | all pass |
