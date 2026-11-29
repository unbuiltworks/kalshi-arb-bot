from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from src.l5_campaign_continuity_audit import Window, handoff, opening_hours

T = datetime(2026,11,30,tzinfo=timezone.utc)
W = Window("C", T, T+timedelta(hours=4), T+timedelta(hours=6), T+timedelta(hours=2))
def check(**changes):
    args = dict(now=T, flat=True, reconciled=True, locked=True,
                lifetime_room=D("7.3943"), daily_room=D("10.31"),
                drawdown_room=D("12.96"), requested_stop=D("6.50"))
    args.update(changes)
    return handoff(W, **args)

def test_normal():
    assert check() == ("review_required", D("6.50"))

def test_unclosed():
    for key in ("flat","reconciled","locked"):
        assert check(**{key:False})[1] == 0

def test_late():
    assert check(now=T+timedelta(hours=3))[1] == 0

def test_minimum_room():
    assert check(daily_room=D("1.39")) == ("review_required", D("1.25"))

def test_no_room():
    for value in ("0.24","-1","NaN","Infinity"):
        assert check(lifetime_room=D(value))[1] == 0

def test_union():
    other=Window("D", T+timedelta(hours=3), T+timedelta(hours=5),
                 T+timedelta(hours=7), T+timedelta(hours=4))
    assert opening_hours([W,other]) == 5
