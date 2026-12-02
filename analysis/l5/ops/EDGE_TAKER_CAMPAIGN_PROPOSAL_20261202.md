# Edge-taker round-trip campaign: proposal for owner authorization (2 Dec 2026)

**Status: NOT ARMED, NOT DEPLOYED.** Production remains on
`release/pmus-integrated-a2290e996 @3523dd94e`, locked since 06:30:04Z.

## Hypothesis (pre-registered)

When the international Polymarket CLOB mid is ahead of the PMUS book, the PMUS
price catches up within ~30 s (out-of-sample slope +0.85 [+0.64, +1.01] at
30 s; analysis/l5/sports/EXTERNAL_EDGE_SIGNAL_20261202.md). A taker who buys
the lagging side when the expected ROUND TRIP is positive after both fees,
the spread, slippage and depth, and sells it back within 30 s - 5 min, earns a
positive realized net per contract on the venue.

Simulated benchmark (tape replay, next-sample execution at the displayed
touch, both fees, no rebate; analysis/l5/sports/edge_taker_20261202):

| Split | Round trips | Net per contract [90% CI] | Win rate | Mean hold |
|---|---|---|---|---|
| FIT 28 Nov, US sports | 401 (63 of 86 markets) | +4.9c [+4.3, +5.5] | 0.81 | 29 s |
| TEST 29 Nov, tennis singles | 106 | +4.8c [+4.5, +5.2] | 0.83 | 34 s |

US-sports economics are in-sample only (no US games were live in the test
capture). Frequency: about 1.3 round trips per eligible market-hour.

## Decision rule (code: PMUS_EDGE_TAKER, src/pmus_sports_two_sided.py)

- Fair: intl CLOB band only (Kalshi confirms only); spread <= 5c; age known
  and <= 10 s. US sports only for this campaign (nba, nhl, cbb, cfb, nfl).
- Enter only if BOTH: (1) fair - ask - entry fee >= 3c; (2) expected round
  trip = (bid + 0.6 x (fair - mid) - 0.5c slippage) - ask - entry fee - exit
  fee >= 0.5c, using the executable BID for the exit leg. Fee 0.0695·p(1-p),
  banker's rounding per fill; no rebate counted.
- Entry: limit BUY at the ask, IMMEDIATE-OR-CANCEL, previewed (the preview
  must echo IOC or nothing is sent). Size = min(2 contracts, $1 / price, clip,
  displayed ask size, displayed bid size). One position at a time.
- Exit: position-reducing SELL of the held side at its bid, IOC, previewed,
  bounded by the final gate to the held quantity. Triggers: remaining edge
  <= 0; or 30 s unless remaining edge >= 1c; 5 min at the latest. No pair-cap
  exception; if a SELL is refused the position is held inside the existing $1
  residual cap and settles at worst.
- PMUS_EDGE_TAKER_ONLY=1: no maker quoting at all during the campaign.

## Campaign parameters

- Release: see the release line in the cover message (disarmed RC).
- Market: ONE owner-named live US-sports moneyline per window
  (PMUS_RN1_PIN=<slug>, PMUS_TWO_SIDED_MAX_MARKETS=1), the pin mechanism used
  for MIN-POR.
- Duration: up to 3 windows (one game each), or until 20 round trips, whichever
  comes first. Expected ~3-6 round trips per game.
- New settings on top of deployment 54557d4e's env (everything else unchanged):
  PMUS_EDGE_TAKER=1, PMUS_EDGE_TAKER_ONLY=1, PMUS_TWO_SIDED_ALLOW_TAKER=1,
  PMUS_EDGE_TAKER_MAX_TRADES=20, PMUS_RN1_PIN=<slug>, lock window
  <start>/<end>.

## Maximum exposure

- Per trade: <= $1 notional (<= 2 contracts, <= displayed size both sides).
- At any time: one position, so <= $1 at risk (inside the $12/market and $1
  one-sided residual caps).
- Campaign: entries stop at 20 trades or the existing $3 campaign stop
  (realized + open, counting resting). Worst case ≈ $3 + one open position
  ≈ $4. Fees ≈ $0.06 per round trip at 1.8 contracts.

## Success criteria (decided before any live trade)

- PRIMARY: >= 15 completed round trips with realized (venue-filled, both fees,
  no rebate) mean net per contract >= +1.5c and total realized net > 0.
- FAIL: mean realized net per contract <= 0 after >= 10 round trips -> stop,
  no scaling, reassess.
- INCONCLUSIVE: fewer than 10 round trips by the end of the windows.
- Also measured: entry fill rate (IOC fills / attempts), realized vs expected
  round trip per trade, fair-to-send latency, SELL acceptance and fill rate.
- Labels: submitted -> filled -> realized (round trip closed by venue fills);
  any position held to settlement is reported separately. No rewards counted.

## Stopping conditions

- 20 entries reached (code), or the $3 campaign stop (code).
- Window end: relock (existing lock window); no automatic relaunch.
- Account-risk unreadable -> fail closed (existing). Watchdog / emergency halt
  -> cancel and stop (existing).
- Operator stop: the FIRST venue-refused SELL exit, or any realized loss on
  one round trip above $0.50 -> I relock immediately and report.
- Preview not echoing IOC -> nothing sent (code).

## Known risks

- The bot has never sent a SELL; the first live exit is the first test of it
  (the owner's own manual SELL_LONG orders on 25 Nov show the venue accepts
  them; every SELL is previewed first).
- US-sports round-trip economics are in-sample; sample spacing in the tapes was
  ~3 s, so real latency and queue effects may reduce the edge.
- Account evidence suggests a historical fee coefficient of 0.085-0.095; the
  simulation stays positive at 0.095 (+2.4c on the signal analysis's simpler
  rule).
