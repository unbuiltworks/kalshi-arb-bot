"""Synthetic-fixture tests for tools/btc5m_ab_campaign_report.py (offline)."""
import json
import os
import sys
from decimal import Decimal as D

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import btc5m_ab_campaign_report as R  # noqa: E402

FIRST = "cpc-btc-updown-5m-2031-01-01-1000z"
CAPS = {"window_loss_cap": D("0.20"), "campaign_loss_cap": D("0.60"),
        "side_cap": None, "unmatched_cap": None}


class Fx:
    """Builds lane log lines for a synthetic campaign."""

    def __init__(self, seq=True):
        self.lines, self.ledger = [], {}
        self.sseq = self.eseq = self.sid = 0
        self.seq = seq

    def _emit(self, tag, doc):
        self.lines.append("2031-01-01T00:00:00Z %s %s" % (tag, json.dumps(doc)))

    def step(self, mkt, t, arm=None, placed=(), fills=(), cancelled=(),
             refused=(), evidence=()):
        self.sid += 1
        hh, mm = mkt[-5:-3], mkt[-3:-1]
        sec = int(t)
        utc = "2031-01-01T%s:%02d:%02d.000+00:00" % (
            hh, int(mm) + sec // 60, sec % 60)
        doc = {"market": mkt, "utc": utc, "t_in_window_s": t,
               "placed": [list(p) for p in placed],
               "fills": [list(f) for f in fills],
               "cancelled": list(cancelled), "refused": list(refused),
               "action": "X", "why": "Y"}
        if arm:
            doc["accumulation_arm"] = {"arm": arm}
        if self.seq:
            self.sseq += 1
            doc.update(step_seq=self.sseq, step_id=self.sid, proc="p1")
        for ev in evidence:
            self.eseq += 1
            num = {"seq": self.eseq, "step_id": self.sid,
                   "proc": "p1"} if self.seq else {}
            self._emit("L5_BTC5M_SUBMIT_EVIDENCE", dict(
                ev, market=mkt, **num,
                **({"accumulation_arm": arm} if arm else {})))
        self._emit("L5_BTC5M_STEP", doc)

    def order(self, vid, strategy, reason, mode="MAKER", **kw):
        self.ledger[vid] = dict(venue_order_id=vid, strategy=strategy,
                                reason=reason, mode=mode,
                                post_only=mode == "MAKER", **kw)

    def report(self, mkt, ours, orders, by_strategy, fees="0"):
        self._emit("L5_BTC5M_SESSION_REPORT", {
            "market": mkt, "settlement": {"settled": False},
            "venue_fees": {"total_usd": fees, "complete": True},
            "reconcile": {"ours": ours}, "orders": orders,
            "by_strategy": by_strategy})
        self._emit("L5_BTC5M_CLOSE", {"market": mkt, "cancelled": [],
                                      "still_open": []})

    def settle(self, mkt, pnl, up_won=None):
        self._emit("L5_BTC5M_SETTLEMENT_RECOVERY", {"recovered": [
            {"market": mkt, "settlement_pnl": pnl, "up_won": up_won}]})


def acc(vid, side, px, qty):
    return {"client_order_id": "c" + vid, "venue_order_id": vid,
            "outcome": "ACCEPTED", "post_only": True, "side": side,
            "price": px, "qty": qty, "t_send_local": 1.0, "t_ack_local": 1.2}


def orow(vid, side, px, qty, filled, state="FILLED", post_only=True):
    return {"venue_order_id": vid, "side": side, "price": px, "qty": qty,
            "filled_qty": filled, "state": state, "sent_post_only": post_only}


def straddle_window(fx, mkt, arm, up_px, dn_px, pnl, tag):
    """A matched 0.10/0.10 straddle; maker; settled."""
    a, b = tag + "a", tag + "b"
    fx.order(a, "STRADDLE", "STRADDLE_OPEN")
    fx.order(b, "STRADDLE", "STRADDLE_COMPLETION")
    fx.step(mkt, 5.0, arm, placed=[("UP", up_px, "0.10", a)],
            evidence=[acc(a, "UP", up_px, "0.10")])
    fx.step(mkt, 10.0, arm, fills=[("UP", "0.10", up_px, a)],
            placed=[("DOWN", dn_px, "0.10", b)],
            evidence=[acc(b, "DOWN", dn_px, "0.10")])
    fx.step(mkt, 20.0, arm, fills=[("DOWN", "0.10", dn_px, b)])
    cu, cd = D(up_px) * D("0.10"), D(dn_px) * D("0.10")
    fx.report(mkt, {"UP": {"qty": "0.10", "cost": str(cu)},
                    "DOWN": {"qty": "0.10", "cost": str(cd)}},
              [orow(a, "UP", up_px, "0.10", "0.10"),
               orow(b, "DOWN", dn_px, "0.10", "0.10")],
              {"STRADDLE": {"up_qty": "0.10", "down_qty": "0.10",
                            "cost_total_usd": str(cu + cd),
                            "venue_fees_usd": "0", "fees_complete": True,
                            "filled_qty": "0.20"}})
    fx.settle(mkt, pnl, True)


def accum_window(fx, mkt, tag, add_fill=True, late=False, cancel_core=False):
    """Straddle opening UP 0.40 x0.10 plus one ACCUMULATE_EXTEND UP add."""
    arm = "ACCUMULATION"
    a, x, c = tag + "a", tag + "x", tag + "c"
    fx.order(a, "STRADDLE", "STRADDLE_OPEN")
    fx.order(x, "ACCUMULATE", "ACCUMULATE_EXTEND")
    fx.order(c, "STRADDLE", "STRADDLE_COMPLETION")
    fx.step(mkt, 5.0, arm, placed=[("UP", "0.40", "0.10", a),
                                   ("DOWN", "0.50", "0.10", c)],
            evidence=[acc(a, "UP", "0.40", "0.10"),
                      acc(c, "DOWN", "0.50", "0.10")])
    fx.step(mkt, 10.0, arm, fills=[("UP", "0.10", "0.40", a)],
            placed=[("UP", "0.38", "0.05", x)],
            cancelled=[c] if cancel_core else [],
            evidence=[acc(x, "UP", "0.38", "0.05")])
    if add_fill:
        fx.step(mkt, 25.0, arm, fills=[("UP", "0.05", "0.38", x)])
    elif not late:
        fx.step(mkt, 25.0, arm, cancelled=[x])
    fx.step(mkt, 260.0, arm)
    q = D("0.15") if add_fill else D("0.10")
    cost = D("0.040") + (D("0.019") if add_fill else 0)
    fx.report(mkt, {"UP": {"qty": str(q), "cost": str(cost)},
                    "DOWN": {"qty": "0", "cost": "0"}},
              [orow(a, "UP", "0.40", "0.10", "0.10"),
               orow(x, "UP", "0.38", "0.05", "0.05" if add_fill else "0",
                    "FILLED" if add_fill else "CANCELLED"),
               orow(c, "DOWN", "0.50", "0.10", "0", "CANCELLED")],
              {"STRADDLE": {"up_qty": "0.10", "down_qty": "0",
                            "cost_total_usd": "0.040", "venue_fees_usd": "0",
                            "fees_complete": True, "filled_qty": "0.10"},
               **({"ACCUMULATE": {"up_qty": "0.05", "down_qty": "0",
                                  "cost_total_usd": "0.019",
                                  "venue_fees_usd": "0",
                                  "fees_complete": True,
                                  "filled_qty": "0.05"}} if add_fill else {})})
    fx.settle(mkt, str(q - cost), True)          # UP won


def campaign(n=4, **kw):
    fx = Fx()
    slugs = R.schedule(FIRST, n)
    for i, s in enumerate(slugs):
        if i % 2 == 0:
            straddle_window(fx, s, "BASELINE", "0.45", "0.50", "0.0050",
                            "w%d" % i)
        else:
            accum_window(fx, s, "w%d" % i, **kw)
    return fx, slugs


def run(fx, slugs, baseline_only=False, settlement=None, caps=CAPS):
    return R.build(fx.lines, slugs, baseline_only, fx.ledger,
                   settlement or {}, caps)


def status(r, name):
    return r["safety"]["assertions"][name]["status"]


def test_schedule_spelling():
    s = R.schedule(FIRST, 3)
    assert s[1] == "cpc-btc-updown-5m-2031-01-01-1005z"
    assert len(R.schedule("cpc-btc-updown-5m-2031-01-01-2355z", 2)) == 2


def test_clean_campaign_passes_and_splits_pnl():
    fx, slugs = campaign()
    r = run(fx, slugs)
    assert r["safety"]["verdict"] == "PASS", r["safety"]
    b, a = r["windows"][0], r["windows"][1]
    assert b["arm"] == "BASELINE" and a["arm"] == "ACCUMULATION"
    assert b["pnl"]["matched_pnl_usd"] == "0.005000"
    assert b["pnl"]["residual_pnl_usd"] == "0.000000"
    # 0.15 UP at 0.059 cost, UP won: residual 0.15 - 0.059
    assert a["pnl"]["residual_pnl_usd"] == "0.091000"
    assert a["pnl"]["settled_net_usd"] == "0.091000"
    assert a["by_strategy"]["ACCUMULATE"]["settled_net_usd"] == "0.031000"
    assert a["by_strategy"]["STRADDLE"]["settled_net_usd"] == "0.060000"
    ad = a["accumulation_adds"]
    assert (ad["placed"], ad["filled"], ad["cancelled"]) == (1, 1, 0)
    assert ad["decision_to_fill_detection_s"] == [15.0]
    assert ad["submit_ack_s"] == [0.2]
    assert a["maker_taker"] == {"MAKER": 3}
    assert a["floor"]["lowest_reached_usd"] == "-0.059000"
    assert b["floor"]["win_win_held"] is True


def test_lifecycle_settled_is_not_realized_without_export():
    fx, slugs = campaign(2)
    r = run(fx, slugs)
    w = r["windows"][0]
    assert w["lifecycle"]["settled"] and not w["lifecycle"]["realized"]
    assert w["pnl"]["label"] == "settled"
    assert w["pnl"]["realized_net_usd"] is None
    assert w["pnl"]["rewards_rebates_usd"] is None
    r = run(fx, slugs, settlement={slugs[0]: {"up_won": True,
                                              "credited": True}})
    assert r["windows"][0]["pnl"]["label"] == "realized"
    assert r["windows"][0]["pnl"]["realized_net_usd"] == "0.005000"


def test_unsettled_window_has_no_pnl():
    fx = Fx()
    s = R.schedule(FIRST, 1)
    straddle_window(fx, s[0], "BASELINE", "0.45", "0.50", "0.005", "u")
    fx.lines = [ln for ln in fx.lines if "SETTLEMENT_RECOVERY" not in ln]
    w = run(fx, s, baseline_only=True)["windows"][0]
    assert w["pnl"]["label"] == "unsettled"
    assert w["pnl"]["settled_net_usd"] is None


def test_taker_order_fails():
    fx, slugs = campaign(2)
    fx.ledger["w0a"]["mode"] = "TAKER"
    r = run(fx, slugs)
    assert status(r, "no_taker_order") == "FAIL"
    assert r["safety"]["verdict"] == "FAIL"


def test_accumulate_in_baseline_fails():
    fx, slugs = campaign(2)
    fx.ledger["w0a"]["strategy"] = "ACCUMULATE"
    assert status(run(fx, slugs), "no_accumulate_in_baseline") == "FAIL"


def test_resting_accumulation_in_final_45s_fails():
    fx, slugs = campaign(2, add_fill=False, late=True)
    r = run(fx, slugs)
    assert status(r, "no_accumulation_resting_final_45s") == "FAIL"


def test_withdrawn_accumulation_passes_and_counts_cancel():
    fx, slugs = campaign(2, add_fill=False)
    r = run(fx, slugs)
    assert status(r, "no_accumulation_resting_final_45s") == "PASS"
    assert r["windows"][1]["accumulation_adds"]["cancelled"] == 1


def test_core_cancel_alongside_accumulation_place_fails():
    fx, slugs = campaign(2, cancel_core=True)
    r = run(fx, slugs)
    assert status(r, "no_non_accumulate_cancel_by_accumulation") == "FAIL"


def test_cap_breach_fails():
    fx, slugs = campaign(2)
    caps = dict(CAPS, window_loss_cap=D("0.01"))
    assert status(run(fx, slugs, caps=caps), "no_cap_breach") == "FAIL"
    caps = dict(CAPS, side_cap=D("0.05"))
    assert status(run(fx, slugs, caps=caps), "no_cap_breach") == "FAIL"


def test_unattributed_orders_are_unverified_not_pass():
    fx, slugs = campaign(2)
    fx.ledger = {}
    r = run(fx, slugs)
    assert r["safety"]["verdict"] in ("UNVERIFIED", "FAIL")
    assert status(r, "no_accumulation_resting_final_45s") in (
        "UNVERIFIED", "PASS")


def test_baseline_only_mode_flags_accumulation_evidence():
    fx, slugs = campaign(2)
    r = run(fx, slugs, baseline_only=True)
    assert r["comparison"] is None and r["noise_reference"] is not None
    assert status(r, "no_accumulate_in_baseline") == "FAIL"
    assert status(r, "arm_matches_schedule") == "FAIL"


def test_continuity_gap_fails_and_missing_seq_unverified():
    fx, slugs = campaign(2)
    fx.lines = [ln for ln in fx.lines if '"step_seq": 2,' not in ln]
    assert status(run(fx, slugs), "log_continuity") == "FAIL"
    fx2 = Fx(seq=False)
    s = R.schedule(FIRST, 1)
    straddle_window(fx2, s[0], None, "0.45", "0.50", "0.005", "q")
    r = run(fx2, s, baseline_only=True)
    assert r["continuity"]["status"] == "UNAVAILABLE"
    assert status(r, "log_continuity") == "UNVERIFIED"


def test_comparison_pairs_bootstrap_sign_mde():
    fx, slugs = campaign(8)
    c = run(fx, slugs)["comparison"]
    assert c["n_pairs_used"] == 4
    assert c["mean_diff_usd"] == pytest.approx(0.086)
    assert c["sign_test"] == {"n": 4, "positive": 4, "negative": 0,
                              "p_two_sided": 0.125}
    lo, hi = c["bootstrap_95ci_usd"]
    assert lo == pytest.approx(0.086) and hi == pytest.approx(0.086)
    assert "low power" in c["caveat"]


def test_stats_helpers():
    st = R.sign_test([D(1)] * 10 + [D(-1)] * 2 + [D(0)])
    assert st["n"] == 12 and st["p_two_sided"] == pytest.approx(0.0386, 1e-3)
    ci = R.bootstrap_ci([1.0, 2.0, 3.0, 4.0])
    assert 1.0 <= ci[0] < 2.5 < ci[1] <= 4.0
    assert R.bootstrap_ci([1.0]) is None


def test_cli_markdown_and_exit_code(tmp_path, capsys):
    fx, slugs = campaign(2)
    log = tmp_path / "lane.log"
    log.write_text("\n".join(fx.lines) + "\n")
    led = tmp_path / "ledger.json"
    led.write_text(json.dumps({"orders": fx.ledger}))
    rc = R.main([str(log), "--first", slugs[0], "--count", "2",
                 "--ledger", str(led), "--format", "md"])
    out = capsys.readouterr().out
    assert rc == 0 and "Safety (fail closed): PASS" in out
    fx.ledger["w0a"]["mode"] = "TAKER"
    led.write_text(json.dumps({"orders": fx.ledger}))
    assert R.main([str(log), "--first", slugs[0], "--count", "2",
                   "--ledger", str(led)]) == 1
