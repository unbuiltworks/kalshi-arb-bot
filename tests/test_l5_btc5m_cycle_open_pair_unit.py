"""Position cycle: while FLAT with both opening legs resting, the pair is a unit. One leg is never
cancelled alone to be re-quoted a step later: that leaves the sibling resting at the bid with nothing on the
other side, and a fill in between strands the window by the bot's own cancel (admission `falling`, t=5).
Either both legs stay, or both are withdrawn together. No limit changes; stricter only."""
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_winwin_live_fix2 import M0, T0


def _flat_cancels(tmp_path, name):
    events = []

    def prepare(sim):
        venue = sim.venue
        real_cancel = venue.cancel

        def cancel(order_id, market_slug=None):
            inv = sim.ex.inventory(M0)
            resting = sorted(o for o, i in venue.by_oid.items()
                             if o not in venue.retired and o not in venue.full and i["post_only"])
            events.append({"t": round(sim.clock() - T0.timestamp(), 2), "oid": order_id,
                           "flat": D(str(inv["UP"]["qty"])) == 0 == D(str(inv["DOWN"]["qty"])),
                           "venue_filled": {o: venue.cum[o] for o in venue.by_oid},
                           "resting_before": resting})
            return real_cancel(order_id, market_slug)
        venue.cancel = cancel

    run = A.run_scenario(first_check_env(), name, A.SCENARIOS[name], workdir=str(tmp_path),
                         conservative=D(1), venue=D("20.7"), prepare=prepare)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    return run, events


@pytest.mark.parametrize("name", sorted(A.SCENARIOS))
def test_no_lone_opening_leg_is_cancelled_while_flat(tmp_path, name):
    run, events = _flat_cancels(tmp_path, name)
    by_t = {}
    for e in events:
        if e["flat"] and not any(D(v) > 0 for v in e["venue_filled"].values()):
            by_t.setdefault(e["t"], []).append(e)
    for t, group in by_t.items():
        resting = set(group[0]["resting_before"])
        gone = {e["oid"] for e in group}
        if len(resting) == 2:
            assert gone == resting, "t=%s: one opening leg cancelled alone, sibling left resting: %s" % (
                t, sorted(resting - gone))


def test_falling_keeps_both_legs_and_spends_no_send_on_a_requote(tmp_path):
    run, events = _flat_cancels(tmp_path, "falling")
    opening = [o for o in run["orders"] if D(o["inv_before"]["UP"]) == 0 == D(o["inv_before"]["DOWN"])]
    # the two opening legs, and no flat re-quote of either
    assert [o["side"] for o in sorted(opening, key=lambda o: o["side"])] == ["DOWN", "UP"]
    assert not [e for e in events if e["flat"] and e["t"] <= 5]
