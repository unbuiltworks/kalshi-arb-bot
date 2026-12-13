import json

from src import l5_pair_ceiling_sim as s


def _win(trades, books, length=300.0):
    return s.Window("cpc-btc-updown-5m-2026-12-12-1935z", length, trades, books)


def _book(t, b, bs, a, as_, full=False):
    return {"t": t, "b": [[b, bs]], "a": [[a, as_]], "full": full}


def test_seed_shading_respects_ceiling():
    assert s.seed_prices(0.50, 0.48, 0.96) == (0.48, 0.48)
    u, d = s.seed_prices(0.55, 0.44, 0.94)
    assert round(u + d, 2) <= 0.94
    assert s.mode_price(0.50, "join") == 0.50
    assert s.mode_price(0.50, "below") == 0.49


def test_no_fill_on_quotes_alone():
    w = _win([{"t": 299.0, "px": 0.9, "qty": 1, "agg": "buy"}],
             [_book(0, 0.50, 10, 0.52, 10)] + [_book(t, 0.50, 0, 0.52, 0) for t in range(1, 290)])
    r = s.simulate_window(w, s.Params(ceiling=0.98, mode="join"))
    # one print through DOWN price (0.48 down = 0.52 up) at t=299: after
    # completion cutoff orders are cleared, so nothing fills
    assert r["fills"] == []


def test_queue_ahead_consumed_before_us():
    bk = [_book(0, 0.50, 10, 0.52, 1000)]
    tr = [{"t": 10, "px": 0.50, "qty": 9, "agg": "sell"},
          {"t": 11, "px": 0.50, "qty": 0.6, "agg": "buy"},   # wrong aggressor
          {"t": 12, "px": 0.50, "qty": 1.2, "agg": "sell"},
          {"t": 299, "px": 0.99, "qty": 1, "agg": "buy"}]
    r = s.simulate_window(_win(tr, bk), s.Params(ceiling=0.98, mode="join"))
    ups = [f for f in r["fills"] if f["side"] == "UP"]
    assert len(ups) == 1 and abs(ups[0]["qty"] - 0.2) < 1e-9  # 10 ahead, 9+1 used
    r2 = s.simulate_window(_win(tr, bk), s.Params(ceiling=0.98, mode="join", queue_mult=2))
    assert not [f for f in r2["fills"] if f["side"] == "UP"]


def test_trade_through_fills_and_pair_completes():
    bk = [_book(0, 0.50, 100, 0.52, 100)]
    tr = [{"t": 10, "px": 0.49, "qty": 5, "agg": "sell"},   # through UP 0.50
          {"t": 20, "px": 0.53, "qty": 5, "agg": "buy"},    # through DOWN 0.48
          {"t": 299, "px": 0.99, "qty": 1, "agg": "buy"}]
    r = s.simulate_window(_win(tr, bk), s.Params(ceiling=0.98, mode="join", max_pairs=1))
    assert r["cycles"] == 1
    assert abs(r["pairs"][0]["cost"] - 0.98) < 1e-9
    assert abs(r["matched"]["initial"] - 0.01) < 1e-9 and r["unmatched_qty"] == 0
    assert r["fills"][0]["how"] == "through"


def test_one_leg_settles_as_residual():
    bk = [_book(0, 0.50, 100, 0.52, 100)]
    tr = [{"t": 10, "px": 0.49, "qty": 5, "agg": "sell"},
          {"t": 299, "px": 0.01, "qty": 1, "agg": "sell"}]  # DOWN wins
    r = s.simulate_window(_win(tr, bk), s.Params(ceiling=0.98, mode="join"))
    assert r["cycles"] == 0 and abs(r["resid"]["initial"] + 0.25) < 1e-9
    summ = s.summarise([r])
    assert summ["one_leg_windows"] == 1 and summ["net"] == -0.25


def test_full_depth_level_absent_means_empty_queue():
    p = s.Params(ceiling=0.98, mode="below")
    full = {"b": [[0.50, 10.0], [0.48, 3.0]], "a": [[0.52, 7.0]], "full": True}
    assert s.queue_ahead(full, "UP", 0.49, p) == 0.0
    assert s.queue_ahead(full, "UP", 0.48, p) == 3.0
    touch = dict(full, full=False)
    assert s.queue_ahead(touch, "UP", 0.49, p) == 10.0  # ASSUMED touch size


def test_prints_and_steps_loader_and_cli(tmp_path, capsys):
    rows = [{"m": "1935", "d": "2026-12-12", "tt": f"19:35:{i % 60:02d}.000",
             "px": "0.49", "q": "5", "dir": "sell", "b": "0.50", "a": "0.52"} for i in range(5, 50)]
    rows.append({"m": "1935", "d": "2026-12-12", "tt": "19:39:58.000", "px": "0.99",
                 "q": "1", "dir": "buy", "b": "0.98", "a": "0.99"})
    tp = tmp_path / "t.jsonl"
    tp.write_text("\n".join(json.dumps(r) for r in rows))
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps([{"market": "cpc-btc-updown-5m-2026-12-12-1935z",
                               "utc": "2026-12-12T19:35:01+00:00",
                               "depth_at_decision": {"bid": "0.50", "ask": "0.52",
                                                     "bid_shares": "20", "ask_shares": "30"}}]))
    ws = s.load_prints_and_steps(tp, [sp], min_trades=10)
    assert len(ws) == 1 and ws[0].outcome_up() is True
    assert s.main(["--prints", str(tp), "--steps", str(sp), "--max-pairs", "1", "--min-trades", "10"]) == 0
    out = capsys.readouterr().out
    assert "| 0.94 | join |" in out


def test_md_root_loader(monkeypatch, tmp_path):
    from src import md_capture as mc
    from datetime import datetime, timezone
    m = "cpc-btc-updown-5m-2026-12-12-1935z"
    t0 = datetime(2026, 12, 12, 19, 35, tzinfo=timezone.utc).timestamp()
    ev = [mc.ReplayEvent("book", m, int((t0 - 1) * 1e9), None, {"k": "book"}),
          mc.ReplayEvent("trade", m, int((t0 + 10) * 1e9), None,
                         {"k": "trade", "px": "0.49", "qty": "5", "side": "sell"}),
          mc.ReplayEvent("trade", m, int((t0 + 299) * 1e9), None,
                         {"k": "trade", "px": "0.01", "qty": "1", "side": "sell"})]
    ev[0].bids = [["0.50", "10"]]
    ev[0].asks = [["0.52", "10"]]
    monkeypatch.setattr(mc, "replay", lambda root, markets=None: iter(ev))
    ws = s.load_md_root(tmp_path)
    assert len(ws) == 1 and ws[0].books[0]["full"] and ws[0].outcome_up() is False
    r = s.simulate_window(ws[0], s.Params(ceiling=0.98, mode="join"))
    assert r["fills"] and r["fills"][0]["side"] == "UP"
