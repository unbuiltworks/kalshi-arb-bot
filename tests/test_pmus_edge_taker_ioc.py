"""PMUS_EDGE_TAKER's two legs are immediate-or-cancel; every other order
keeps the proven good-till-cancel body. No network, no orders."""
from decimal import Decimal as D

import pytest

from src import l5_order_body as OB
from src import pmus_micro_executor as MX


def test_default_body_is_unchanged_gtc():
    b = OB.build(slug="m", side="YES", price="0.5", qty="1", post_only=True)
    assert b["tif"] == "TIME_IN_FORCE_GOOD_TILL_CANCEL"
    assert "ioc" not in b


def test_ioc_body_for_taker_buy_and_sell():
    for act in ("BUY", "SELL"):
        b = OB.build(slug="m", side="YES", price="0.5", qty="1",
                     post_only=False, action=act, ioc=True)
        assert b["tif"] == "TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"
        assert b["participateDontInitiate"] is False
        assert b["action"] == "ORDER_ACTION_" + act


def test_ioc_refused_for_post_only_or_good_till():
    with pytest.raises(ValueError):
        OB.build(slug="m", side="YES", price="0.5", qty="1", post_only=True,
                 ioc=True)
    with pytest.raises(ValueError):
        OB.build(slug="m", side="YES", price="0.5", qty="1", post_only=False,
                 good_till="2026-12-03T00:00:00Z", ioc=True)


class _T:
    def __init__(self, tif_echo=None):
        self.sent = []
        self.tif_echo = tif_echo

    def request(self, method, path, body=None):
        if path == "/v1/order/preview":
            req = body["request"]
            return {"order": {"marketSlug": req["marketSlug"],
                              "tif": self.tif_echo or req["tif"]}}
        self.sent.append(body)
        return {"id": "o%d" % len(self.sent)}


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(MX.q1, "outcome_bbo",
                        lambda t, s, side: {"bid": D("0.55"),
                                            "ask": D("0.56")})
    monkeypatch.setattr(MX.q1, "persist_intent", lambda *a, **k: None)
    monkeypatch.setattr(MX.q1, "ledger_append", lambda *a, **k: None)


@pytest.mark.parametrize("stage,act,px", [("edge_taker_open", "BUY", "0.56"),
                                          ("edge_taker_exit", "SELL", "0.55")])
def test_edge_taker_legs_send_ioc(quiet, stage, act, px):
    t = _T()
    MX.place_limit_buy(t, "m", "YES", D(px), D("1"), stage,
                       post_only=False, action=act)
    assert t.sent and t.sent[0]["tif"] == "TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"


def test_other_stages_keep_gtc(quiet):
    t = _T()
    MX.place_limit_buy(t, "m", "YES", D("0.50"), D("1"), "rn1_open",
                       post_only=True)
    assert t.sent[0]["tif"] == "TIME_IN_FORCE_GOOD_TILL_CANCEL"


def test_preview_contradicting_ioc_sends_nothing(quiet):
    t = _T(tif_echo="TIME_IN_FORCE_GOOD_TILL_CANCEL")
    with pytest.raises(MX.Halt):
        MX.place_limit_buy(t, "m", "YES", D("0.56"), D("1"),
                           "edge_taker_open", post_only=False)
    assert t.sent == []


def test_ioc_stage_never_post_only_or_unpreviewed(quiet):
    t = _T()
    with pytest.raises(MX.Halt):
        MX.place_limit_buy(t, "m", "YES", D("0.50"), D("1"),
                           "edge_taker_open", post_only=True)
    with pytest.raises(MX.Halt):
        MX.place_limit_buy(t, "m", "YES", D("0.56"), D("1"),
                           "edge_taker_open", post_only=False, preview=False)
    assert t.sent == []
