from decimal import Decimal as D
import json

import pytest

from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_package_inventory_first as P
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import l5_btc5m_inventory_first_lane as L
from tests.test_l5_btc5m_inventory_first import CFG, propose

PARAMS = dict(independent_v1=True, phased=2, swing=.05, seed_downside_usd=.10,
              seed_until_s=260, late_from_s=260, last_add_s=260, complete_until_s=270)
PROFILE = dict(CFG, **{k: D(str(v)) for k,v in PARAMS.items() if k != "independent_v1"},
               independent_v1=True)


def book(mid):
    mid = D(str(mid))
    return dict(bid=mid-D(".01"), ask=mid+D(".01"), age_s=.1)


def args():
    a = P.MODE + ["--independent-v1"]
    a[a.index("--stage")+1] = "0.1"
    a[a.index("--open-qty")+1] = "0.10"
    return a


def pinned_env(capsys, monkeypatch):
    """What test_session arms: the package tool's own INDEPENDENT_V1 set (stage table, exact seed keys,
    the mode pinned in both grant documents by the tool) carried onto the harness's documents the way
    the admission harness carries a lane -- the lane's variables verbatim, the documents' limits and
    grants onto the harness's own identities, dates and nonces. PARAMS is what that set runs."""
    from src import l5_btc5m_execution as X
    from tests import l5_btc5m_admission_check as AC
    try:
        rc, doc = P._main(capsys, args())
        assert rc == 0 and doc["validation"]["ok"], doc["validation"]
    finally:
        P.P.set_stage(None)
    lane = doc["arm_set"]
    seed = json.loads(lane[WW.PARAMS_ENV])
    assert set(seed) == X.INDEPENDENT_SEED_KEYS and all(seed[k] == v for k, v in PARAMS.items())
    pkg, arm = F.package()
    arm = dict(arm)
    for key in X.FIRST_CHECK_DOCS + ("L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",):
        mine, theirs = json.loads(arm[key]), json.loads(lane[key])
        assert theirs["size_stage_limits"] == X.INDEPENDENT_STAGE_TABLE
        if key in X.FIRST_CHECK_DOCS:
            assert theirs[X.INDEPENDENT_FIELD] == X.INDEPENDENT_BOUNDS
        mine.update({k: v for k, v in theirs.items()
                     if k not in AC.IDENTITY_KEYS and "nonce" not in k and "utc" not in k})
        arm[key] = json.dumps(mine)
    halt, lane_halt = json.loads(arm["L5_BTC5M_CAMPAIGN_LOSS_HALT"]), json.loads(lane["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    halt.update({k: lane_halt[k] for k in ("max_loss_usd", "stop_consecutive_losses", "stop_loss_per_window_usd")})
    arm["L5_BTC5M_CAMPAIGN_LOSS_HALT"] = json.dumps(halt)
    from src import l5_behaviour_probe as PROBE
    if arm.get(PROBE.ACCUMULATION_DOC_SHA256_ENV):
        arm[PROBE.ACCUMULATION_DOC_SHA256_ENV] = PROBE.campaign_document_sha256(arm[PROBE.CAMPAIGN_DOC_ENV])
    monkeypatch.setattr(F, "package", lambda: (pkg, arm))
    env = {k: v for k, v in lane.items() if k not in AC.DOC_KEYS and "ORDER_ID" not in k}
    env.update({k: "" for k in arm if k not in lane})
    assert X.inventory_first_fault(dict(arm, **env), arming=True) is None
    return env


def test_package(capsys):
    try:
        rc, doc = P._main(capsys, args())
        assert rc == 0 and doc["validation"]["ok"], doc["validation"]
        arm = doc["arm_set"]
        assert WW.config(arm)["independent_v1"] and not WW.two_sided(WW.config(arm))
        assert json.loads(arm[L.ENVELOPE])["taker_allowed"] is False
    finally:
        P.P.set_stage(None)


@pytest.mark.parametrize("flip", [True, False])
def test_unpaired_then_reversal(flip):
    fills = []
    for t, m in [(2, ".45"), (30, ".34"), (245, ".75")]:
        o, tr = propose(fills, book(1-D(m) if flip else m), t, cfg=PROFILE)
        assert o and o["post_only"], tr
        fills.append((o["side"], o["qty"], o["qty"]*o["price"]))
    assert fills[0][0] == fills[1][0] != fills[2][0]
    assert min(map(D,tr["if_filled"].values())) > 0


@pytest.mark.parametrize("path", [F.oscillating, F.one_way, lambda t: book(.45 if t < 40 else .34 if t < 90 else .25 if t < 160 else .78 if t < 210 else .90)])
def test_session(tmp_path, monkeypatch, capsys, path):
    sim = F.Sim(tmp_path, monkeypatch, path, extra_env=pinned_env(capsys, monkeypatch))
    sim.session.run()
    orders = F.ww_orders(sim)
    print([(o["side"],str(o["price"]),str(o["qty"])) for o in orders], sim.ex.inventory(F.M0))
    assert orders and all(o["post_only"] for o in orders), str(sim.steps()[:1])[:1200]
    assert any(s.get("inventory_first",{}).get("policy")=="INDEPENDENT_V1" for s in sim.steps())


def test_late_add_and_exit():
    filled = [("UP", D(".10"), D(".044"))]
    for t in (240, 245, 259):
        o, tr = propose(filled, book(".32"), t, cfg=PROFILE, strict_open=True)
        assert (o["side"], o["qty"], o["price"]) == ("UP", D(".05"), D(".30"))
    assert propose(filled, book(".32"), 260, cfg=PROFILE)[0] is None
    assert propose(filled, book(".72"), 269, cfg=PROFILE)[0]["side"] == "DOWN"
    assert propose(filled, book(".72"), 270, cfg=PROFILE)[0] is None
    assert propose(filled, book(".32"), 245, cfg=PROFILE, pending=[("UP",D(".1"),D(".3"),D(0))])[0] is None


@pytest.mark.parametrize("side", WW.SIDES)
@pytest.mark.parametrize("fee", ["0",".001",".01",".02"])
@pytest.mark.parametrize("partial", [True,False])
def test_monotone(side, fee, partial):
    fills = []
    for j in range(9):
        mid = D(".49") - D(".055") * j
        mid = mid.quantize(D(".01"))
        o, tr = propose(fills, book(mid if side=="UP" else 1-mid), j*31,
                        cfg=PROFILE, fee_per_order=D(fee))
        if o:
            assert o["side"] == side
            q = D(".01") if partial else o["qty"]
            fills.append((side,q,q*o["price"]+D(fee)))
        assert sum(c for _,_,c in fills) <= D(".10")
        assert sum(q for _,q,c in fills) <= D(".20")
    assert fills


def test_peak_and_spoofed_profile():
    assert WW.config({WW.PARAMS_ENV:json.dumps(PARAMS)}) == WW.INVALID
    assert WW.config({IF.ENV:"ON",WW.PARAMS_ENV:json.dumps(dict(PARAMS,two_sided_open=True))}) == WW.INVALID
    fills = [("UP",D(".1"),D(".04")), ("DOWN",D(".1"),D(".03"))]
    o, tr = propose(fills, book(".25"), 175, cfg=PROFILE, fee_per_order=D(".001"))
    assert o and D(tr["reserved_floor"]) >= D(".015")
    assert propose(fills, book(".25"), 175, cfg=PROFILE, observed_peak=D(".07"))[0] is None


@pytest.mark.parametrize("mirror", [False,True])
@pytest.mark.parametrize("case", ["late","partial","trend","reversal","fees"])
def test_generated_profile(tmp_path, capsys, case, mirror):
    from tests import l5_btc5m_inventory_first_admission as A
    try:
        rc, doc = P._main(capsys, args())
        assert rc == 0 and doc["validation"]["ok"]
    finally:
        P.P.set_stage(None)
    paths = {
        "late": [(0,.45),(10,.43),(240,.31),(250,.27),(260,.69),(265,.74)],
        # (5 s later than it was: the opening goes out at 5 s, on the second agreeing frame)
        "partial": [(0,.45),(15,.39),(35,.31),(65,.30),(95,.76),(125,.82)],
        "reversal": [(0,.45),(10,.42),(25,.33),(40,.30),(75,.78),(90,.83),(120,.91)],
        "trend": [(0,.45),(10,.42),(20,.32),(35,.29),(60,.20),(180,.11),(240,.04),(265,.02)]}
    points = paths.get(case, paths["trend"])
    if mirror:
        points = [(t,round(1-m,2)) for t,m in points]

    def partial(sim,t,oids):
        # (the opening goes out at 5 s, on the second agreeing frame, and is first found resting at 10 s)
        if t == 10 and oids and not getattr(sim, "_partial_done", False):
            sim._partial_done = True
            sim.venue.fill(oids[0],"0.05")

    r = A.run(A.lane_env(doc["arm_set"]),case,A.plateau(points),cons=D("1.18"),
              ven=D("1.18"),workdir=str(tmp_path),settle=str(int(mirror)),
              swap=case=="partial",before=partial if case=="partial" else None,
              fee=".02" if case=="fees" else None)
    b = r["if"]
    assert r["preflight"]=="PASSED" and not r.get("error") and r["reconcile"]["qty_match"]
    assert not b["open_after"] and not b["venue_open_after"]
    assert all(max(l["vopen"],l["lopen"]) <= 1 and l["wc"]["ok"]
               and l["wc"]["worst"] >= D("-.10") for l in b["log"])
    assert 0 < len(r["orders"]) <= 10
    for i,o in enumerate(r["orders"]):
        assert o["post_only"] and o["t"] < 270
        side = o["side"]
        inv = o["inv_before"]
        gap = D(inv["UP" if side=="DOWN" else "DOWN"]) - D(inv[side])
        if i>=4 or o["t"]>=260:
            assert D(o["qty"]) <= gap
        elif o["t"]>=240 and gap<=0:
            assert D(o["qty"]) <= D(".05")
    if case=="late":
        assert any(o["t"]==245 and D(o["qty"])==D(".05")
                   and o["side"]==r["orders"][0]["side"] for o in r["orders"])
    elif case=="partial":
        assert max(b["qty"].values())==D(".05") and b["fills"]==1
    elif case=="reversal":
        assert b["fills"]==4 and min(b["payoff"].values())>0
    else:
        assert b["fills"]==2 and min(b["payoff"].values())<0
