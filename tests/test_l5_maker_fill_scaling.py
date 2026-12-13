from src import l5_maker_fill_scaling as fs

S = 10 ** 9


def bk(t, bids, asks):
    return {"k": "book", "rw": t * S, "b": [[p, q] for p, q in bids],
            "a": [[p, q] for p, q in asks]}


def tr(t, px, qty):
    return {"k": "trade", "rw": t * S, "px": px, "qty": qty}


EV = [bk(0, [("0.40", "3")], [("0.42", "4")]),
      tr(1, "0.40", "2"), tr(2, "0.40", "2"), tr(3, "0.39", "5"),
      tr(4, "0.42", "1"), tr(5, "0.43", "10")]


def test_up_bid_queue_ahead_then_through():
    r = fs.simulate(EV, "UP", 0.40, 0.5, 0, 60)
    assert r["ahead0"] == 3.0 and r["filled"] == 0.5 and r["t_full_s"] == 2.0
    r = fs.simulate(EV, "UP", 0.40, 5.0, 0, 60)
    assert r["filled"] == 5.0 and r["t_first_s"] == 2.0 and r["t_full_s"] == 3.0


def test_horizon_bounds_fill():
    r = fs.simulate(EV, "UP", 0.40, 5.0, 0, 2.5)
    assert r["filled"] == 1.0 and r["t_full_s"] is None


def test_down_bid_maps_to_up_offer():
    # DOWN bid 0.58 == UP offer 0.42 with 4 ahead; 1 at, then 10 through
    r = fs.simulate(EV, "DOWN", 0.58, 2.5, 0, 60)
    assert r["ahead0"] == 4.0 and r["filled"] == 2.5 and r["t_full_s"] == 5.0


def test_optimistic_model_credits_cancels_ahead():
    ev = [bk(0, [("0.40", "10")], [("0.42", "1")]),
          bk(1, [("0.40", "1")], [("0.42", "1")]), tr(2, "0.40", "2")]
    assert fs.simulate(ev, "UP", 0.40, 1.0, 0, 60, "pess")["filled"] == 0.0
    assert fs.simulate(ev, "UP", 0.40, 1.0, 0, 60, "opt")["filled"] == 1.0


def test_scaling_table_normalises_to_smallest():
    runs = [{"size": 0.5, "filled": 0.5, "t_full_s": 1.0},
            {"size": 5.0, "filled": 2.5, "t_full_s": None}]
    t = fs.scaling_table(runs)
    assert t[0]["vs_smallest"] == 1.0 and t[1]["vs_smallest"] == 0.5
    assert t[1]["full_fill_rate"] == 0.0


def test_cli_end_to_end_on_md_capture_tape(tmp_path, capsys):
    from src import md_capture as mc
    import gzip, json
    n = mc.Normalizer(depth=0)
    recs = []
    recs += n.frame({"marketData": {"marketSlug": "m", "bids": [{"px": {"value": "0.40"}, "qty": "1"}],
                                    "offers": [{"px": {"value": "0.42"}, "qty": "1"}]}}, 1 * S, 1)
    recs += n.frame({"trade": {"marketSlug": "m", "price": {"value": "0.39"}, "qty": "9",
                               "tradeId": "x"}}, 2 * S, 2)
    p = tmp_path / (mc.FILE_PREFIX + "0001" + mc.FILE_SUFFIX)
    with gzip.open(p, "wt") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")
    assert fs.main(["--root", str(tmp_path), "--market", "m", "--offsets", "0"]) == 0
    out = json.loads(capsys.readouterr().out)
    row = out["tables"]["UP|0|pess"][-1]
    assert row["size"] == 5.0 and row["mean_fill_frac"] == 1.0
