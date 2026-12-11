# Player props and set/period winners: adverse selection vs rewards (offline, 11 Dec)

Read-only. Input: the 11 Dec ~14:05Z public book snapshot in `../discover_kinds/inventory.json`
(one snapshot, mostly pre-game; live-period programme rows applied to that snapshot). No network,
no venue reads, nothing deployed. **No live trading is proposed.** Script: `adverse.py` -> `adverse.json`.
All reward figures are MODELLED (pool / period hours x our share with 1 contract at each touch;
pool treated per market per period, which the venue has not confirmed).

## 1. Where the modelled reward comes from: being the sole maker at the touch

Live-period rows, "sole" = fewer than 1 contract resting at one of the two touches.

| kind | rows | sole-side rows | modelled $/ct-h, median sole | median crowded | share of modelled $ from sole rows |
|---|---|---|---|---|---|
| player prop | 13 | 6 | **1.565** | 0.013 | **99.5%** |
| set/period/map winner | 12 | 6 | 0.171 | 0.076 | 78% |
| moneyline (reference) | 14 | 5 | 0.224 | 0.002 | 84% |

The prop "10-20x moneyline" rate in RESULT 6.3 is almost entirely NBA prop books where one side is
empty (best bid 0 contracts, e.g. the $28.65/ct-h points prop). With anyone else resting, prop rates
fall to ~1c/ct-h, i.e. moneyline level. **Being alone at the touch is the same condition that makes
every taker fill us.** The economics are a bet that takers are uninformed.

## 2. Adverse-selection exposure by kind (qualitative, from structure; not measured)

- **NBA/NHL player props:** prices move on discrete, public, latency-sensitive news (line-ups,
  injuries, minutes, foul trouble; live: each made shot/point changes the prop). Our fair for props
  (`pmus_sports_prop_fair`) is not a sub-second event feed. Empty-side books mean no other maker is
  willing to quote there; the takers who arrive are most likely the ones with fresher information.
  Expected markout: strongly negative, magnitude unknown.
- **Table-tennis/tennis set winners, hockey period winners, esports map winners:** live, every point
  or goal reprices the market by several cents to tens of cents within seconds. A resting touch quote
  is picked off whenever the scorer/stream is ahead of us -- a pure latency contest we cannot win
  with the current loop (LOOP_S, REST polling). Touch sizes 0.1-5 contracts: again near-sole maker.
- **Moneyline reference:** our own live moneyline residual markout was about **-2.5c per contract** (residual estimate, RESULT 6.3)
  and the corrected bot-era net (RESULT 6.1) was -$54.71 including $18.06 credited, although the same model
  class gave positive modelled reward. Modelled-reward-to-credited conversion has been poor.

## 3. Break-even markout (what the reward could absorb)

Break-even adverse markout per filled contract = modelled $/ct-h / fills per resting ct-h.

| kind | fills/ct-h | sole median | crowded median |
|---|---|---|---|
| prop | 0.25 / 1 / 4 | 626c / 157c / 39c | 5.3c / 1.3c / 0.3c |
| set/period winner | 0.25 / 1 / 4 | 68c / 17c / 4.3c | 30c / 7.6c / 1.9c |
| moneyline | 0.25 / 1 / 4 | 90c / 22c / 5.6c | 0.7c / 0.2c / 0.04c |

Read with care:
- The sole-maker "break-even" numbers above 100c are meaningless: they rest on (a) the per-market
  pool assumption (if the $500 NBA live pool is shared across the ~308 markets in that programme, the
  rate is ~300x smaller), (b) a single snapshot where nobody else was quoting, which will not last once
  we rest there, and (c) the UTC-day $1 minimum (section 6.2): a day under $1 total is paid nothing.
- Crowded books, which is where an uninformed-flow assumption is least wrong, break even only at
  markouts of ~0.3-8c per fill: the same order as, or smaller than, the -2.5c we measured on
  moneylines, and props/set winners should be worse than moneylines.

## 4. What could not be measured offline, and what would

- **Markout proxy from public trades/BBO: not computed.** No public trade tape or BBO time series
  for prop or set-winner markets is in our files, and this pass is offline. The proxy needed: for
  each public trade at the touch, mid at t+10 s / 60 s / 5 min minus trade price, signed by aggressor,
  split by "touch had < 1 contract other size" vs not. A read-only recorder of `/v1/markets/{slug}/book`
  plus trades on ~20 prop and ~20 set-winner markets over a few days would give it. Not run.
- **Reward pool scope** (per market vs per programme) for prop programmes: confirm from credited rows
  before any rate is trusted.
- **No settled or credited evidence on our account** for any prop or set-winner market.

## 5. Conclusion

Prop and set-winner rewards look large only where we would be the sole maker, which is exactly the
condition for the worst adverse selection (news-driven props, point-by-point set winners). In crowded
books their modelled rate is moneyline-sized and below our measured moneyline markout. **No evidence
supports a positive reward-adjusted edge; nothing here justifies a shadow-to-live step.** The useful
next step, if any, is the read-only markout recorder in section 4, and only if it serves the hybrid
controller's reward economics.
