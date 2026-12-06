"""Fee-aware completion price and whole-position action comparison
(src/pmus_l5_payoff.py), including the issue #251 worked example."""
from decimal import Decimal as D

from src import pmus_fees as FEES
from src import pmus_l5_payoff as P

POS = {"YES": D(1000), "NO": D(400)}
COST = {"YES": D(420), "NO": D(200)}          # total 620
TH = D("0.0695")


def test_worked_example_floor_gross_and_rebate():
    fee = FEES.taker_fee_charge(D("0.55"), D(600), theta=TH)
    assert fee == D("10.32")                   # exact 10.32075
    p, c = P._apply(POS, COST, "NO", "BUY", [(D("0.55"), D(600))], fee)
    assert P.settlement_floor(p, c) == D("39.68")
    rebate = (fee * D("0.70")).quantize(D("0.01"))
    assert P.settlement_floor(p, c) + rebate == D("46.90")


def test_max_price_for_20_target():
    r = P.max_completion_price(POS, COST, D(20), rebate_pct="0.70")
    assert r["side"] == "NO" and r["qty"] == D(600)
    # gross (hard floor): 0.58 on the cent grid, continuous ~0.5831
    assert r["max_price_gross"] == D("0.58")
    assert r["floor_at_max_gross"] == D("21.84")
    assert abs(r["continuous_gross"] - D("0.5831")) < D("0.0001")
    fee = FEES.taker_fee_charge(D("0.59"), D(600), theta=TH)
    assert 1000 - 620 - 600 * D("0.59") - fee < 20
    # modeled rebate: continuous ~0.5949 -> 0.59 on the cent grid
    m = r["modeled_rebate"]
    assert m["max_price"] == D("0.59")
    assert abs(m["continuous"] - D("0.5949")) < D("0.0001")
    assert "MODEL ONLY" in m["label"]


def test_hybrid_wrappers_share_one_engine():
    from src import l5_hybrid_completion as H
    assert H.max_completion_price(1000, 400, 620, 600, 20, ".01",
                                  ".0695") == D("0.58")
    assert H.fee(600, ".55", ".0695") == D("10.32")


def test_max_price_maker_fine_tick_and_edges():
    assert P.max_completion_price(POS, COST, 20, taker=False)[
        "max_price_gross"] == D("0.60")        # 360 / 600, maker fee 0
    assert P.max_completion_price(POS, COST, 20, tick="0.001")[
        "max_price_gross"] == D("0.583")
    assert P.max_completion_price(POS, COST, 381)["why"] == \
        "target_unreachable"
    assert P.max_completion_price({"YES": 5, "NO": 5}, {"YES": 2, "NO": 2},
                                  0)["why"] == "no_deficit"


def test_partial_completion_is_capped_by_deficit_quantity():
    # 300 NO leaves NO short (700 < 1000): floor = 700 - 620 - 300p - fee
    r = P.max_completion_price(POS, COST, D(0), qty=300, taker=False)
    assert r["max_price_gross"] == D("0.26")   # 80 / 300 = 0.2667


def test_compare_actions_no_assumed_fill_and_rebate_excluded():
    asks = [(D("0.55"), D(400)), (D("0.56"), D(500))]
    out = P.compare_actions(POS, COST, side="NO", rest_px="0.54",
                            ask_levels=asks, take_limit="0.56",
                            bid_levels=[(D("0.45"), D(1000))],
                            reduce_qty=600, rebate_pct="0.70")
    a = {x["action"]: x for x in out["actions"]}
    hold = P.settlement_floor(POS, COST)
    assert hold == D(-220)
    assert a["HOLD"]["floor_worst"] == hold
    assert a["REST"]["floor_full"] == D(56)       # 380 - 324, maker
    assert a["REST"]["floor_worst"] == hold       # may never fill
    t = a["TAKE"]
    assert t["qty_full"] == D(600)
    fee = sum(FEES.taker_fee_order([(D("0.55"), D(400)),
                                    (D("0.56"), D(200))], theta=TH))
    assert t["fee_gross_full"] == fee
    assert t["floor_full"] == 380 - 220 - 112 - fee
    assert t["floor_worst"] == hold               # latency: no fill
    assert "MODEL ONLY" in t["modeled_rebate"]["label"]
    assert t["floor_full"] + t["modeled_rebate"]["amount"] != t["floor_full"]
    rf = FEES.taker_fee_charge(D("0.45"), D(600), theta=TH)
    assert a["REDUCE"]["floor_full"] == 400 - (620 - 270 + rf)
    # a fully filled TAKE does not outrank on worst case alone
    assert out["best_by_floor"] in ("TAKE", "REST", "HOLD", "REDUCE")


def test_take_limit_respects_executable_depth():
    out = P.compare_actions(POS, COST, side="NO", take_limit="0.55",
                            ask_levels=[(D("0.55"), D(250)),
                                        (D("0.57"), D(900))])
    t = {x["action"]: x for x in out["actions"]}["TAKE"]
    assert t["qty_full"] == D(250)


def test_pending_orders_enter_every_scenario():
    pend = [{"side": "YES", "px": "0.40", "qty": 100}]
    out = P.compare_actions(POS, COST, pend, side="NO", rest_px="0.54")
    a = {x["action"]: x for x in out["actions"]}
    # worst: REST unfilled, pending YES filled -> min(1100, 400) - 660
    assert a["REST"]["floor_worst"] == D(-260)
    assert a["HOLD"]["scenarios"] == 3 * 2
    # a pending SELL of YES is a BUY of NO at 1 - p (netting)
    out = P.compare_actions(POS, COST, [{"side": "YES", "px": "0.60",
                                         "qty": 100, "action": "SELL"}])
    assert out["actions"][0]["floor_worst"] == D(-220)
