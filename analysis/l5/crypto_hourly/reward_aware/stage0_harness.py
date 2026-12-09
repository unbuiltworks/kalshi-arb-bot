"""Stage 0, WITHOUT production: the real reward-aware crypto lane, observe-only, keyless.

A harness AROUND the lane's own code (src/pmus_sports_two_sided.Engine, src/pmus_crypto_rewards,
src/pmus_crypto_feed) -- not a copy of it. It reads the public gateway only. It holds no credential, sets no
arm key and no approval, and its venue object REFUSES every signed call (place / cancel / order status):
any attempt is counted and raises. The lane is configured as the Stage A packet proposes (10 a side) so that
what it WOULD quote is what is measured; with no arm key Engine.place refuses and the crypto step never calls it.

What a production Stage 0 would add and this cannot: signed-read pacing against the real request budget,
the real account/meter reads, the watchdog. That needs a disarmed deploy.

usage: stage0_harness.py <repo> <out dir> <stop unix time>
"""
import json, os, sys, time, urllib.request
REPO, OUT, STOP = sys.argv[1], sys.argv[2], float(sys.argv[3])
for k in ("PMUS_CRYPTO_ARM", "PMUS_CRYPTO_PILOT_APPROVAL"):
    os.environ.pop(k, None)                      # never armed
os.environ.update({
    "PMUS_TWO_SIDED_ENABLED": "YES", "PMUS_TWO_SIDED_RN1": "1",
    "PMUS_TWO_SIDED_STATE_DIR": OUT + "/state",
    "PMUS_CRYPTO_REWARDS": "1", "PMUS_CRYPTO_RA": "1", "PMUS_CRYPTO_RA_SERIES": "1d",
    "PMUS_CRYPTO_RA_PROBE": "1", "PMUS_CRYPTO_RA_CONCENTRATE": "1", "PMUS_CRYPTO_RA_ADAPTIVE": "1",
    "PMUS_CRYPTO_RA_CLIP": "10", "PMUS_CRYPTO_QTY": "10", "PMUS_CRYPTO_MIN_QTY": "10",
    "PMUS_CRYPTO_RA_MAX_UNPAIRED_QTY": "10", "PMUS_CRYPTO_RA_MAX_UNPAIRED_USD": "7.00",
    "PMUS_CRYPTO_RA_PX_MIN": "0.30", "PMUS_CRYPTO_RA_PX_MAX": "0.70",
    "PMUS_CRYPTO_LOSS_STOP_USD": "7", "PMUS_CRYPTO_HARD_LOSS_BUDGET": "1",
    "PMUS_CRYPTO_RA_REENTER_S": "60", "PMUS_CRYPTO_RA_PULL_S": "90", "PMUS_CRYPTO_RA_OPEN_DELAY_S": "60",
    "PMUS_CRYPTO_RA_JUMP_BPS": "10", "PMUS_CRYPTO_RA_REQUIRE_INDEX": "1",
    "PMUS_CRYPTO_DEPTH_TICKS": "0", "PMUS_CRYPTO_MAX_MARKETS": "3", "PMUS_CRYPTO_MARKET_DAYS": "3",
    "PMUS_CRYPTO_MAX_OPEN_ORDERS": "2", "PMUS_CRYPTO_PER_MARKET_USD": "12", "PMUS_CRYPTO_TOTAL_USD": "12",
    "PMUS_CRYPTO_TAPE": "0", "PMUS_COMBINED_MAX_EXPOSURE_USD": "100",
    # harness-only stand-ins for the account's caps so a 10-contract clip is admissible HERE (not a proposal)
    "PMUS_RN1_RESIDUAL_CAP_USD": "7", "PMUS_RN1_PER_MARKET_USD": "12", "PMUS_RN1_TOTAL_SPEND_USD": "60",
    "PMUS_RN1_TOTAL_UNMATCHED_USD": "10",
})
sys.path.insert(0, REPO)
os.makedirs(OUT + "/state", exist_ok=True)
from decimal import Decimal as D
from src import pmus_sports_two_sided as M
from src import pmus_crypto_rewards as CR
from src import pmus_rn1_replica as RN1
assert CR.ON and CR.RA_ON and CR.arm_state(time.time())["armed"] is False
G = "https://gateway.polymarket.us"
logf = open(OUT + "/lane_log.jsonl", "a"); rowf = open(OUT + "/stage0.jsonl", "a")


def lane_log(kind, **kw):
    if kind.startswith(("CRYPTO", "crypto", "jump_pause", "place_refused", "market_closed", "released")):
        logf.write(json.dumps({"kind": kind, "t": time.time(), **kw}, default=str) + "\n"); logf.flush()


M.log = lane_log


class Keyless:
    """Public reads only. Every signed call is refused and counted."""
    states = {}
    signed_attempts = 0

    def __init__(self):
        from src import pmus_spring_gateway_candidates as gw
        from src import pmus_q1_executor_v4 as q1
        self.gw, self.q1 = gw, q1

    def gget(self, path):
        r = urllib.request.Request(G + path, headers={"User-Agent": "research-client/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(r, timeout=15) as f:
            return json.load(f)

    def spec(self, slug):
        m = (self.gget("/v1/market/slug/" + slug) or {}).get("market") or {}
        if not (m.get("active") is True and m.get("closed") is False and m.get("archived") is False):
            return None
        return {"tick": D(str(m.get("orderPriceMinTickSize") or "0.01")), "min_qty": D(str(m.get("minimumTradeQty") or "1"))}
    _spec_fetch = spec

    def _signed(self, *a, **k):
        Keyless.signed_attempts += 1
        raise RuntimeError("keyless harness: signed venue call refused")
    place = status = cancel = open_orders = _signed

    def account(self):
        return {"positions": {}, "open_orders": []}

    def live_sports(self):
        return []


v = Keyless()
e = M.Engine(v, M.Book(__import__("pathlib").Path(OUT + "/state/book.json")))
e.account_risk = lambda fresh=False: {"ok": True, "lane_cap_usd": "1000", "loss_room_usd": "1000"}
e.crypto_account_view = v.account
M.ACCOUNT_RISK_ON = True
last_sel = 0.0
while time.time() < STOP:
    t0 = time.time()
    e._crypto_meter = {"realized_net_usd": "0", "unconfirmed": [], "positions_checked": True}
    e._crypto_meter_at = time.monotonic()
    try:
        if t0 - last_sel >= 60:
            last_sel = t0
            e.select_crypto(v.account())
        feed = e._crypto_feed(); fst = feed.stats()
        for slug in [s for s in e.active() if CR.is_crypto(s)]:
            mk = e.b.d["markets"][slug]
            p0 = time.perf_counter()
            err = None
            try:
                e.step_market(slug)
            except Exception as exc:                                  # noqa: BLE001
                err = "%s:%s" % (type(exc).__name__, str(exc)[:160])
            ms = (time.perf_counter() - p0) * 1000
            book, age = feed.book(slug)
            row = {"t": t0, "slug": slug, "step_ms": round(ms, 2), "err": err, "book_age_s": None if age == float("inf") else round(age, 1),
                   "index_age_s": (fst.get("index_age_s") or {}).get(CR.asset_of(slug) or ""), "feed_errors": fst.get("errors"),
                   "focus": (e._crypto_state().get("ra_focus") or {}).get("slug"), "et_day": CR.ra_day_key(t0),
                   "block": e.crypto_block(slug, mk, t0), "done": bool(mk.get("done")),
                   "decision": json.loads(mk["crypto_logged"]) if str(mk.get("crypto_logged") or "").startswith("{") else mk.get("crypto_logged"),
                   "signed_attempts": Keyless.signed_attempts, "live_orders": sum(1 for o in mk["orders"].values() if o.get("open"))}
            if book is not None and mk.get("reward"):
                try:
                    spec, _ = feed.spec(slug)
                    q = CR.ra_quotes(book_md=book, program=mk["reward"], tick=spec["tick"], pos={"YES": 0, "NO": 0},
                                     cost={"YES": 0, "NO": 0}, c={**(e._crypto_quote_cfg() or {}), "ignore_net": True})
                    both = bool(q.get("YES") and q.get("NO"))
                    td = e._crypto_top_depth(slug)
                    gate_ok = bool(td and td["bid_qty"] >= 10 and td["ask_qty"] >= 10)
                    m = q.get("model") or {}
                    row.update(qual_no_gate=both, qual_gate=both and gate_ok, share=float(m.get("share") or 0) if both else 0.0,
                               book_pays=bool(CR.assess(book, mk["reward"], spec["tick"], ())["pays"]),
                               quote={s: [str(q[s]["px"]), str(q[s]["qty"])] for s in ("YES", "NO") if q.get(s)},
                               why={s: q.get("why_" + s) for s in ("YES", "NO") if not q.get(s)}, depth_ticks=q.get("depth_ticks"),
                               touch={k: str(x) for k, x in (td or {}).items()})
                except Exception as exc:                              # noqa: BLE001
                    row["metric_err"] = "%s:%s" % (type(exc).__name__, str(exc)[:120])
            rowf.write(json.dumps(row, default=str) + "\n")
        rowf.flush()
    except Exception as exc:                                          # noqa: BLE001
        rowf.write(json.dumps({"t": t0, "loop_err": "%s:%s" % (type(exc).__name__, str(exc)[:200])}) + "\n"); rowf.flush()
    time.sleep(max(1.0, 5.0 - (time.time() - t0)))
