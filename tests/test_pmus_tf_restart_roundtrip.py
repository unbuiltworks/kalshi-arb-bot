"""Restart round-trip for the trading-first histories (_tf_fair, _tf_mid).

The book is saved as JSON with default=str, so after a restart both
histories hold strings. rn1_trading_first_why must still evaluate them
(5559d024d fix) instead of failing closed with tf_error, and every tf_error
refusal is counted for the heartbeat (tf_error_refusals)."""
import json
import time
from decimal import Decimal as D

from src import pmus_directional_alloc as DA
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import _engine, en  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG


def _prob(yes):
    return DA.probability(D(yes), D(yes), D(yes), source="intl")


def _reload(tmp_path, monkeypatch, e):
    e.b.save()
    e2, _v2 = _engine(tmp_path, monkeypatch)      # fresh Engine, same file
    assert e2 is not e and e2.b is not e.b
    return e2, e2.b.m(SLUG)


def test_tf_fair_roundtrip_weakening_still_detected(en, tmp_path,
                                                    monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_TF_WEAKEN_USD", D("0.02"))
    now = time.time()
    mk = e.b.m(SLUG)
    mk["_tf_fair"] = [(now - 60, D("0.66")), (now, D("0.60"))]
    e2, mk2 = _reload(tmp_path, monkeypatch, e)
    assert all(isinstance(p, str) for _t, p in mk2["_tf_fair"])
    why = e2.rn1_trading_first_why(SLUG, mk2, "YES", D("0.48"), D("0.01"),
                                   _prob("0.60"), 2)
    assert why == "tf_weakening"
    assert not getattr(e2, "_tf_error_n", 0)


def test_tf_mid_roundtrip_falling_still_detected(en, tmp_path, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_TF_WEAKEN_USD", D("0"))
    monkeypatch.setattr(M, "RN1_TF_FALLING_S", 120.0)
    monkeypatch.setattr(M, "RN1_TF_FALLING_TICKS", 2)
    now = time.time()
    mk = e.b.m(SLUG)
    mk["_tf_mid"] = [(now - 60, D("0.55")), (now, D("0.49"))]
    e2, mk2 = _reload(tmp_path, monkeypatch, e)
    assert all(isinstance(p, str) for _t, p in mk2["_tf_mid"])
    why = e2.rn1_trading_first_why(SLUG, mk2, "YES", D("0.48"), D("0.01"),
                                   _prob("0.60"), 2)
    assert why == "tf_falling"
    # a flat restored history passes (no tf_error)
    mk2["_tf_mid"] = [[now - 60, "0.49"], [now, "0.49"]]
    assert e2.rn1_trading_first_why(SLUG, mk2, "YES", D("0.48"), D("0.01"),
                                    _prob("0.60"), 2) is None
    assert not getattr(e2, "_tf_error_n", 0)


def test_tf_error_refusals_counted_and_in_heartbeat(en, monkeypatch,
                                                    capsys):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_TF_WEAKEN_USD", D("0.02"))
    mk = e.b.m(SLUG)
    mk["_tf_fair"] = [[1.0, "garbage"], [2.0, "0.6"]]
    why = e.rn1_trading_first_why(SLUG, mk, "YES", D("0.48"), D("0.01"),
                                  _prob("0.60"), 2)
    assert why.startswith("tf_error:")
    assert e._tf_error_n == 1
    capsys.readouterr()
    e.report()
    hb = [json.loads(l.split(" ", 1)[1]) for l in capsys.readouterr().out.splitlines()
          if '"heartbeat"' in l]
    assert hb and hb[-1]["tf_error_refusals"] == 1


def test_no_tf_error_key_in_heartbeat_when_zero(en, capsys):
    e, _v, _ = en
    capsys.readouterr()
    e.report()
    hb = [json.loads(l.split(" ", 1)[1]) for l in capsys.readouterr().out.splitlines()
          if '"heartbeat"' in l]
    assert hb and "tf_error_refusals" not in hb[-1]
