# Sports Win-Win maker — validation experiment spec (NOT deployed, NOT approved)

Status 2026-12-08. Branch `dev/sports-manual-maker-reference`. Nothing here
changes a live setting. Every number below is **REPLAY / THEORETICAL**.

## Reference (Kalshi, owner manual — reference only)
"jeong_lee": 40 YES $26.90 + 40 NO $11.10 = $38.00 cost, $40.00 either
outcome, +$2.00 gross (5.26%) before fees/rewards. Regression fixture in
`tests/test_sports_winwin_maker.py`. Kalshi fees, queue, tick, depth and
rewards are **not** assumed to transfer to PMUS; the automated system stays
on PMUS and is modelled with PMUS fees (maker 0, taker 0.0695·p·(1−p)).

## Owner data needed (Kalshi manual trades)
No credential-free read path exists (Kalshi `/portfolio/fills|orders|
settlements` need the owner's key; the repo's `kalshi_account_preflight_*`
uses that key and was not run). Provide CSV exports to a private location
(never the repo):
- **fills.csv**: ticker, side, action, count, yes_price/no_price (or price),
  created_time, is_taker, fee (if available), order_id.
- **orders.csv**: order_id, ticker, side, action, price, initial_count,
  fill_count, status, created_time, last_update_time (include cancelled /
  unfilled orders — needed for unsuccessful positions).
- **settlements.csv**: ticker, market_result.
- Credited liquidity rewards, if any, as separate rows (date, amount).
Run: `python3 -m src.sports_winwin_manual_ingest --fills … --orders …
--settlements … --out <private dir>`; only `aggregate_anonymized.json` may
be committed.

## Configs
- **A** existing Sports controller (production policy).
- **B** two-tick passive both sides, fixed qty, replenish, caps.
- **C** B + Win-Win inventory-aware sizing and patient completion.
- **D** C + adaptive depth + selective taker completion (only when the
  worst-case payoff rises net of taker fee and stays ≥ 0).
Module `src/sports_winwin_maker.py`, gated by
`SPORTS_WINWIN_MAKER_ENABLED=YES` (default OFF; no engine wired yet).

## Phase 1 — realtime shadow (disarmed, no orders)
- Wire `decide()` into the PMUS two-sided loop as **log-only** (no
  submission path), configs B, C, D side by side on the same live books.
- ≥ 3 live slates, ≥ 30 settled markets. Record intended quotes, the
  strict-through fill each would have got, taker decisions, payoff vector.
- Pass: shadow D net ≥ 0 at worst-case fill model on ≥ 2 of 3 slates;
  no market's floor below −$5; rewards counted only if credited.

## Phase 2 — bounded live probe (requires owner approval for an exact SHA)
Proposed config (limits **unchanged** from current approved sports
budget unless the owner says otherwise):
- `SPORTS_WINWIN_MAKER_ENABLED=YES`, config **C** first (maker only);
  D's taker completion only after C's probe settles cleanly.
- one market at a time; one outstanding order per side; post-only;
  qty 5, max 15; per-market all-in cost ≤ $12; worst-case floor ≥ −$5;
  imbalance ≤ 15 contracts; quoted pair ≤ 0.96; px 0.05–0.95.
- existing kill switch, watchdog, durable reconciliation, account
  reservation, exact-order cancel and preflight all preserved.
- no auto-relaunch after completion or crash; settlement-only P&L labels.
- Readout per market: fills, maker/taker mix, time to fill, time to pair,
  matched vs residual P&L, fees, credited rewards (separate).

Requires owner approval: wiring the shadow hook into the production loop,
and any live probe (exact SHA, in the owner's own words).

## Replay result (REPLAY / THEORETICAL, PMUS tapes, rewards 0 credited)
`replay_abcd.py` -> `replay_abcd_result.json`. B/C/D: strict trade-through
fills only (no queue credit), 3 s latency, gap guard; A on its own engine.

| set | A through | A queue | B | C | D |
|---|---|---|---|---|---|
| IS 21 Nov net $ | +0.06 | +3.27 | -0.45 | +5.91 | +12.24 |
| OOS 28 Nov net $ | -2.01 | -0.08 | -37.91 | -23.52 | -30.53 |
| OOS matched gross $ | 0.28 | 1.47 | +16.02 | +18.35 | +29.99 |
| OOS residual $ | -2.29 | -1.55 | -53.92 | -41.87 | -58.04 |
| OOS avg pair cost | | | 0.972 | 0.970 | 0.952 |
| OOS median time to pair s | | | 603 | 633 | 450 |

Reading: B/C/D manufacture far more pairs than A, and C/D's Win-Win
sizing lowers pair cost, but under strict fills a two-tick-deep bid fills
only when price runs through it, so the lone leg is adversely selected and
residual losses dominate out of sample. Not ready for a live probe on
replay evidence; the strict model is a worst case (no at-price queue
fills), so realtime shadow is the next discriminating step.

## Iteration 2: residual diagnosis and controls (REPLAY / THEORETICAL)
`replay_residual.py` -> `replay_residual_result.json`. Controls were tuned
on 21 Nov only (96-point grid), then evaluated once on 28 Nov. B..F run on
A's market universe with A's strict "through" fill rule.

| net $ | A thr | A queue | B | C | D | E (C+ctl) | F (D+ctl) |
|---|---|---|---|---|---|---|---|
| IS 21 Nov | +0.06 | +3.27 | -0.45 | +5.91 | +12.23 | +3.71 | +9.35 |
| OOS 28 Nov | -2.01 | -0.08 | -37.91 | -23.52 | -30.52 | -33.77 | -46.40 |

Diagnosis (C, 28 Nov): 57 of 74 traded markets ended unpaired and carry
all of the residual (-$41.87). All recorded fills are in-play (the tapes
start after kick-off, so the pre-match control could not be tested). The
lone legs did not follow detectable jumps: no-jump lone fills -$38.28,
fills within 30 s of a jump +$10.89; 10 s velocity was 0 ticks on 114 of 118.
Spread 0-1 ticks carries -$19.8, and thinner books (<5,000 displayed) carry
-$29.7 while deep books are +$2.3. Reading: a bid two ticks deep is filled
by slow in-play drift (trend), not by jumps. Velocity and jump pulls at
3 s sampling cannot see it, and age/size caps only trim the loss.
Out of sample, none of the residual controls helped: E and F are worse
than C and D.

Like-for-like caveat: the fill rule, latency, gap guard and universe are
identical, but A's order lifecycle runs in its own engine. A trades
rarely (7 fills) because its fair-value gate admits few quotes.

Shadow hook: `src/sports_winwin_shadow.py` is called from the best-bid
pass of `src/pmus_sports_two_sided.py`, only when `SPORTS_WINWIN_SHADOW=1`
(default OFF). It is log-only (WINWIN_SHADOW lines); its return value is
unused, and tests assert that it never mutates state and has no order path.
