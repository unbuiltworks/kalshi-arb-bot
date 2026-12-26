"""THE ADMINISTRATIVE CLOSE MUST NOT DEPEND ON A LIVE OPERATOR SESSION.

R1 (2026-12-05) ended at 04:30Z; the operator's variable close was applied
at 12:35Z after the session's worker restarted. Nothing could trade in the
gap because every authorizing document had expired by itself and the lane
returned to MONITOR at NOT_AFTER. These tests make that property a checked
precondition of the campaign set instead of a habit: a set in which any
authorizing document outlives NOT_AFTER + 15 min is BLOCKED."""
from __future__ import annotations

import json

from src import l5_btc5m_campaign_preflight as P


def r1_like(**over):
    v = {
        "L5_BTC5M_NOT_AFTER": "2026-12-05T04:30:00Z",
        "L5_PERSISTENT_ENVELOPE": json.dumps(
            {"approved": True, "expires_utc": "2026-12-05T04:31:00Z"}),
        "L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps(
            {"approved": True, "expires_utc": "2026-12-05T04:35:00Z",
             "window_starts": ["2026-12-05T02:30:00Z",
                               "2026-12-05T04:25:00Z"]}),
        "L5_BTC5M_CEILING_ALLOWANCE": json.dumps(
            {"expires_utc": "2026-12-05T04:31:00Z"}),
        #: a limit, not an authorization: its expiry is not constrained
        "L5_BTC5M_CAMPAIGN_LOSS_HALT": json.dumps(
            {"expires_utc": "2026-12-05T09:00:00Z"}),
        "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": "",
    }
    v.update(over)
    return v


def test_the_r1_set_was_self_closing():
    assert P.self_closing(r1_like())["verdict"] == "SELF_CLOSING"


def test_an_envelope_outliving_the_campaign_is_blocked():
    v = r1_like(L5_PERSISTENT_ENVELOPE=json.dumps(
        {"approved": True, "expires_utc": "2026-12-05T12:00:00Z"}))
    out = P.self_closing(v)
    assert out["verdict"] == "BLOCKED"
    assert out["blocking"][0]["why"] == "OUTLIVES_CAMPAIGN"


def test_missing_expiry_or_not_after_is_blocked():
    assert P.self_closing(r1_like(L5_BTC5M_CEILING_ALLOWANCE=json.dumps(
        {"allowance_usd": "0.60"})))["verdict"] == "BLOCKED"
    assert P.self_closing(r1_like(L5_BTC5M_NOT_AFTER=""))["verdict"] \
        == "BLOCKED"
    assert P.self_closing(r1_like(L5_PERSISTENT_ENVELOPE="{not json"))[
        "verdict"] == "BLOCKED"
    assert P.self_closing(None)["verdict"] == "BLOCKED"


def test_a_window_after_not_after_is_blocked():
    v = r1_like(L5_CAMPAIGN_APPROVAL_BTC5M=json.dumps(
        {"approved": True, "expires_utc": "2026-12-05T04:35:00Z",
         "window_starts": ["2026-12-05T04:30:00Z"]}))
    out = P.self_closing(v)
    assert out["verdict"] == "BLOCKED"
    assert any(r["why"] == "WINDOW_AFTER_NOT_AFTER" for r in out["blocking"])


def test_the_loss_halt_expiry_is_not_an_authorization():
    assert P.self_closing(r1_like())["ok"] is True
