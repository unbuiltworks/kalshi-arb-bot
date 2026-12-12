"""Pre-registered policy grid (frozen before any held-out evaluation). SIMULATED."""
import itertools
LADDERS = {
    "L90": ([0.90], [1]),
    "L80": ([0.80], [1]),
    "L70": ([0.70], [1]),
    "STAG": ([0.80, 0.70, 0.60], [1, 1, 1]),
}
ADAPT = {
    "hold": dict(adapt_t=None),
    "a96": dict(adapt_t=240, adapt_cap=0.96),
    "a100": dict(adapt_t=240, adapt_cap=1.00),
}


def grid():
    out = {}
    for ot, side, (ln, (lv, wt)), (an, ad) in itertools.product(
            (5, 30), ("alt", "cheap"), LADDERS.items(), ADAPT.items()):
        name = "t%d_%s_%s_%s" % (ot, side, ln, an)
        out[name] = dict(open_t=ot, side=side, levels=lv, weights=wt, **ad)
    # asymmetric sizing on the payoff vector (deep rungs weighted up, over-completes the cheap side);
    # floor protection keeps an established lock (always on in the grid)
    for ot in (5, 30):
        out["t%d_alt_STAGASYM_a96" % ot] = dict(open_t=ot, side="alt", levels=[0.80, 0.70, 0.60],
                                                weights=[1, 1, 2], comp_mult=1.33, adapt_t=240, adapt_cap=0.96)
    return out


# comparison arms (not selectable)
COMPARE = {
    # proxy of arm A's completion discipline at 531a4aad: maker open, immediate maker complement capped at
    # pair cost 0.96 (completion lag ~14 s live).  NOT the controller code; same tape and fill model.
    "A_proxy": dict(open_t=5, side="alt", levels=[0.96], weights=[1], adapt_t=None),
    # selective taker completion at t>=240 when combined <= cap, replay-only
    "TAKER_L80_t96": dict(open_t=5, side="alt", levels=[0.80], weights=[1], adapt_t=240, adapt_cap=0.96, taker=True),
    "TAKER_STAG_t100": dict(open_t=5, side="alt", levels=[0.80, 0.70, 0.60], weights=[1, 1, 1], adapt_t=240,
                            adapt_cap=1.00, taker=True),
}
SELECTION_RULE = ("Select the single grid policy with the highest TRAIN mean net/window; held-out reports it, "
                  "A_proxy and the taker arms once.  Split: chronological, first 60% of windows train.")
