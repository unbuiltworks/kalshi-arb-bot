"""Sports Win-Win maker controller + manual-fill ingestion (synthetic only)."""
from decimal import Decimal as D

from src import sports_winwin_maker as W
from src import sports_winwin_manual_ingest as I

# deterministic regression fixture "jeong_lee" (owner example, Kalshi manual):
# 40 YES for $26.90 total + 40 NO for $11.10 total = $38.00, $40 either way.
JEONG_LEE = [("YES", D("0.67"), D(30)), ("YES", D("0.68"), D(10)),
             ("NO", D("0.28"), D(30)), ("NO", D("0.27"), D(10))]


def _jl():
    inv = W.Inventory()
    for s, p, q in JEONG_LEE:
        inv.add(s, p, q)          # gross: before fees/rewards
    return inv


def test_jeong_lee_payoff_vector_exact():
    inv = _jl()
    assert inv.cost["YES"] == D("26.90") and inv.cost["NO"] == D("11.10")
    assert inv.total_cost() == D("38.00")
    assert inv.payoff_vector() == {"YES": D("2.00"), "NO": D("2.00")}
    assert (inv.floor() / inv.total_cost()).quantize(D("0.0001")) == D("0.0526")
    e = W.economics(inv, 1)
    assert e["matched_contracts"] == 40 and e["residual_contracts"] == 0
    assert e["pair_cost"] == D("0.95") and e["net"] == D("2.00")
    assert W.economics(inv, 0)["net"] == D("2.00")


def test_jeong_lee_via_ingest():
    rows = [{"ticker": "T", "side": s.lower(), "action": "buy",
             "count": str(q), "price": str(int(p * 100)),
             "created_time": str(i), "fee": "0"}
            for i, (s, p, q) in enumerate(JEONG_LEE)]
    rec = I.reconstruct(rows, results={"T": "no"})["T"]
    assert rec["payoff_vector"] == {"YES": D("2.00"), "NO": D("2.00")}
    assert rec["net"] == D("2.00") and not rec["incomplete_pair"]
    agg = I.aggregate({"T": rec})
    assert agg["net_usd_settled"] == 2.0 and "T" not in str(agg)


def test_kalshi_fee_applied_when_not_exported():
    rows = [{"ticker": "T", "side": "yes", "count": "10", "yes_price": "50",
             "created_time": "1"}]
    rec = I.reconstruct(rows)["T"]
    # ceil(0.0175*10*0.5*0.5 = 0.04375) = 0.05
    assert rec["fees"] == D("0.05") and rec["incomplete_pair"]
    assert rec["label"] == "unsettled"


def test_incomplete_pair_residual_loss():
    rows = [{"ticker": "T", "side": "yes", "count": "10", "price": "0.60",
             "created_time": "1", "fee": "0"}]
    rec = I.reconstruct(rows, results={"T": "no"})["T"]
    assert rec["net"] == D("-6.00") and rec["unsuccessful"]


def test_off_by_default():
    assert not W.enabled({})
    assert W.enabled({W.ENABLE_ENV: "YES"})


BOOK = W.Book(D("0.50"), D("0.52"))


def test_b_quotes_two_ticks_below_both_sides():
    d = W.decide(W.CONFIG_B, W.PMUS, BOOK, W.Inventory(), {})
    assert d.quotes["YES"] == (D("0.48"), D(5))
    assert d.quotes["NO"] == (D("0.46"), D(5))   # (1-0.52) - 0.02


def test_c_favours_deficit_and_completes_patiently():
    inv = W.Inventory()
    inv.add("YES", D("0.48"), D(10))
    d = W.decide(W.CONFIG_C, W.PMUS, BOOK, inv, {})
    px, q = d.quotes["NO"]
    assert q == D(10)                     # deficit side sized to the gap
    assert px <= D("0.48")                # never above own bid (maker)
    assert px + D("0.48") <= W.CONFIG_C.pair_cap
    assert d.quotes["YES"] is None or d.quotes["YES"][1] < D(5)


def test_floor_blocks_add_beyond_loss_cap():
    inv = W.Inventory()
    inv.add("YES", D("0.48"), D(10))      # worst case -4.80
    cfg = W.CONFIG_B
    d = W.decide(cfg, W.PMUS, BOOK, inv, {})
    assert d.quotes["YES"] is None and d.why["YES"] in ("floor", "market_cap")


def test_d_taker_only_when_floor_improves_net_of_fee():
    inv = W.Inventory()
    inv.add("YES", D("0.40"), D(5))
    cheap = W.Book(D("0.44"), D("0.46"), D(100), D(100))   # NO ask 0.56
    d = W.decide(W.CONFIG_D, W.PMUS, cheap, inv, {})
    assert d.taker is not None and d.taker[0] == "NO"
    dear = W.Book(D("0.30"), D("0.32"), D(100), D(100))    # NO ask 0.70
    assert W.decide(W.CONFIG_D, W.PMUS, dear, inv, {}).taker is None


def test_worst_floor_counts_outstanding_orders():
    inv = W.Inventory()
    f = W.worst_floor(inv, [("YES", D("0.5"), D(4)), ("NO", D("0.45"), D(4))],
                      W.PMUS)
    assert f == D("-2.0")


def test_risk_reducing_exempt_default_off_and_rejected_research_flag():
    from src import sports_winwin_maker as WM
    for c in (WM.CONFIG_B, WM.CONFIG_C, WM.CONFIG_D, WM.CONFIG_E, WM.CONFIG_F):
        assert c.risk_reducing_exempt is False
