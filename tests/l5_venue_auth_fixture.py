"""Shared Dec 7 venue-authoritative block for lane tests (same on both lanes)."""
import datetime as dt
import json
import os

from src import l5_venue_authoritative as VA

P = os.path.join(os.path.dirname(__file__), "fixtures",
                 "l5_venue_authoritative_dec7.json")


#: the two lanes' disjoint shares (L5_ACCOUNT_LANE_SHARES on the publisher)
SHARES = "pmus-sports-two-sided=0.5,BTC5M=0.5"
ALONE = {"sports": "pmus-sports-two-sided=1", "btc5m": "BTC5M=1"}


def block(now=None, ceiling="85", **over):
    """The Dec 7 figures, re-stamped at `now` (cash and pass shifted by the
    same amount, so freshness holds and the arithmetic is the Dec 7 one)."""
    f = json.load(open(P))
    now = now or dt.datetime.now(dt.timezone.utc)
    cash_t = now - dt.timedelta(seconds=60)
    pass_t = now - dt.timedelta(seconds=30)
    rows = [{"key": "cash:" + i, "category": c, "usd": a, "time": t,
             "sign_verified": c != "TRANSFER"} for c, i, t, a in f["rows"]]
    kw = dict(now=now, sequence=1, ceiling=ceiling, cash_usd=f["cash_usd"],
              cash_read_utc=VA.iso(cash_t), flows=rows, unreadable_keys=[],
              paid_earnings_usd=f["paid_earnings_usd"],
              journal={"corrupt": None, "full_pass_utc": VA.iso(pass_t),
                       "last_pass_utc": VA.iso(pass_t)},
              register=[{"id": "fixture", "status": VA.SUBSUMED,
                         "effect_usd": "0"}],
              lane_shares=SHARES)
    kw.update(over)
    return VA.compute(**kw)
