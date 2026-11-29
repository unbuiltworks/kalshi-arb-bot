"""window_report.py: offline reader of production log slices. Synthetic
input only."""
import json
import sys

sys.path.insert(0, "analysis/l5/sports/throughput")
import window_report as W  # noqa: E402

A = "aec-cbb-aaa-bbb-2026-11-30"
B = "aec-nba-ccc-ddd-2026-11-30"


def row(sec, kind, **kw):
    t = "2026-11-30T00:%02d:%02d.000000+00:00" % (sec // 60, sec % 60)
    return {"timestamp": t.replace("+00:00", "123Z"),
            "message": "PMUS_TWO_SIDED " + json.dumps(
                dict(kind=kind, t=t, **kw))}


def hb(sec, active, rest, unp, sent, pub, scale=None):
    return row(sec, "heartbeat", active=active, capital={
        "resting_orders_usd": str(rest), "unpaired_inventory_usd": str(unp),
        "paired_awaiting_settlement_usd": "0"},
        venue_requests={"http_429": 0, "by_route": {
            "POST /v1/orders": sent, "POST /v1/order/:id/cancel": sent}},
        gateway_requests={"by_route": {"GET /v1/markets/:slug/bbo": pub},
                          "http_429_by_route": {}},
        loop={"max_gap_s": 5.0}, **({"scale": scale} if scale else {}))


def quote(sec, slug, bid, ask, want):
    return row(sec, "RN1_QUOTE", slug=slug, bid=str(bid), ask=str(ask),
               want=want, why={"YES": None, "NO": "tf_no_fair"},
               trading_first={"pre_reward_edge": {"YES": {
                   "px": "0.47", "fair_conservative": "0.50",
                   "trading_edge": "0.03"}}})


def slices(tmp_path):
    w = {"YES": {"px": "0.47", "qty": "2", "role": "open"}, "NO": None}
    rows = [
        {"timestamp": "2026-11-30T00:00:00Z",
         "message": 'L5_LIVE_HB PMUS_TWO_SIDED {"kind": "FILL"}'},
        {"timestamp": "2026-11-30T00:00:00Z", "message": "boot noise"},
        hb(0, [A], 0, 0, 0, 0, {"on": True, "rest_room_usd": "5.850",
                                 "rest_used_usd": "0", "rest_allowed": 0,
                                 "denied_total": 0, "armed_released": 0}),
        row(1, "RN1_TF_SELECT", candidates=9, with_independent_fair=7),
        quote(10, A, 0.48, 0.50, w),
        row(11, "ORDER", slug=A, side="YES", px="0.470", qty="2",
            stage="rn1_open", order_id="o1"),
        hb(60, [A, B], "0.94", 0, 1, 300,
           {"on": True, "rest_room_usd": "5.850", "rest_used_usd": "0.94",
            "rest_allowed": 1, "denied_total": 4, "armed_released": 0}),
        row(71, "FILL", slug=A, side="YES", px="0.4700", qty="2",
            order_id="o1", seen_late_s="1.0"),
        row(80, "ORDER", slug=A, side="NO", px="0.490", qty="2",
            stage="two_sided_complete", order_id="o2"),
        row(90, "ORDER", slug=B, side="YES", px="0.300", qty="2",
            stage="rn1_open", order_id="o3"),
        row(100, "reactive_pull", slug=B, reason="jump_4_ticks", legs=1,
            latency_ms=400),
        hb(120, [A, B], "0.98", "0.94", 3, 600),
        row(130, "FILL_MARKOUT", slug=A, side="YES", px="0.4700", qty="2",
            order_id="o1", role="open", book_before={"entry_vs_mid": 0.02},
            h={"5": {"markout": 0.01}, "30": {"markout": -0.02}}),
        row(140, "FILL_MARKOUT", slug=A, side="YES", px="0.4700", qty="2",
            order_id="o1", role="open", book_before={"entry_vs_mid": 0.02},
            h={"5": {"markout": 0.01}, "30": {"markout": -0.02},
               "120": {"markout": -0.03}}),
        row(150, "PILOT_PNL", loss_stop_usd="6.50",
            cash={"cash_usd": "300"}, realized_net_usd="0",
            settled_net_usd="0", settled_markets=0),
        hb(180, [A], "0.98", "0.94", 2, 30),          # counters: a restart
    ]
    p1, p2 = tmp_path / "a.json", tmp_path / "b.json"
    p1.write_text(json.dumps({"deploy": rows[:10]}))
    p2.write_text(json.dumps({"deploy": rows[8:]}))    # overlapping slice
    return [str(p1), str(p2)]


def test_forbidden_lines_are_never_parsed_and_overlaps_count_once(tmp_path):
    ev, stat = W.load(slices(tmp_path))
    assert stat["skipped_forbidden"] == 2 or stat["skipped_forbidden"] == 1
    assert stat["duplicates"] == 2 and stat["other_lines"] >= 1
    assert sum(1 for e in ev if e["kind"] == "FILL") == 1
    assert all(W.FORBIDDEN not in json.dumps(e) for e in ev)


def test_report_numbers(tmp_path, capsys):
    paths = slices(tmp_path)
    ev, stat = W.load(paths)
    r = W.build(ev)
    assert r["orders"]["placed"] == 3 and r["orders"]["completion"] == 1
    lives = {o["order_id"]: o for o in W.order_lives(ev, ev[-1]["T"])}
    assert lives["o1"]["end"] == "filled" and lives["o1"]["rest_s"] == 59.0
    assert lives["o3"]["end"] == "reactive_pull"
    assert lives["o3"]["rest_s"] == 10.0
    assert lives["o2"]["end"] == "window_end"
    bt = r["orders"]["behind_touch_at_placement_usd"]["opening"]
    assert bt["n"] == 1 and bt["median"] == 0.01      # 0.48 touch - 0.47
    assert r["orders"]["edge_at_placement_usd_opening"]["median"] == 0.03
    assert r["fills"]["fills"] == 1 and r["fills"]["opening_fills"] == 1
    assert r["fills"]["by_sport"]["cbb"]["fills"] == 1
    assert r["fills"]["by_sport"]["nba"]["orders"] == 1
    assert r["markets"]["active"]["peak"] == 2
    assert r["markets"]["eligible_candidates"]["max"] == 9
    mk = r["markouts"]["all"]                # the fuller line replaces
    assert mk["fills"] == 1 and mk["120s"]["mean"] == -0.03
    assert mk["30s"]["negative_pct"] == 100.0
    assert r["capital"]["committed"]["peak_usd"] == 1.92
    assert r["capital"]["at_risk_vs_stop_pct"]["peak"] == round(
        100 * 1.92 / 6.5, 1)
    # counters: 0 -> 1 -> 3, then a restart to 2 = 3 + 2 per route
    assert r["requests"]["cancel_posts"] == 5
    assert r["scale"]["denied_total"] == 4
    assert r["scale"]["used_above_room_heartbeats"] == 0
    assert W.main(paths + ["--json", str(tmp_path / "o.json")]) == 0
    out = capsys.readouterr().out
    assert "Window report" in out and W.FORBIDDEN not in out
    assert json.loads((tmp_path / "o.json").read_text())["fills"]


def test_empty_input_and_window_filter(tmp_path):
    p = tmp_path / "e.json"
    p.write_text(json.dumps({"deploy": []}))
    assert W.build(W.load([str(p)])[0])["error"]
    ev, stat = W.load(slices(tmp_path), since=W.ts("2026-11-30T00:01:00Z"))
    assert stat["outside_window"] > 0 and ev[0]["T"] >= W.ts(
        "2026-11-30T00:01:00Z")


def test_split_by_fair_source(tmp_path, capsys):
    """Review 30 Nov: every trade metric split by the decision's pricing
    source; lines without the field (flag off) land under "none"."""
    rows = [
        hb(0, [A, B], 0, 0, 0, 0),
        row(10, "ORDER", slug=A, side="YES", px="0.40", qty="2",
            stage="rn1_open", order_id="k1", fair_source="kalshi"),
        row(20, "FILL", slug=A, side="YES", px="0.40", qty="2",
            order_id="k1"),
        row(30, "ORDER", slug=A, side="NO", px="0.55", qty="2",
            stage="two_sided_complete", order_id="k2", fair_source="intl"),
        row(40, "FILL", slug=A, side="NO", px="0.55", qty="2",
            order_id="k2", fair_source="intl"),
        row(41, "PAIR_LOCKED", slug=A, pairs="2", avg_pair_cost="0.95",
            locked_edge_per_pair="0.05", fair_source=["kalshi", "intl"]),
        row(50, "ORDER", slug=B, side="YES", px="0.30", qty="2",
            stage="rn1_open", order_id="n1"),
        row(60, "FILL_MARKOUT", slug=A, side="YES", px="0.40", qty="2",
            order_id="k1", role="open", h={"30": {"markout": -0.01}}),
        row(70, "CAMPAIGN_ECONOMICS", ok=True, by_source={
            "kalshi": {"settled_net_usd": "0.10"}}),
        hb(120, [A, B], 0, 0, 0, 0),
    ]
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"deploy": rows}))
    r = W.build(W.load([str(p)])[0])["by_fair_source"]
    assert set(r) == {"kalshi", "intl", "none"}
    assert r["kalshi"]["fills"] == 1 and r["kalshi"]["opening_fills"] == 1
    assert r["kalshi"]["markets"] == 1
    assert r["kalshi"]["markets_source_changed"] == 1
    assert r["kalshi"]["pairs_locked_events"] == 1
    # review 30 Nov: the locked edge is split by the matched legs (Kalshi
    # YES 2, intl NO 2), never given whole to the opening source
    assert r["kalshi"]["locked_pair_edge_usd"] == 0.05
    assert r["intl"]["locked_pair_edge_usd"] == 0.05
    assert r["kalshi"]["markouts"]["30s"]["mean"] == -0.01
    assert r["kalshi"]["campaign_economics"]["settled_net_usd"] == "0.10"
    assert r["intl"]["completion_fills"] == 1 and r["intl"]["fills"] == 1
    assert r["none"]["orders"] == 1 and r["none"]["fills"] == 0
    assert W.main([str(p)]) == 0
    assert "By fair_source" in capsys.readouterr().out


def test_mixed_source_market_sums_exactly(tmp_path):
    """Review 30 Nov: a market whose source changed mid-life; every money
    field summed over sources equals the window total, nothing counted
    twice."""
    rows = [
        hb(0, [A, B], 0, 0, 0, 0),
        row(10, "ORDER", slug=A, side="YES", px="0.40", qty="1",
            stage="rn1_open", order_id="k1", fair_source="kalshi"),
        row(11, "FILL", slug=A, side="YES", px="0.40", qty="1",
            order_id="k1"),
        row(12, "ORDER", slug=A, side="YES", px="0.42", qty="2",
            stage="rn1_extend", order_id="k2", fair_source="kalshi"),
        row(13, "FILL", slug=A, side="YES", px="0.42", qty="2",
            order_id="k2"),
        row(14, "ORDER", slug=A, side="NO", px="0.52", qty="2",
            stage="two_sided_complete", order_id="i1", fair_source="intl"),
        row(15, "FILL", slug=A, side="NO", px="0.52", qty="2",
            order_id="i1"),
        row(16, "PAIR_LOCKED", slug=A, pairs="2", avg_pair_cost="0.93",
            locked_edge_per_pair="0.07", fair_source=["kalshi", "intl"]),
        row(20, "ORDER", slug=B, side="YES", px="0.30", qty="1",
            stage="rn1_open", order_id="i2", fair_source="intl"),
        row(21, "FILL", slug=B, side="YES", px="0.30", qty="1",
            order_id="i2"),
        row(30, "PILOT_PNL", ok=True, by_market={
            A: {"status": "settled", "net": "0.70", "pair_edge": "0.14",
                "completed_pairs": "2", "fair_source": ["kalshi", "intl"]},
            B: {"status": "settled", "net": "-0.30", "pair_edge": "0",
                "completed_pairs": "0", "fair_source": "intl"}}),
        hb(120, [A, B], 0, 0, 0, 0),
    ]
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"deploy": rows}))
    r = W.build(W.load([str(p)])[0])["by_fair_source"]
    tot = {"fills": 4, "contracts": 6.0, "spend_usd": 2.58,
           "locked_pair_edge_usd": 0.14}
    for k, v in tot.items():
        assert round(sum(x[k] for x in r.values()), 6) == v, k
    assert round(sum(x["pilot_pnl"]["net_usd"] for x in r.values()
                     if "pilot_pnl" in x), 6) == 0.40
    # pair edge 0.14: 2 Kalshi + 2 intl matched contracts -> 0.07 each;
    # the residual Kalshi YES carries 0.70 - 0.14
    assert r["kalshi"]["pilot_pnl"]["net_usd"] == 0.63          # .07+.56
    assert r["intl"]["pilot_pnl"]["net_usd"] == -0.23           # .07-.30
    assert r["kalshi"]["pilot_pnl"]["markets"] == 1   # opening source
    assert r["intl"]["fills"] == 2 and r["kalshi"]["fills"] == 2
