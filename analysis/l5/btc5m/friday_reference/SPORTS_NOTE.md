# Applying the Friday inventory economics to sports (design note)

Design note only. Nothing here is implemented, deployed or authorized. It restates the BTC5m
reference in venue-neutral terms and says what a sports market needs in addition. A fuller comparison
against the sports controller is in `analysis/l5/sports/winwin/WINWIN_SHARED_CONTROLLER_20261207.md`
on `origin/dev/pmus-sports-rc52`.

## What carries over unchanged

The Friday accounting is market-agnostic. For any two-outcome market with sides A and B:

- state after every fill: `qty_A`, `qty_B`, `cost_A`, `cost_B`, fees;
- `pnl_if_A = qty_A − cost − fees`, `pnl_if_B = qty_B − cost − fees`, `floor = min` of the two;
- Win-Win when the floor is ≥ 0.

The same four rules produced Friday's result and can be stated without reference to BTC:

1. **Maker-first small clips at the touch on both sides**, replenished after each fill.
2. **Floor guard**: once a position exists, an order may lower the floor by at most a fixed dip
   (Friday: $0.02); a buy of the lighter side is always allowed if it raises the floor.
3. **Heavy side held**: do not add to the larger side below its cost.
4. **Completion-only taker**, admitted only when held average + offer + fee is under a hard pair cap
   (Friday: 0.90) and under a small notional cap; **no forced pairing** otherwise.

`rebuild_windows.py` works on any fill ledger with `side`, `qty`, `own_price`, `venue_fee`; a sports
ledger only needs the two sides mapped to UP/DOWN.

## What does not carry over, and the sport-specific replacement

| BTC5m property | Sports difference | Control needed |
|---|---|---|
| Price oscillates around 0.5 for most of a 5-minute window, so both sides get touched (Friday: 55 of 63 Win-Win breaks restored, median 10.5 s) | Pre-game prices drift slowly; in-play prices **jump** on scores and do not come back. Completion by mean reversion cannot be assumed. | A **sport-specific fair value** per market (sharp external line pre-game; score-and-clock model in play). Quote a side only when its bid is at or below fair minus a margin. BTC5m quoted from the book alone; sports must not. |
| Friday's loss was the unguarded opening leg (4 windows, −$0.1627, the filled side fell 10–28c in 30 s) | The same adverse selection, but larger and permanent: a goal, a break of serve, an injury, a lineup or weather announcement | **Event guard**: cancel all resting orders on a scoring or suspension signal and around known information times (lineups, toss, tip-off, period ends). Size the opening clip so that its whole cost is an acceptable loss, because that is the one fill the floor guard cannot bound. |
| 300-second horizon; the residual settles in minutes | Hours to days; capital is tied up and several correlated markets exist per game (moneyline, spread, total, props) | Residual cap **per game** across all its markets, not per market; a cap on the time an unmatched leg may be held before new opens on that game stop (not a forced taker exit). |
| One market at a time, same contract every window | Many games, uneven liquidity, wide spreads | Keep one-market-at-a-time execution; require a two-sided book inside a maximum spread before the first clip, since a pair cost under the cap must be reachable at all. |
| Fees were $0 at this size | Fee schedules differ by venue and category and are not negligible at larger size | Put the venue's actual fee in `fees`; the pair cap is on cost **including** fee. Count rebates or rewards only once credited. |
| Binary, always settles to one side | Draws (three-way soccer), pushes on spreads and totals, voids and postponements | Restrict the first version to strictly two-outcome markets with no push and no draw; treat void as a third state that returns cost, and exclude markets where a void is plausible on one leg only. |

## Minimal sports rule set (proposal)

- Open: maker clip on a side only if `bid ≤ fair − margin` and the event guard is clear.
- After the first fill: floor guard with a fixed dip; heavy side held; lighter side always quotable up
  to the pair cap minus the held average.
- Taker: completion of the unmatched quantity only, pair cost including fee ≤ a hard cap, small
  notional cap, separate authorization.
- No forced pairing; the residual is bounded in advance by the opening clip, the dip and the per-game cap.
- Evidence standard is unchanged: replay, shadow, bounded probe, settlement audit, and the same
  per-fill state table and Win-Win accounting as this directory.

The one thing sports adds is a real fair value. On Friday the opening leg had no information edge and
the campaign was roughly break-even as a result (matched +$0.2735, residual −$0.2423). A sports
version whose opening leg is no better informed should be expected to do no better.
