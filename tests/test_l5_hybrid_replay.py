"""analysis/l5/hybrid/replay_sports_tape.py on a synthetic tape: causal,
ACTUAL vs HYPOTHETICAL_EXECUTABLE kept apart, rare events covered."""
import importlib.util
import json
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "replay_sports_tape", ROOT / "analysis/l5/hybrid/replay_sports_tape.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


def bk(t, slug, bids, asks, **kw):
    return dict(k="book", t=t, slug=slug,
                bids=[{"px": p, "qty": q} for p, q in bids],
                asks=[{"px": p, "qty": q} for p, q in asks], **kw)


def fill(t, slug, side, px, qty, action=None):
    r = dict(k="ev", t=t, kind="FILL", slug=slug, side=side, px=px, qty=qty)
    if action:
        r["action"] = action
    return r


TAPE = [
    bk(0, "a", [("0.64", 10)], [("0.66", 10)]),
    fill(1, "a", "YES", "0.60", "10"),            # lone leg
    bk(10, "a", [("0.80", 10)], [("0.82", 10)]),  # NO ask 0.20: cheap
    bk(20, "a", [], []),                          # halt / empty book
    bk(30, "a", [("0.79", 10)], []),              # one-sided after reconnect
    dict(k="ev", t=40, kind="game_state", slug="a", value="break"),
    fill(50, "a", "NO", "0.30", "4"),             # partial fill (then cancel)
    dict(k="ev", t=60, kind="reward", slug="a", value="ended"),
    bk(70, "a", [("0.99", 5)], [("1.00", 5)]),    # pre-settlement
    bk(0, "b", [("0.50", 10)], [("0.52", 10)]),
    fill(2, "b", "YES", "0.50", "10"),
    fill(3, "b", "NO", "0.45", "10"),             # paired by the engine
]


def test_replay_causal_labels_and_coverage(tmp_path):
    p = tmp_path / "tape.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in TAPE))
    recs = R.read_records([str(p)])
    assert [r["t"] for r in recs] == sorted(r["t"] for r in recs)
    out = R.replay(recs, {"a": "NO", "b": "YES"})
    for c in ("initial", "fill", "price", "game_state", "reward"):
        assert out["causes"].get(c), (c, out["causes"])
    assert out["actual_fills"] == 4
    a = out["markets"]["a"]
    # ACTUAL: YES 10 @.60 + NO 4 @.30 = 7.20; NO settles -> 4 - 7.20
    assert a["actual"]["label"] == "ACTUAL"
    assert D(a["actual"]["settled_pnl"]) == D("-3.20")
    # HYPOTHETICAL: the taker chosen right after the t=1 fill, from the
    # t=0 book only (NO ask 0.36 x10): 10 - 6 - 3.60 - 0.16 = 0.24
    h = a["hypothetical"]
    assert h["label"] == "HYPOTHETICAL_EXECUTABLE"
    assert h["fills"] == [["0.36", "10.00"]] and h["fee"] == "0.16"
    assert D(h["settled_pnl_if_executed"]) == D("0.24")
    # never realised: ACTUAL total is only recorded fills (-3.20 + 0.50)
    assert D(out["ACTUAL"]["settled_pnl_total"]) == D("-2.70")
    assert D(out["markets"]["b"]["actual"]["settled_pnl"]) == D("0.50")
    lat = out["latency_ms"]
    assert lat["p50"] is not None and lat["max"] < 200
    assert out["suppressed_by_debounce"] >= 0


def test_replay_no_lookahead():
    # a decision at t=1 must not see the cheap book that arrives at t=10
    out = R.replay(TAPE[:2])
    d = [x for x in out["decisions"] if x["slug"] == "a"][-1]
    t = [x for x in d["alternatives"] if x["alternative"] ==
         "TAKER_COMPLETE"]
    assert not t or D(t[0]["fills_full"][0][0]) == D("0.36")
    out2 = R.replay(TAPE[:3])
    d2 = out2["decisions"][-1]
    assert d2["cause"] == ["price"] and d2["t"] == 10
    t2 = next(x for x in d2["alternatives"]
              if x["alternative"] == "TAKER_COMPLETE")
    assert D(t2["fills_full"][0][0]) == D("0.20")
