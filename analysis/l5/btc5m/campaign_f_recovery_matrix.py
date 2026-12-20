"""Offline Campaign F recovery price sensitivity. Run from repo root with
python -m analysis.l5.btc5m.campaign_f_recovery_matrix

Reported quotes are snapshots, never proof of an executable fill. This is a
one-decision bound. It does not infer an order queue, latency, cash, portfolio
admission or later maker fills. A missing second fill remains exposed.
"""
from decimal import Decimal as D, ROUND_DOWN

from src import l5_btc5m_taker_open as TO
from src import l5_btc5m_execution as X


# window, held, held price, observed opposite offer, later maker price if known
CASES = [
    ("15:00", "DOWN", ".35", ".67", ".54"),  # normalized side for price comparison
    ("15:00", "DOWN", ".35", ".69", ".54"),
    ("15:15", "DOWN", ".25", ".79", None),
    ("15:20", "UP", ".29", ".72", None),
    ("15:20", "UP", ".29", ".80", None),
    ("15:25", "DOWN", ".29", ".71", None),
    ("15:25", "DOWN", ".29", ".72", None),
]


def compare(held, price, offer, fraction, later_maker=None, depth="400"):
    heavy, ask, size = D(price), D(offer), D(".50")
    target = (size * D(fraction)).quantize(D(".01"), rounding=ROUND_DOWN)
    light = "UP" if held == "DOWN" else "DOWN"
    # Only the offered side is relevant. One tick spread and ample depth
    # are explicit modeling assumptions, not reconstructed tape.
    bid = ask - D(".01") if light == "UP" else 1 - ask
    book = dict(bid=bid, ask=bid+D(".01"), bid_shares=D(depth), ask_shares=D(depth))
    result = TO.plan_light_partial(
        book=book, cfg=dict(pair_cap=D("1.15"), pair_ceiling_all_in=D("1.15"),
                            max_open_loss_usd=D(".04")), light=light, gap=target,
        heavy_avg=heavy, room_usd=D(".04"), coef=D(".11"), slip_ticks=0,
        haircut=X.TAKER_DEPTH_HAIRCUT, min_qty=X.MIN_QTY, per_contract=D(".08"),
        venue_rounding=True, risk_ok=lambda legs: (True, None))
    out = dict(target=target, refusal=result.get("why"))
    if not result["ok"]:
        return out
    (_, qty, limit, fee), = result["legs"]
    cost = size * heavy + qty * limit + fee
    out.update(qty=qty, fee=fee, if_held_wins=size-cost,
               if_opposite_wins=qty-cost, residual=size-qty,
               guard_loss=D(result["marginal_loss_usd"]))
    if later_maker is not None:
        maker = D(later_maker)
        out.update(if_remainder_fills=size-cost-(size-qty)*maker,
                   maker_profit_forgone=qty*(limit-maker)+fee)
    return out


if __name__ == "__main__":
    for window, held, price, ask, later in CASES:
        for fraction in (".25", ".50", ".75", "1"):
            row = compare(held, price, ask, fraction, later)
            print(window, held, price, ask, fraction,
                  " ".join(f"{k}={v}" for k, v in row.items()))
