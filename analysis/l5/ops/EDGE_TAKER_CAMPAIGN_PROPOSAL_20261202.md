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

One market at a time (PMUS_TWO_SIDED_MAX_MARKETS=1), one lock window per
market, the market pinned for its window (PMUS_RN1_PIN, as for MIN-POR). Each
window is opened by a variable update + redeploy at its start and relocked at
its end; if a window is not opened, nothing trades (fail-safe).

| # | Market slug | Window (UTC) | Live hours | Basis |
|---|---|---|---|---|
| 1 | aec-nba-den-phi-2026-12-02 | 2026-12-03 00:00 - 02:45 | 2.75 | deep PMUS + intl books (1c spread) |
| 2 | aec-nba-min-lac-2026-12-02 | 2026-12-03 03:30 - 06:15 | 2.75 | deep PMUS + intl books (1c spread) |
| 3 | aec-atp-geobla-filpla-2026-12-03 | 2026-12-03 08:30 - 10:45 | 2.25 | tennis singles: unseen-data result (+4.8c) |
| 4 | aec-nba-cle-chi-2026-12-03 | 2026-12-04 01:00 - 03:45 | 2.75 | intl listed; PMUS book thinner ($4-5k top 5) |
| 5 | aec-nba-uta-por-2026-12-03 | 2026-12-04 03:45 - 06:15 | 2.50 | intl listed; PMUS book thin ($2-3k top 5) |

Total ≈ 13 market-hours (≥ 11.5 needed for ~15 round trips at 1.3/h).
The campaign ends at whichever comes first: 20 entries, a latch halt, or the
end of window 5.

New settings on top of deployment 54557d4e's env (everything else unchanged):
PMUS_EDGE_TAKER=1, PMUS_EDGE_TAKER_ONLY=1, PMUS_TWO_SIDED_ALLOW_TAKER=1,
PMUS_EDGE_TAKER_MAX_TRADES=20, PMUS_EDGE_TAKER_RT_LOSS_STOP=0.50,
PMUS_EDGE_TAKER_CUM_LOSS_STOP=3, PMUS_TWO_SIDED_MAX_MARKETS=1,
PMUS_RN1_PIN=<window's slug>, lock window <window start>/<window end>.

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

## Stopping conditions (all automatic, in the bot, independent of any session)

- 20 entries (attempts, cumulative; persisted in the bot's book).
- Persisted taker latch (book.d["edge_taker"]; never reset by a new window,
  restart or redeploy; cleared only by the owner): halts NEW entries, exits
  continue, on
  - the first venue/preview-refused SELL exit;
  - any single round trip with net <= -$0.50;
  - cumulative taker net - $1 (next trade's worst case) <= -$3.
- Existing per-window $3 campaign stop (realized + open + resting), account
  limit fail-closed, emergency halt / watchdog, safety latch.
- Window end: relock; no automatic relaunch. EXIT-ONLY GRACE: for 10 min
  after a timed window ends (PMUS_EDGE_TAKER_EXIT_GRACE_S=600, code default)
  only the taker's position-reducing SELL may be sent, bounded to the held
  quantity; no entry, BUY or maker order; the emergency halt and safety latch
  still refuse it. A lock-blocked exit is held (never latched); the position
  stays on the book, reconciled and settlement-checked, and its exit resumes
  if a later window opens for it. Before switching markets the bot must be
  flat; otherwise the next window is not opened until the position exits or
  settles.
- Preview not echoing IOC -> nothing sent.

## Known risks

- The bot has never sent a SELL; the first live exit is the first test of it
  (the owner's own manual SELL_LONG orders on 25 Nov show the venue accepts
  them; every SELL is previewed first).
- US-sports round-trip economics are in-sample; sample spacing in the tapes was
  ~3 s, so real latency and queue effects may reduce the edge.
- Account evidence suggests a historical fee coefficient of 0.085-0.095; the
  simulation stays positive at 0.095 (+2.4c on the signal analysis's simpler
  rule).
