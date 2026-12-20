"""Campaign F benchmark windows (15:00 primary, 15:15/15:20 negative controls) replayed through the PRODUCTION
session path with the 15:00 strategy + wake switches. Book rows are the recorded UP bid/ask STEP observations
(anonymised, no ids). Fills are the simulated venue's `through` model: a resting maker bid fills only when the
recorded book trades through it -- queue position, depth and the live fill clock are NOT modelled, so this is a
divergence harness, not fill or profit evidence. Live columns come from venue-confirmed order/fill records.
"""
from __future__ import annotations
import json, os
from decimal import Decimal as D
import pytest
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_first_fill_trace import F_WAKE
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
SRC = os.environ.get("L5_BENCH_ROWS")
OUT = os.environ.get("L5_TRACE_OUT")


ARMS = {"off": {}, "worstcase": {"L5_BTC5M_WW_OPEN_WORSTCASE_USD": "0.20"},
        "interval": {"L5_BTC5M_WW_PROFIT_INTERVAL": "ON"},
        "extend": {"L5_BTC5M_WW_PROFIT_INTERVAL": "ON", "L5_BTC5M_WW_PROFIT_INTERVAL_EXTEND": "ON"},
        "wait0": {"L5_BTC5M_WW_OPEN_TAKER_WAIT_S": "0"},
        #: AT BID (owner 2026-12-20): the EXISTING competitive synchronized opening (WHOLEPOS_SURPLUS, already ON in
        #: 15:00) with its research-only param open_pair_ceiling at the lot-complement ceiling 0.98 (its bound):
        #: legs at bid+1 where inside, else at the bid, lowered toward bid-1 until the pair fits 0.98
        "atbid": {"L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS": json.dumps({"open_pair_ceiling": "0.98"})},
        "atbid_extend": {"L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS": json.dumps({"open_pair_ceiling": "0.98"}),
                         "L5_BTC5M_WW_PROFIT_INTERVAL": "ON", "L5_BTC5M_WW_PROFIT_INTERVAL_EXTEND": "ON"},
        #: MATCHED-EXPOSURE CONTROL: a plain fixed opening of the SAME size the 0.20 cap chose in that window
        "matched": {}}
MATCHED = {"1500": "0.37", "1505": "0.36", "1510": "0.40", "1515": "0.30", "1520": "0.42", "1525": "0.42"}


@pytest.mark.skipif(not SRC, reason="recorded rows are local evidence, not committed")
@pytest.mark.parametrize("arm", sorted(ARMS))
@pytest.mark.parametrize("w", sorted(json.load(open(SRC))) if SRC else ["1500", "1515", "1520"])
def test_benchmark_window(tmp_path, monkeypatch, w, arm):
    rows, live = json.load(open(SRC))[w]
    rows = [(0.0, rows[0][1], rows[0][2])] + [tuple(r) for r in rows if r[0] > 0]
    sim = IP.prod_run(tmp_path, monkeypatch, rows, dict(A.INTEGRATED, **F_WAKE, **ARMS[arm], **({"L5_BTC5M_OPEN_QTY": MATCHED[w]} if arm == "matched" else {})), setup=lambda s: A.recorder(s))
    for r in sim.trace:
        for s_ in (UP, DOWN):
            assert A._d(r["inv"][s_]["qty"]) <= r["vq"][s_]
    sent = [(r["t"], x["side"], str(x["price"]), str(x["qty"]), x["post_only"]) for r in sim.trace for x in r["sent"]]
    end = sim.trace[-1]
    if OUT:
        json.dump({"sent": sent, "events": A.fill_events(sim), "final_pay": [str(end["pay"][UP]), str(end["pay"][DOWN])],
                   "live": live, "last_book": rows[-1]}, open(os.path.join(OUT, "bench_%s_%s.json" % (w, arm)), "w"), indent=1)
