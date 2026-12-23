"""Transport admission and simulated fills are separate results."""
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_r10_admission import LANE


@pytest.mark.parametrize("injected", [False, True])
def test_stranded_submit_is_not_a_fill(tmp_path, injected):
    def inject(sim, oid, intent):
        if intent["post_only"] is False:
            sim.venue.fill(oid)

    r = A.run_scenario(A.proposed(LANE, "0.5", scaled=True), "stranded_mild",
                       A.SCENARIOS["stranded_mild"], conservative=D("0.7604"),
                       venue=D("20.7"), workdir=str(tmp_path),
                       post_submit=inject if injected else None)
    assert not r.get("error")
    assert r["capabilities"]["b_stranded_recovery"] == 1
    assert r["recovery_check"]["ok"] is injected


@pytest.mark.parametrize("bad", [None, "wrong_id", "partial", "missing", "maker",
                                  "other_market", "unbalanced", "mismatch"])
def test_exact_match(bad):
    s = dict(cid="ours", side="DOWN", price=D(".57"), qty=D(".50"),
             reason="TAKER_OPEN_COMPLETE", post_only=False,
             inv_before={"UP": {"qty": D(".50")}, "DOWN": {"qty": D("0")}})
    row = dict(client_order_id="ours", venue_order_id="v3", market="m",
               side="DOWN", price=".57", qty=".50", filled_qty=".50",
               mode="TAKER", reason=s["reason"])
    rec = {"ledger_qty": {"UP": ".50", "DOWN": ".50"}, "qty_match": True}
    if bad == "wrong_id":
        row["client_order_id"] = "other"
    if bad == "partial":
        row["filled_qty"] = ".25"
    if bad == "missing":
        del row["venue_order_id"]
    if bad == "maker":
        row["mode"] = "MAKER"
    if bad == "other_market":
        row["market"] = "another"
    if bad == "unbalanced":
        rec["ledger_qty"]["UP"] = "1"
    if bad == "mismatch":
        rec["qty_match"] = False
    out = A.recovery_check({"b_stranded_recovery": [s]}, {"ours": row}, "m", rec)
    assert out["ok"] == (bad is None)
