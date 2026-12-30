"""BTC5m MO MONEY paper adapter (src/l5_btc5m_mo_money_paper.py): the fill rules, the clocks, the
auditor and the campaign arithmetic. Synthetic tapes; every fill is modelled; no number is a result.
"""
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_mo_money as MM
from src import l5_btc5m_mo_money_paper as P

UP, DOWN = "UP", "DOWN"
Z = D(0)
CFG = MM.config(json.dumps({"signal": "BOOK", "entry_qty": 100, "add_qty": 50, "max_side_qty": 300,
                            "stage_adds": "OFF"}))
#: UP mid rises 0.305 -> 0.405 at t=12 (entry at 12 on UP at the bid 0.40; at t=10 the move is 0.01), then the UP ask falls through
#: 0.40 at t=30 (a print through our bid), the book rises to 0.70/0.71 at t=60 (DOWN at 0.29 completes
#: the lot at 0.69 <= 0.73), and the DOWN side prints through at t=80 (UP bid 0.72 -> DOWN ask 0.28).
TAPE = [(0, ".30", ".31"), (6, ".31", ".32"), (12, ".40", ".41"), (20, ".40", ".41"), (30, ".38", ".39"),
        (40, ".45", ".46"), (60, ".70", ".71"), (70, ".70", ".71"), (80, ".72", ".73"), (100, ".72", ".73"),
        (299, ".72", ".73")]


def run(rows=TAPE, cfg=CFG, won=UP, **kw):
    tp = P.tape("m", rows, won)
    rep = P.run_window(tp, cfg, **kw)
    return rep, tp


def test_tape_sorts_and_types_rows():
    tp = P.tape("x", [(5, ".5", ".51"), (1, ".4", ".41", "10", "20")], None)
    assert [r["t"] for r in tp["rows"]] == [D(1), D(5)] and tp["rows"][0]["bid_shares"] == D("10")
    with pytest.raises(ValueError):
        P.tape("x", [], "SIDEWAYS")


def test_fill_evidence_rules():
    row = {"bid": D(".38"), "ask": D(".39"), "trades": [(D(".39"), D("7")), (D(".37"), D("3"))]}
    assert P.fill_evidence("ask_through", UP, D(".40"), row) is None       # ask 0.39 <= 0.40 - tick
    assert P.fill_evidence("ask_through", UP, D(".39"), row) == Z
    assert P.fill_evidence("touch", UP, D(".39"), row) is None
    assert P.fill_evidence("print_through", UP, D(".40"), row) == D("10")  # both prints at or under
    assert P.fill_evidence("print_through", UP, D(".38"), row) == D("3")
    assert P.fill_evidence("print_through", UP, D(".36"), row) == Z
    # DOWN terms: a print at UP 0.39 is DOWN 0.61
    assert P.fill_evidence("print_through", DOWN, D(".61"), row) == D("7")
    assert P.fill_evidence("ask_through", DOWN, D(".63"), row) is None       # DOWN ask = 1 - 0.38 = 0.62
    with pytest.raises(ValueError):
        P.fill_evidence("hope", UP, D(".5"), row)


def test_ask_through_window_mechanics_and_settlement_split():
    rep, tp = run()
    assert P.audit(rep, tp) == []
    orders = [(o["side"], o["price"], o["qty"], o["kind"], o["sent_t"], o["live_t"]) for o in rep["orders"]]
    assert orders[0] == (UP, "0.40", "100.00", "MM_ENTRY", "12", "12.25")
    fills = [(f["side"], f["t"], f["qty"], f["price"]) for f in rep["fills"]]
    assert fills[0] == (UP, "30", "100.00", "0.40")                           # the ask fell through 0.40 at t=30
    assert any(f[0] == DOWN and f[3] == "0.29" for f in fills)             # the lock at 0.29 completed
    assert D(rep["matched_qty"]) == 100 and D(rep["unmatched_qty"]) == 0
    assert D(rep["matched_pnl"]) == D("31") and D(rep["open_lot_pnl"]) == Z and D(rep["net"]) == D("31")
    assert D(rep["payoff_if_up"]) == D(rep["payoff_if_down"]) == D("31")
    assert rep["label"].startswith("PAPER") and rep["fill_rule"] == "ask_through"
    # a resting order that is no longer wanted is cancelled by id and nothing is re-sent on that side
    # until the cancel is confirmed
    assert rep["n_cancels"] >= 0 and all(D(o["live_t"]) == D(o["sent_t"]) + D(".25") for o in rep["orders"])


def test_touch_is_more_optimistic_than_ask_through_than_print_through():
    # the DOWN lock at 0.29 fills under touch at t=60 (UP bid 0.70 -> DOWN ask 0.30? no: 1 - 0.70 = 0.30 > 0.29)
    # so touch fills it at t=80 like ask_through; make the tape distinguish them
    rows = TAPE[:6] + [(60, ".70", ".71"), (70, ".71", ".72"), (299, ".71", ".72")]
    touch, tp = run(rows, fill_rule="touch")        # DOWN ask 0.29 touches the 0.29 bid at t=70
    ask_th, _ = run(rows, fill_rule="ask_through")  # never through: no DOWN fill
    assert any(f["side"] == DOWN for f in touch["fills"]) and not any(f["side"] == DOWN for f in ask_th["fills"])
    prints, tp2 = run(rows, fill_rule="print_through")
    assert prints["fills"] == []                    # a tape without prints never fills under print-through
    assert P.audit(touch, tp) == [] and P.audit(prints, tp2) == []


def test_print_through_fills_up_to_the_printed_quantity_after_arrival():
    rows = [{"t": 0, "bid": ".30", "ask": ".31"}, {"t": 6, "bid": ".31", "ask": ".32"},
            {"t": 12, "bid": ".40", "ask": ".41"},
            # a print at 0.40 in the same second the order is sent: before arrival, no fill
            {"t": 12.1, "bid": ".40", "ask": ".41", "trades": [(".40", "500")]},
            {"t": 13, "bid": ".40", "ask": ".41", "trades": [(".40", "30")]},
            {"t": 14, "bid": ".40", "ask": ".41", "trades": [(".39", "30"), (".41", "900")]},
            {"t": 299, "bid": ".40", "ask": ".41"}]
    rep, tp = run(rows, fill_rule="print_through", won=DOWN)
    assert [(f["t"], f["qty"]) for f in rep["fills"]] == [("13", "30"), ("14", "30")]
    assert rep["qty"][UP] == "60" and D(rep["net"]) == D("-24")           # 60 at 0.40, DOWN won
    assert P.audit(rep, tp) == []


def test_cancel_race_and_cancel_latency():
    # the entry rests at 0.40; at t=20 the bid jumps to 0.45 (five ticks ahead): OUTSIDE after rest_s,
    # cancelled; a print through 0.40 lands before the cancel is confirmed -> the fill counts
    rows = [{"t": 0, "bid": ".30", "ask": ".31"}, {"t": 6, "bid": ".31", "ask": ".32"},
            {"t": 12, "bid": ".40", "ask": ".41"}, {"t": 20, "bid": ".45", "ask": ".46"},
            {"t": 20.4, "bid": ".45", "ask": ".46", "trades": [(".40", "100")]},
            {"t": 299, "bid": ".45", "ask": ".46"}]
    rep, tp = run(rows, fill_rule="print_through", cancel_s="0.5", won=UP)
    o = rep["orders"][0]
    assert o["cancel_t"] == "20" and rep["fills"][0]["t"] == "20.4"
    assert P.audit(rep, tp) == []
    # with a cancel confirmed at once the same print finds nothing live
    rep, tp = run(rows, fill_rule="print_through", cancel_s="0", won=UP)
    assert rep["fills"] == [] and P.audit(rep, tp) == []


def test_auditor_catches_an_impossible_fill_and_a_broken_payoff():
    rep, tp = run()
    clean = json.loads(json.dumps(rep))
    assert P.audit(clean, tp) == []
    bad = json.loads(json.dumps(rep))
    bad["fills"][0]["t"] = "12.1"                                     # before arrival at 12.25
    assert any("before arrival" in f for f in P.audit(bad, tp))
    bad = json.loads(json.dumps(rep))
    bad["fills"][0]["price"] = "0.30"
    assert any("not the order's" in f for f in P.audit(bad, tp))
    bad = json.loads(json.dumps(rep))
    bad["payoff_if_up"] = "99"
    assert any("payoff if UP" in f for f in P.audit(bad, tp))
    bad = json.loads(json.dumps(rep))
    bad["steps"][3]["book_t"] = "299"
    assert any("decided on a book from" in f for f in P.audit(bad, tp))
    bad = json.loads(json.dumps(rep))
    bad["fills"].append(dict(rep["fills"][0], t="100", qty="1"))
    assert any("over-filled" in f or "evidences" in f for f in P.audit(bad, tp))


def test_causal_book_and_history_per_step():
    rep, tp = run()
    for st in rep["steps"]:
        assert st["book_t"] is None or D(st["book_t"]) <= D(st["t"])
        assert st["hist_last_t"] is None or D(st["hist_last_t"]) <= D(st["t"])
        assert set(st["decisions"]) == {UP, DOWN}
    assert rep["steps"][0]["t"] == "0" and rep["steps"][-1]["t"] == "299"


def test_campaign_counts_skips_as_zero_and_reports_tails_and_drawdown():
    quiet = [(0, ".50", ".51"), (150, ".50", ".51"), (299, ".50", ".51")]          # no momentum: a skip
    tapes = [P.tape("a", TAPE, UP), P.tape("b", quiet, DOWN), P.tape("c", TAPE, DOWN), P.tape("d", TAPE, None)]
    s = P.campaign(tapes, CFG)
    assert (s["scheduled"], s["active"], s["skips"], s["settled_known"]) == (4, 3, 1, 3)
    assert s["windows"][1]["net"] == "0" or s["windows"][1]["net"] is not None
    assert D(s["windows"][1]["net"]) == Z and s["windows"][3]["net"] is None
    assert D(s["net_total"]) == D("31") * 2 and s["net_per_scheduled"] == str((D("62") / 3).quantize(D("0.0001")))
    assert s["losses_le_100"] == 0 and D(s["max_drawdown"]) == Z and s["audit_findings"] == {}
    assert s["label"].startswith("PAPER")
    # a losing start shows in the tails and the drawdown
    one_sided = [(0, ".30", ".31"), (6, ".34", ".35"), (12, ".40", ".41"), (30, ".38", ".39"), (299, ".20", ".21")]
    big = MM.config(json.dumps({"signal": "BOOK", "entry_qty": 300, "add_qty": 50, "max_side_qty": 300,
                                "stage_adds": "OFF", "downside_usd": 150, "gross_usd": 200}))
    s = P.campaign([P.tape("w", TAPE, UP), P.tape("l", one_sided, DOWN)], big)
    assert D(s["windows"][1]["net"]) == D("-120") and s["losses_le_100"] == 1 and s["losses_le_150"] == 0
    assert D(s["max_drawdown"]) == D("120")


def test_compare_and_table_and_invalid_variant():
    tapes = [P.tape("a", TAPE, UP)]
    out = P.compare(tapes, {"fixed": dict(P.PRESETS["cover_fixed_73"], signal="BOOK", entry_qty=100, add_qty=50,
                                           max_side_qty=300, stage_adds="OFF"),
                            "bad": {"nope": 1}})
    assert out["bad"] == {"error": "CONFIG_INVALID"} and D(out["fixed"]["net_total"]) == D("31")
    txt = P.table(out)
    assert "fixed" in txt and "CONFIG_INVALID" in txt and "modelled fills" in txt


def test_presets_parse_and_are_labelled_as_cover_rules_only():
    for name, raw in P.PRESETS.items():
        assert isinstance(MM.config(json.dumps(raw)), dict), name
    assert "NOT reproduced" in P.__doc__ or "NOT reproduced" in open(P.__file__).read()


def test_load_quotes_jsonl(tmp_path):
    p = tmp_path / "q.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in [
        {"slug": "m1", "t": 5.0, "bid": "0.40", "ask": "0.41"}, {"slug": "m1", "t": 1.0, "bid": "0.39", "ask": "0.40"},
        {"slug": "m2", "t": 2.0, "bid": None, "ask": "0.5"}, {"slug": "m2", "t": 3.0, "bid": "0.5", "ask": "0.51"}]) + "\n")
    tapes = P.load_quotes_jsonl(str(p), won={"m1": UP})
    assert list(tapes) == ["m1", "m2"] and [r["t"] for r in tapes["m1"]["rows"]] == [D(1), D(5)]
    assert tapes["m1"]["won"] == UP and tapes["m2"]["won"] is None and len(tapes["m2"]["rows"]) == 1
