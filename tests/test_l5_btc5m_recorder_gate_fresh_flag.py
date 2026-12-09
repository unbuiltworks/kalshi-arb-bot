from src import l5_btc5m_recorder_gate as g


def _doc(**pm):
    base = {"market": "m", "ladder_rows": 5, "last_ladder_age_s": 3.0}
    base.update(pm)
    return {"kind": "recorder_freshness", "now": 100.0, "connected": True,
            "markets": {"m": [{"t": 97.0}]}, "forced_window_subscribe": ["m"],
            "per_market": {"m": base}}


def _ev(doc):
    fn = getattr(g, "evaluate", None) or getattr(g, "evaluate_doc")
    return fn(doc, "m", now=100.0, horizon_s=120.0)


def test_fresh_true_passes():
    assert _ev(_doc(fresh=True))["ok"] is True


def test_server_not_fresh_refused_even_with_recent_rows():
    for why in ("WRITE_FAILED", "BOOK_STALE", "NO_BOOK", "NOT_SUBSCRIBED"):
        r = _ev(_doc(fresh=False, why=why))
        assert r["ok"] is False and r["why"] == "RECORDER_NOT_FRESH:" + why


def test_fresh_non_boolean_refused():
    assert _ev(_doc(fresh="yes"))["ok"] is False


def test_absent_fresh_keeps_prior_rule():
    assert _ev(_doc())["ok"] is True
