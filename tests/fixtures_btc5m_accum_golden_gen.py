"""Deterministic decision grid for the accumulation default-off identity
test. Imports only `src`; run against any tree to print its decisions.
The committed golden (tests/fixtures_btc5m_accum_golden.json) was produced
by running this file against 2c252665 (pre-accumulation)."""
import itertools
import json
import os
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src import l5_btc5m_controller as C  # noqa: E402

STRADDLE = dict(entry_mode="STRADDLE", straddle_book_relative=True,
                straddle_requote_ticks=1, clip_usd=D("0.05"),
                straddle_max_side_usd=D("0.30"),
                straddle_max_unmatched_usd=D("0.10"),
                straddle_max_window_loss_usd=D("0.20"),
                straddle_leg_max_age_s=60.0,
                straddle_pair_ceiling=D("0.96"), straddle_price=D("0.45"),
                straddle_fill_model_measured=True)


def params(kind):
    if kind == "default":
        return C.Params()
    p = C.Params(**STRADDLE)
    return C.with_ev_waiver(p) if kind == "probe" else p


INVS = [{}, {"UP": {"qty": "0.08", "cost": "0.048"}},
        {"UP": {"qty": "0.16", "cost": "0.096"},
         "DOWN": {"qty": "0.05", "cost": "0.019"}},
        {"DOWN": {"qty": "0.12", "cost": "0.05"}}]
RESTS = [[], [{"id": "r1", "side": "UP", "price": "0.58", "qty": "0.08",
               "age_s": 5, "reason": "STRADDLE_LEG"}],
         [{"id": "r2", "side": "DOWN", "price": "0.36", "qty": "0.10",
           "age_s": 70, "reason": "ACCUMULATE_EXTEND"}]]
BOOKS = [("0.60", "0.62"), ("0.30", "0.33"), ("0.02", "0.04"),
         ("0.95", "0.97")]


def cases():
    for kind, inv, rest, (b, a), p, t, age in itertools.product(
            ("default", "straddle", "probe"), INVS, RESTS, BOOKS,
            ("0.75", "0.40", None), (30.0, 200.0, 280.0), (1.0, None)):
        yield dict(kind=kind, inventory=inv, resting=rest,
                   book={"bid": b, "ask": a, "age_s": 0.1}, p_up=p,
                   t=t, p_age_s=age)


def run(acc=None):
    os.environ[C.CONTROLLER_ENV] = "ON"
    out = []
    for c in cases():
        kw = {} if acc is None else {"accumulation": acc}
        r = C.decide(book=c["book"], t_in_window_s=c["t"],
                     inventory=c["inventory"], resting=c["resting"],
                     params=params(c["kind"]), p_up=c["p_up"],
                     p_source="TEST", p_age_s=c["p_age_s"],
                     loss_room_usd="0.50", **kw)
        out.append(json.loads(json.dumps(
            {k: r.get(k) for k in ("action", "why", "orders", "evaluation")},
            sort_keys=True, default=str)))
    return out


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
