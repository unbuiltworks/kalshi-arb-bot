"""Run explicitly with pytest on the optional research environment."""
import pytest

from analysis.l5.btc5m.fill_evidence.frames import check_updates, public_row
from analysis.l5.btc5m.fill_evidence.replay import feed, replay

SLUG = "cpc-btc-updown-5m-2026-12-22-1455z"


def level(p, q):
    return {"px": {"value": p}, "qty": q}


def book(t):
    return public_row({"marketData": dict(marketSlug=SLUG,
        bids=[level(".45", ".40"), level(".44", "2")],
        offers=[level(".46", ".40"), level(".47", "2")])}, t)


def trade(t, side="SELL", q=".60", px=".45"):
    return public_row({"trade": dict(marketSlug=SLUG, price={"value": px},
        quantity={"value": q}, taker={"side": side},
        tradeTime="2020-01-01T00:00:00Z")}, t)


def run(*prints, side="UP", behind=0, delay=10, cancel=None, reply=5):
    return replay([book(1), *prints, book(2)], side, ".50", behind,
                  entry_ms=delay, response_ms=reply, cancel_ms=cancel)


def test_private_dual_decoder():
    def update(oid, slug=SLUG):
        return {"orderSubscriptionUpdate": {"execution": {"id": "exec",
                "order": dict(id=oid, marketSlug=slug, cumQuantity=".20")}}}
    frames = [update("mine"), update("mine"), update("foreign"), update("mine","wrong"),
              {"orderUpdate": {}}, {"ordersSnapshot": {"orders": [], "eof": True}}]
    assert check_updates(frames, {"mine": SLUG}) == dict(owned_hints=1, duplicate=1,
                                                        foreign=2, invalid=1, snapshots=1)


def test_private_reject_mixed_envelopes():
    assert check_updates([{"heartbeat": {}}, {"error": "redacted"},
                          {"orderUpdate": {}, "ordersSnapshot": {}}], {}) == {"invalid": 3}


@pytest.mark.parametrize("side,px,actor", [("UP",".45","SELL"), ("DOWN",".46","BUY")])
def test_queue_partial_and_full(side, px, actor):
    assert run(trade(1.2,actor,".39",px),side=side)["filled"] == 0
    p = run(trade(1.2,"ORDER_SIDE_"+actor,".60",px),side=side)
    assert p["filled"] == .20 and p["state"] == "partial"
    assert p["price"] == (.45 if side == "UP" else .54)
    assert run(trade(1.2,actor,"1",px),side=side)["filled"] == .50


def test_fill_after_cancel_sent():
    r = run(trade(1.20), delay=40, cancel=180)
    assert r["state"] == "cancelled" and not r["cancel_pending"]
    assert r["filled"] == r["observed_after_cancel_request"] == .20


def test_early_cancel():
    assert run(trade(1.2), delay=20, cancel=120)["filled"] == 0


def test_late_cancel():
    assert run(trade(1.2), delay=70, cancel=980)["cancel_pending"]


def test_trade_before_arrival():
    assert run(trade(1.2), delay=250)["filled"] == 0


def test_only_local_time():
    assert run(trade(1.2), delay=100)["filled"] == .20


def test_partial_then_more():
    r = run(trade(1.2), trade(1.3, q=".10"))
    assert r["filled"] == .30


def test_no_fake_print_on_size_drop():
    b = book(1.1)
    b["bids"][0][1] = ".01"
    assert run(b)["filled"] == 0


@pytest.mark.parametrize("actor", [None, "unknown", "BUY_LONG", "Y"])
def test_ignored_side(actor):
    r = run(trade(1.2,actor))
    assert r["filled"] == 0 and r["ignored_direction"] == 1


def test_passive_opposite_print():
    assert run(trade(1.2,side="BUY",px=".46"))["filled"] == 0


def test_behind():
    assert run(trade(1.2,q="1"),behind=1)["filled"] == 0
    assert run(trade(1.2,q="3",px=".44"),behind=1)["filled"] == .5


def test_taker_maker_conflict():
    msg = {"trade": {"marketSlug": SLUG, "price": ".45", "quantity": "1",
                     "maker": {"side": "SELL"}, "taker": {"side": "SELL"}}}
    assert public_row(msg, 1.2)["taker_side"] is None


@pytest.mark.parametrize("case", ["mixed","reversed","negative","offtick","cross",
                                  "not_public","duplicate_price","samedecision"])
def test_invalid(case):
    a, t, b = book(1), trade(1.2), book(2)
    if case == "mixed": t["slug"] = "different"
    if case == "reversed": t["recv_t"] = 3
    if case == "negative": t["qty"] = "-0.1"
    if case == "offtick": t["price"] = "0.423"
    if case == "cross": b["asks"][0][0] = ".45"
    if case == "not_public": t["public"] = False
    if case == "duplicate_price": b["bids"][1][0] = ".45"
    if case == "samedecision": t["recv_t"] = 1
    with pytest.raises(ValueError):
        feed([a,t,b])


def test_md_archive_and_gap(tmp_path):
    import gzip
    import json
    from analysis.l5.btc5m.fill_evidence.replay import read_rows
    path = tmp_path / "archive.jsonl.gz"
    b = dict(k="book", m=SLUG, v=1, rw=1000000000, b=[[".45",".40"]], a=[[".46","1"]])
    t = dict(k="trade", m=SLUG, v=1, rw=1200000000, id="1", side="SELL", px=".45", qty=".60")
    for middle in ([t], [t, t], [dict(m="*", v=1, k="gap"),t], [dict(t, ooo=True)]):
        with gzip.open(path,"wt") as f:
            for row in [b, *middle, dict(b,rw=2000000000)]:
                print(json.dumps(row),file=f)
        if middle == [t]:
            r = replay(list(read_rows(path,SLUG)),"UP",".50",0,entry_ms=20,response_ms=20)
            assert r["filled"] == .2
        else:
            with pytest.raises(ValueError):
                list(read_rows(path,SLUG))


def test_window_with_missing_book_is_not_bridged():
    from analysis.l5.btc5m.fill_evidence.touch import steps, diagnose
    s = dict(market=SLUG, t_in_window_s=0, placed=[["UP"],["DOWN"]],
             depth_at_decision=dict(bid=".45",ask=".46",bid_shares=2,ask_shares=2))
    groups = steps([s,dict(s,depth_at_decision=None),dict(s,t_in_window_s=120)])
    assert diagnose(groups,100,100) == {"unknown":1}


def test_price_outside_depth_is_unknown():
    with pytest.raises(ValueError,match="recorded depth"):
        run(behind=2)


def test_encoded_input_formats_are_equivalent(tmp_path):
    import json
    from analysis.l5.btc5m.fill_evidence.replay import read_rows
    raw = {"marketData": dict(marketSlug=SLUG, bids=[level(".45",".40")],
                               offers=[level(".46","2")])}
    print_frame = {"trade": dict(marketSlug=SLUG, price={"value":".45"},
                   quantity={"value":".60"}, taker={"side":"ORDER_SIDE_SELL"})}
    source = [dict(recv_t=t, frame=msg) for t,msg in [(1,raw),(1.2,print_frame),(2,raw)]]
    norm = [public_row(r["frame"],r["recv_t"]) for r in source]
    md = [dict(v=1,m=SLUG,k="book",rw=t,b=[[".45",".40"]],a=[[".46","2"]])
          for t in (1000000000,2000000000)]
    md.insert(1,dict(v=1,m=SLUG,k="trade",rw=1200000000,px=".45",qty=".60",side="SELL"))
    result = []
    for dataset in (source,norm,md):
        path = tmp_path / "market.jsonl"
        path.write_text("".join(json.dumps(r)+"\n" for r in dataset))
        result.append(replay(list(read_rows(path,SLUG)),"UP",".5",0,
                             entry_ms=20,response_ms=20))
    assert result[0] == result[1] == result[2]
    assert result[0]["filled"] == .20
