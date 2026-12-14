import json

import pytest

from src import l5_btc5m_account_history as AH

ACT = "/v1/portfolio/activities"
S2335 = "cpc-btc-updown-5m-2026-12-13-2335z"
S2340 = "cpc-btc-updown-5m-2026-12-13-2340z"
S0015 = "cpc-btc-updown-5m-2026-12-14-0015z"


def trade(tid, slug, side, qty, px_yes, fee, t, maker=True):
    """A production-shaped trade row; px_yes is the YES quote."""
    ex = {"orderId": "ord-" + tid, "lastShares": qty,
          "lastPx": {"value": px_yes, "currency": "USD"},
          "commissionNotionalCollected": {"value": fee, "currency": "USD"},
          "order": {"side": "ORDER_SIDE_BUY",
                    "outcomeSide": "OUTCOME_SIDE_" + ("YES" if side == "UP"
                                                      else "NO")}}
    body = {"id": tid, "marketSlug": slug, "isAggressor": not maker,
            "createTime": t, "passiveExecution": {"orderId": "x"},
            "aggressorExecution": {"orderId": "y"}}
    body["passiveExecution" if maker else "aggressorExecution"] = ex
    return {"type": "ACTIVITY_TYPE_TRADE", "time": t, "trade": body}


def resolution(slug, side, qty, px, t, realized=None):
    p = {"marketSlug": slug, "side": "POSITION_RESOLUTION_SIDE_"
         + ("YES" if side == "UP" else "NO"), "quantity": qty, "price": px}
    if realized is not None:
        p["afterPosition"] = {"realized": realized}
    return {"type": "ACTIVITY_TYPE_POSITION_RESOLUTION", "time": t,
            "positionResolution": p}


def money(typ, key, amt, t, desc=None):
    b = {"amount": {"value": amt, "currency": "USD"}, "createTime": t}
    if desc:
        b["description"] = desc
    return {"type": typ, "time": t, key: b}


# 2335: UP 2 @ .40 + DOWN 2 @ (1-.45)=.55 -> cost 1.90 + fees .02; UP wins
#       -> settle 2.00. window net +0.08; DOWN leg loses -1.11.
ROWS_NEWEST_FIRST = [
    money("ACTIVITY_TYPE_REFERRAL_BONUS", "referralBonus", "1.00",
          "2026-12-14T00:50:00Z"),
    resolution(S0015, "UP", "1", "0", "2026-12-14T00:21:00Z"),
    trade("t5", S0015, "UP", "1", "0.25", "0.00", "2026-12-14T00:16:00Z"),
    trade("t9", "aec-nba-x-2026-12-13", "UP", "1", "0.50", "0.00",
          "2026-12-13T23:50:00Z"),
    money("ACTIVITY_TYPE_TRANSFER", "accountBalanceChange", "10",
          "2026-12-13T23:45:00Z"),
    resolution(S2335, "UP", "2", "1", "2026-12-13T23:41:00Z", realized="0.08"),
    resolution(S2335, "DOWN", "2", "0", "2026-12-13T23:41:00Z"),
    trade("t2", S2335, "DOWN", "2", "0.45", "0.01", "2026-12-13T23:37:00Z"),
    trade("t1", S2335, "UP", "2", "0.40", "0.01", "2026-12-13T23:36:00Z",
          maker=False),
    # older than since (23:25) -> the walk may stop here
    trade("t0", "cpc-btc-updown-5m-2026-12-13-2200z", "UP", "1", "0.5", "0",
          "2026-12-13T22:00:00Z"),
]


def routes(rows, page=3, last_eof=True, balance="60.08"):
    r = {"/v1/account/balances": {"balances": [{"buyingPower":
                                                {"value": balance}}]},
         "/v1/portfolio/positions": {"positions": []}}
    pages = [rows[i:i + page] for i in range(0, len(rows), page)]
    for i, pg in enumerate(pages):
        path = ACT if i == 0 else "%s?cursor=c%d" % (ACT, i)
        body = {"activities": pg}
        if i + 1 < len(pages):
            body["nextCursor"] = "c%d" % (i + 1)
        elif last_eof:
            body["eof"] = True
        else:
            body["nextCursor"] = "c%d" % (i + 1)
        r[path] = body
    return r


PROV = {"2335": "0.0778", "0015": "-0.25"}


def run(rs, **kw):
    kw.setdefault("provisional", PROV)
    return AH.run(AH.FixtureTransport(rs), campaign_id="c",
                  first="2026-12-13T23:35:00Z", last="2026-12-14T00:30:00Z",
                  **kw)


def test_windows_and_slugs():
    w = AH.campaign_windows("2026-12-13T23:35Z", "2026-12-14T00:30Z")
    assert len(w) == 12
    assert w[0]["slug"] == S2335 and w[-1]["key"] == "0030"


def test_multi_page_walk_stops_at_since_and_is_complete():
    older = [trade("o%d" % i, "aec-x", "UP", "1", "0.5", "0",
                   "2026-12-12T0%d:00:00Z" % i) for i in range(5)]
    t = AH.FixtureTransport(routes(ROWS_NEWEST_FIRST + older, page=3))
    rep = AH.run(t, campaign_id="c", first="2026-12-13T23:35:00Z",
                 last="2026-12-14T00:30:00Z")
    assert rep["walk"]["complete"] is True
    assert rep["walk"]["ended"] == "older_than_since"
    assert rep["walk"]["pages"] == 4
    assert rep["walk"]["rows_before_since"] == 3
    assert [c for c in t.calls if c.startswith(ACT)][-1].endswith("c3")
    assert "%s?cursor=c4" % ACT not in t.calls     # never read past since


def test_truncation_is_reported_never_silent():
    rep = run(routes(ROWS_NEWEST_FIRST, page=2), max_pages=2, redact=False)
    assert rep["walk"]["complete"] is False
    assert rep["walk"]["ended"] == "max_pages"
    assert rep["walk"]["cursor_present"] is True
    assert rep["walk"]["next_cursor"] == "c2"
    assert rep["identity"]["closed"] is False


def test_leg_vs_window_pnl_and_fees():
    rep = run(routes(ROWS_NEWEST_FIRST))
    m = rep["per_market"]["2335"]
    assert m["net"] == "0.08"
    assert m["fees"] == "0.02"
    assert m["legs"]["UP"]["leg_pnl"] == "1.19"        # 2 - 0.80 - 0.01
    assert m["legs"]["DOWN"]["leg_pnl"] == "-1.11"     # 0 - 1.10 - 0.01
    assert m["legs"]["DOWN"]["cost_incl_fees"] == "1.11"
    assert m["maker_fills"] == 1 and m["taker_fills"] == 1
    assert m["venue_realized_pnl"] == "0.08"
    assert rep["per_market"]["0015"]["net"] == "-0.25"


def test_transfers_reward_other_and_identity():
    rep = run(routes(ROWS_NEWEST_FIRST), anchor_before="50.75")
    c = rep["campaign"]
    assert c["btc_net"] == "-0.17"
    assert c["transfers"]["net"] == "10"
    assert c["rewards_rebates"]["net"] == "1"
    assert c["rewards_rebates"]["excluded_from_trading_pnl"] is True
    assert c["other_activity"]["net"] == "-0.5" and c["other_activity"]["n"] == 1
    idn = rep["identity"]
    # 60.08 - 50.75 = 9.33 = -0.17 - 0.5 + 10 + 1
    assert idn["explained"] == "10.33" and idn["unexplained"] == "-1"
    assert idn["closed"] is False
    rep2 = run(routes(ROWS_NEWEST_FIRST), anchor_before="49.75")
    assert rep2["identity"]["unexplained"] == "0"
    assert rep2["identity"]["closed"] is True


def test_reward_never_in_trading_pnl():
    base = run(routes(ROWS_NEWEST_FIRST[1:]))
    withr = run(routes(ROWS_NEWEST_FIRST))
    assert base["campaign"]["btc_net"] == withr["campaign"]["btc_net"]
    assert base["per_market"] == withr["per_market"]


def test_discrepancy_report():
    rep = run(routes(ROWS_NEWEST_FIRST))
    assert rep["discrepancies"] == []          # 0.08 vs 0.0778 within tol
    rep = run(routes(ROWS_NEWEST_FIRST),
              provisional={"2335": "0.07", "0015": "-0.25"})
    d = {x["window"]: x for x in rep["discrepancies"]}
    assert "0015" not in d                               # -0.25 matches
    assert d["2335"]["reason"] == "net_mismatch"
    assert d["2335"]["delta"] == "0.01"
    rep = run(routes(ROWS_NEWEST_FIRST), provisional={"0030": "-0.215"})
    d = {x["window"]: x["reason"] for x in rep["discrepancies"]}
    assert d["0030"] == "provisional_net_without_account_activity"
    assert d["2335"] == "account_activity_without_provisional_net"


def test_idempotent_and_dedupes_shifted_pages():
    a = run(routes(ROWS_NEWEST_FIRST))
    b = run(routes(ROWS_NEWEST_FIRST))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    # the feed shifted by one row between pages -> the boundary row repeats
    shifted = ROWS_NEWEST_FIRST[:3] + ROWS_NEWEST_FIRST[2:]
    c = run(routes(shifted))
    assert c["walk"]["duplicate_rows_dropped"] == 1
    assert c["per_market"] == a["per_market"]
    assert c["campaign"] == a["campaign"]


def test_redacted_mode_has_no_ids():
    rep = run(routes(ROWS_NEWEST_FIRST, page=2), max_pages=2)
    AH.assert_redacted(rep)
    assert "ord-" not in json.dumps(rep)
    raw = run(routes(ROWS_NEWEST_FIRST), redact=False)
    assert "ord-t1" in json.dumps(raw)
    with pytest.raises(AssertionError):
        AH.assert_redacted(raw)


def test_missing_price_is_unresolved_not_zero():
    bad = trade("tb", S2340, "UP", "1", "0.5", "0", "2026-12-13T23:41:00Z")
    del bad["trade"]["passiveExecution"]["lastPx"]
    bad["trade"].pop("price", None)
    rep = run(routes([bad] + ROWS_NEWEST_FIRST), anchor_before="49.75")
    assert len(rep["campaign"]["unresolved_rows"]) == 1
    assert rep["identity"]["closed"] is False


def test_open_position_blocks_closure():
    rs = routes(ROWS_NEWEST_FIRST)
    rs["/v1/portfolio/positions"] = {"positions": [
        {"marketSlug": S2340, "netPositionDecimal": "1"}]}
    rep = run(rs, anchor_before="49.75")
    assert rep["campaign"]["open_btc_positions"]
    assert rep["identity"]["closed"] is False


def test_only_gets_and_cli_is_default_off(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(AH.ENABLE_ENV, raising=False)
    assert AH.main(["--campaign-id", "c", "--first-window",
                    "2026-12-13T23:35Z", "--last-window",
                    "2026-12-14T00:30Z"]) == 2
    fx = tmp_path / "fx.json"
    fx.write_text(json.dumps(routes(ROWS_NEWEST_FIRST)))
    pv = tmp_path / "p.json"
    pv.write_text(json.dumps(PROV))
    assert AH.main(["--campaign-id", "c", "--first-window",
                    "2026-12-13T23:35Z", "--last-window", "2026-12-14T00:30Z",
                    "--fixture", str(fx), "--provisional", str(pv)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["campaign"]["btc_net"] == "-0.17"
