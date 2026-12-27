"""Position cycle: a maker order whose PREVIEW is refused, on the sending thread and before the order POST
is attempted, never reached the venue. It must not spend one of the four chronological sends and must not
halt the lane with the heavy leg uncovered. Anything at or after the order POST, and every timeout, stays
UNCERTAIN and counted (fail closed).

Offline: simulated venue; the REAL PmusTransport.submit / _request run for the selected order with an
in-memory HTTP stub, so the proof is produced by production code, not by the test double."""
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import l5_btc5m_execution as X
from src import l5_pmus_transport as T
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_winwin_live_fix2 import M0


def _run(tmp_path, case, which):
    seen = {"n": 0, "paths": [], "posted": 0}

    def prepare(sim):
        venue = sim.venue
        fake_submit = venue.submit

        def submit(intent):
            seen["n"] += 1
            if seen["n"] != which:
                return fake_submit(intent)
            assert intent["post_only"] is True
            seen["intent"] = dict(intent)

            def send(method, path, body, base):
                seen["paths"].append(path)
                if path == "/v1/order/preview":
                    if case == "preview_timeout":
                        raise TimeoutError("synthetic preview timeout")
                    if case == "preview_refused":
                        return {}                      # no order echoed: PG.require_echo refuses
                    return {"order": dict(body["request"])}
                assert path == "/v1/orders"
                seen["posted"] += 1
                if case == "post_timeout":
                    raise TimeoutError("synthetic acknowledgment timeout")
                return fake_submit(intent)
            venue.series = "BTC5M"
            venue.market_slug = intent["market"]
            venue._require_armed = lambda: None
            venue.limiter = SimpleNamespace(before=lambda **kw: None, on_success=lambda: None,
                                            on_429=lambda: None)
            venue.http = SimpleNamespace(request=send)
            venue._request = lambda *a, **k: T.PmusTransport._request(venue, *a, **k)
            return T.PmusTransport.submit(venue, intent)
        venue.submit = submit

    def inspect(sim, out):
        out["counts"] = X.cycle_window_counts(sim.ex._ledger["orders"], M0)
        out["rows"] = [dict(r) for r in sim.ex._ledger["orders"].values()]
        out["venue_saw"] = len(sim.venue.sent)
        out["halted"] = getattr(sim.ex, "halted_reason", None)

    run = A.run_scenario(first_check_env(), "reversals", A.SCENARIOS["reversals"], workdir=str(tmp_path),
                         conservative=D(1), venue=D("20.7"), prepare=prepare, inspect=inspect)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    return run, seen


#: order 4 in `reversals` is the maker cover of the uncovered UP leg (after the opening pair and the IOC)
@pytest.mark.parametrize("which", [1, 4])
def test_maker_preview_refusal_is_not_a_send(tmp_path, which):
    run, seen = _run(tmp_path, "preview_refused", which)
    assert seen["paths"] == ["/v1/order/preview"] and seen["posted"] == 0
    rows = run["rows"]
    aborted = [r for r in rows if X._confirmed_abort(r)]
    assert len(aborted) == 1, [(r["side"], r["state"], r.get("uncertain_reason")) for r in rows]
    assert aborted[0]["presend_abort"]["why"] == "CYCLE_MAKER_PREVIEW_REFUSED"
    assert aborted[0]["venue_order_id"] is None and aborted[0]["post_only"] is True
    assert not [r for r in rows if r.get("uncertain_reason")]
    # the chronological count equals what the venue actually received
    assert run["counts"]["sent"] == run["venue_saw"]
    assert not run["halted"]
    assert run["counts"]["aborted"] + run["counts"]["aborted_reducing"] == 1
    assert run["venue_saw"] <= 4 + X.CYCLE_REDUCING_SEND_BUDGET


@pytest.mark.parametrize("case", ["post_timeout", "preview_timeout"])
def test_everything_else_stays_uncertain_and_counted(tmp_path, case):
    run, seen = _run(tmp_path, case, 4)
    rows = run["rows"]
    bad = [r for r in rows if r.get("uncertain_reason")]
    assert len(bad) == 1 and not [r for r in rows if X._confirmed_abort(r)]
    # fail closed: counted as a send although the venue may never have had it
    assert run["counts"]["sent"] == run["venue_saw"] + 1
    assert run["halted"]
