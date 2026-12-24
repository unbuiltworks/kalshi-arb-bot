"""Offline, simulated fills only."""
import pytest
from decimal import Decimal as D
from tests import test_l5_btc5m_0140_recovery_retry as T
from tests.test_l5_btc5m_retention_controls import settings, lane, maker
from tests.l5_btc5m_research_session import research_session

K = T.X.OPEN_QUEUE_ENV
@pytest.mark.parametrize("takes", [(), (None, ".50")])
def test_no_retreat(tmp_path, settings, takes):
    out=T.exercise(tmp_path, settings, extra={K:"ON", T.F:"ON", T.Z:"2"}, takes=takes)
    orders, payoff, fb=T.summary(out)
    assert orders==[(146.03,D(".39"),D(".50")),T.SECOND]
    assert payoff==((D("-.025"),)*2 if takes else T.ALONE)
    assert not [o for o in out["orders"] if 80 < o["t"] < 140]


@pytest.mark.parametrize("flag,case,quote", [
    ("off","live",None), ("on","live",None), ("ON","queue_bad_id",None),
    ("ON","live",(".47",".48")), ("ON","live",(".48",".49","30"))])
def test_no_keep_on_doubt(tmp_path, settings, flag, case, quote):
    out=T.exercise(tmp_path, settings, extra={K:flag}, case=case,
                   reread={77.69:quote} if quote else None)
    assert T.summary(out)[1] == T.ALONE
    assert any(o["t"] == 84.74 and D(o["price"]) == D(".31") for o in out["orders"])


def test_bounce_on_original_order(tmp_path, settings):
    out=T.exercise(tmp_path, settings, extra={K:"ON",T.F:"ON",T.Z:"2"},
                   case="queue_bounce", books={136.12:(".35",".36")})
    orders, payoff, fb=T.summary(out)
    assert not orders
    assert payoff == (D(".01"),)*2
    assert len(out["orders"]) == 2


@pytest.mark.parametrize("case", ["cancel_unconfirmed","cancel_race","lost_ack","conflict_id"])
def test_never_double_cover(tmp_path, settings, case):
    out = T.exercise(tmp_path, settings, extra={K:"ON",T.F:"ON",T.Z:"2"}, case=case)
    orders, payoff, _ = T.summary(out)
    assert orders == [(146.03, D(".39"), D(".50"))]
    assert payoff == ((D("-.015"),)*2 if case == "cancel_race" else T.ALONE)


def test_original_quote_reversal_without_forcing_an_execution(tmp_path, settings):
    out = T.exercise(tmp_path, settings, extra={K:"ON",T.F:"ON",T.Z:"2"}, takes=(".50",))
    orders, payoff, fb = T.summary(out)
    assert fb[142.74]["outcome"] == "CANCEL_PENDING"
    assert orders == [(146.03, D(".39"), D(".50"))]
    assert payoff == (D("-.015"),)*2
