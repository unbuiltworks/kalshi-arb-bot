"""Variant A (pure maker, traced) reproduces the frozen original MAKER_HYBRID cell by cell."""
import sys
sys.path[:0] = ["analysis/l5/btc5m_hybrid_act"]
import variants as V  # noqa: E402
import winloss as W   # noqa: E402


def test_A_equals_frozen_original_and_is_pure_maker():
    base, tapes, _ = W.load_tapes()
    w, o = tapes["heldout_nov_last40"]
    ms = sorted(w)[:25]
    w, o = {m: w[m] for m in ms}, {m: o[m] for m in ms}
    for q in (0.05, 1.0):
        r = V.simulate(w, o, base, q, "ORIG", seeds=4)
        a = V.simulate(w, o, base, q, "A", seeds=4)
        for m in ms:
            for x, y in zip(r[m], a[m]):
                assert abs(x["net"] - y["net"]) < 1e-12
                for k in ("taker_open", "taker_extend", "taker_complete",
                          "forced_rebalance", "reduction_sell"):
                    assert y["dec"][k] == 0 and y["fil"][k] == 0
                assert y["fees"] == 0
