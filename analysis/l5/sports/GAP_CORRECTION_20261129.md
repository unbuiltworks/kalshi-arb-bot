# Recording-hole correction (29 Nov 2026)

Owner: "Missing data must never generate simulated fills."
Everything below is OFFLINE / THEORETICAL / PRE-REWARD.

## What was wrong

The replay harness let an order placed before a hole in a market's
recording "rest" through the hole and fill at the first frame after it, on
prices nobody saw move. It also averaged time-weighted figures over the
hole and divided by a span that included it.

## The fix (`src/pmus_directional_backtest.py`)

* `max_gap_s` is **on by default (60 s; the recorder samples every ~3 s)**.
  At a hole every resting and dying order of that market is voided before
  the first frame after it can fill anything, in `Market.fills_at`, the only
  place a fill is made, so no caller can bypass it. Fair and mid histories
  restart.
* Holes are excluded from every time-weighted figure; `span_s` is recorded
  seconds; `hole_s` is reported.
* Tests: `test_missing_data_never_generates_a_fill` (all three fill models,
  through `run()` and a `Market` driven directly, dying orders included,
  threshold edge) and a 40-case property test.
* `analysis/l5/sports/throughput/scan_gaps.py` lists the holes in any tape.

## Holes found (threshold 60 s)

| Tape | Span | Recorded | Global holes | Per-market holes outside them |
|---|---|---|---|---|
| 21 Nov sports (`cross_venue_20261121_*`, 65 markets) | 3.80 h | 3.77 h | 22:17:04-22:18:47Z (1.7 min, between the two files) | 34 in 28 markets; longest 109.6 min (cfb-nill-ndkst), 29.8, 12.1, 10.6, 9.1 min |
| 28 Nov sports (slim and depth, 85 markets) | 9.46 h | **5.71 h** | **14:13:27-17:58:37Z (225.2 min)** | 25; longest 14.2 min (cfb-gtech-ga), 14.1, 13.7, 12.6, 10.1 min |
| 28 Nov soccer (11 files, 50 markets) | 9.19 h | 5.43 h | 14:13:28-17:58:32Z (225.1 min) | 2 of about 1 min |
| 29 Nov soccer (2 files, 2 markets, 3.5 min) | 0.06 h | 0.06 h | none | none |
| 29 Nov NFL pre-game (9 markets, 14 min) | 0.23 h | 0.23 h | none | none |

Per-market holes are mostly a one-sided or empty book (rows without both a
bid and an ask are not frames). No other two-venue tape is in the tree; the
29 Nov sports tape had not started when this was written.

## What was re-run and overwritten

| Published result | Before | After |
|---|---|---|
| `THROUGHPUT_20261129.md`: OOS live policy, every market quoting | 24 / 19 fills, -0.37 / -0.40 | **13 / 7 fills, -0.80 / -2.00** |
| ... pause-depth b1, every market quoting, OOS paired | +1.03 +/- 0.32 / +1.99 +/- 0.86 | **+0.19 +/- 0.58 / +0.98 +/- 0.51** (fills 13 -> 27, 7 -> 12) |
| ... b3 (threatened side to pause-depth) | +0.46 +/- 0.51 / +2.11 +/- 0.62 | -0.06 +/- 0.74 / +1.76 +/- 0.55 |
| ... b2 (threatened side pulled) | +0.24 +/- 0.49 / +0.83 +/- 0.44 | +0.88 +/- 0.79 / +1.47 +/- 0.68 |
| ... a3 (min(touch, fair-2c)) | -5.07 +/- 2.35 / -3.98 +/- 2.12 | -3.62 +/- 2.12 / -1.66 +/- 1.73 |
| ... c3 clip 4 at edge >= 3c | +0.27 +/- 0.20 / +0.61 +/- 0.44 | +0.27 +/- 0.19 / +0.61 +/- 0.42 |
| ... 3 slots / 4 slots at fixed caps (2-slot base 1 fill, -1.59) | 4 fills +0.23 / 6 fills +0.39 to +0.58 | **1 fill, 0.00 at both** |
| ... pause-depth at 2 slots | +0.20, 5 fills / 0 fills | unchanged |
| `FOUR_MARKET_RELEASE_20261129.md` V0 2 slots | 1 fill, -1.59 | unchanged (302 orders, was 267) |
| ... V1 4 slots | 6 fills, -1.21 / -1.00 | **1 fill, -1.59** |
| ... V2 + pause-depth | 8 / 5 fills, +0.61 / +0.58 | 5 / 0 fills, +0.27 / 0.00 |
| ... V3 + rotation | = V2 | = V2 (4 rotations) |
| ... V7 + pace 3/min (the live configuration) | 5 / 3 fills, +0.29 / +0.23 | **1 / 1 fill, +0.14 / +0.14** |
| ... request model order ratios | 2.3x / 5.4x / 4.1x / 2.8x | 1.95x / 4.8x / 3.5x / 2.4x |
| All in-sample (21 Nov) rows | - | unchanged to the cent (two more orders) |
| `SCALING_20261129.md` fills and P&L | already hole-free | unchanged; time-weighted and request figures recomputed over recorded time |

**Trading-first out-of-sample replay ("+2.27 / +3.47 better than
baseline").** That figure is not in any file under `analysis/l5/sports/` on
this branch or on the trading-first, soccer, throughput, four-market or
integrated branches (searched), so it could not be re-run from its own
script. `directional/trading_first_oos_gapcheck.py` re-runs the same
comparison (trading-first against the pre-trading-first baseline, production
pauses, every market quoting) on the whole 28 Nov tape both ways
(`TRADING_FIRST_OOS_GAPCHECK_20261129.txt`):

| trading-first minus baseline, OOS | uncorrected | corrected |
|---|---|---|
| edge 2c, hedge at fair + 1c: touch / through | +6.71 +/- 7.86 / +8.60 +/- 8.31 | **+2.62 +/- 7.37 / +7.80 +/- 8.23** |
| live policy (conservative band, weaken 2c): touch / through | +6.93 +/- 7.85 / +6.02 +/- 8.29 | **+2.42 +/- 7.40 / +6.07 +/- 8.09** |
| baseline alone, settled | -9.19 / -6.17 (309 / 210 fills) | -6.87 / -9.44 (259 / 158 fills) |
| live policy alone, settled | -2.26 / -0.15 (46 / 39 fills) | -4.45 / -3.37 (20 / 10 fills) |

Trading-first is still better than the baseline at both models after the
correction, by less at touch, and the difference is well inside one SE. In
absolute terms trading-first is negative out of sample after the correction
(-4.45 / -3.37 with three ladder levels; -0.80 / -2.00 at the live single
level).

**Soccer validation** (`origin/dev/l5-soccer-integration`,
`scripts/pmus_soccer_replay.py` and `pmus_soccer_validate.py`). Its 28 Nov
tapes have the same 3 h 45 min hole. Both scripts were re-run against the
same tapes with the guard off and on: **every row is identical** (replay: 3
baseline fills / -2.62 touch, 1 / -1.40 through, 0 trading-first fills;
validation: all 34 table rows). Not affected; nothing was changed on that
branch. It inherits the default-on guard when this harness is merged.

## Is pause-depth still supported?

It is live in the authorized four-market campaign. After the correction:

* never negative: IS +0.14 +/- 0.02 / +0.15 +/- 0.04 (2 markets); OOS
  +0.19 +/- 0.58 (touch) / +0.98 +/- 0.51 (through) with every market
  quoting; +0.27 on 5 fills (touch) and 0 fills (through) at four slots;
* it roughly doubles fills out of sample (13 -> 27, 7 -> 12) at the same
  worst market (-1.59), with peak unpaired $3.36 -> $6.39 when every market
  quotes and 3x the orders;
* its out-of-sample gain is no longer significant at touch (0.3 SE) and is
  1.9 SE at through.

**Verdict: still supported as "more fills at no measured cost"; not
supported as a demonstrated profit gain.** Nothing in the corrected data
argues for turning it off. The stronger finding is about slots: the replay
no longer shows any fill gained from 3 or 4 slots; the case for four markets
rests on live fills per slot (campaigns 87 and 89), not on this replay.
