# Phased Win-Win policy (`phased=1` in L5_BTC5M_WINWIN_SEED_PARAMS): gap review and design (OFFLINE)

## Gaps in 5619fd81 (unphased policy, unchanged by default)
- EARLY: one seed lot per side only (`seed_qty`), then nothing new while flat (SEED_FAILED). No repeated
  acquisition or replenishment.
- MIDDLE: accumulation (PROTECTED_ACCUMULATION) required an established Win-Win (hw > 0). Adds were only
  "side cheap vs its own lots by `swing`". Before hw > 0 (SEED_PARTIAL), only a completion at a fixed pair
  discount (`swing`), judged per pair against lot averages, not on the aggregate payoff vector.
- LATE: `t >= last_add_s` sends nothing at all. No time-rising completion; residual left as is.
- Pre-existing edge: unphased SEEDING after the seed window with a foreign pending order reaches the
  protected branch with hw None and raises TypeError (the executor catches it: "ERROR:TypeError", no order).
  Not changed (default path kept byte-identical).

## Phased policy (default off)
Phases by seconds into the window: EARLY < early_until_s (120) <= MIDDLE < late_from_s (210) <=
LATE_COMPLETION < complete_until_s (295) <= LATE. Decisions use the aggregate inventory payoff vector with all
outstanding orders reserved at worst (any subset, any partial fill), fees included.
- COMPLETE (all phases before LATE): buy the outcome with the lowest reserved payoff, q <= payoff gap, at
  min(maker bid, 1 - d(t) - fee). Allowed iff the whole-inventory worst case strictly improves once filled
  (concavity: then >= before at every partial fill) and price + fee <= mid. d(t) falls from disc_early 0.20 to
  disc_late 0.02, so completion grows more aggressive and may deploy more capital late; caps still bind.
- EXTEND (EARLY/MIDDLE): replenish a side `swing` below its own average lot cost.
- ACQUIRE (EARLY): repeated acquisition of either side; no initial profitable pair required.
- EXTEND/ACQUIRE keep the reserved floor >= threshold (protected) or >= -seed_downside_usd (unprotected).
- LATE_COMPLETION: only COMPLETE. A residual with no improving completion is held; the module never sells.
Every order is a post-only maker BUY through the executor's `_place`; every executor cap is unchanged.
No accumulation rule is established by settled evidence.
