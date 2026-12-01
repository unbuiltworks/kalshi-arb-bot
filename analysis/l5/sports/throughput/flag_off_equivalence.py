"""Flag-off / crypto-off equivalence harness for the sports controller.

The same scripted trading-first scenario (selection rounds, fills, pairs,
one-tick reactive moves, a submission-lock interval, a volatility pause,
releases, reselections, rotation) is run from the ROOT OF A TREE (cwd) with
every PMUS_* variable removed from the environment; it writes the
normalised log and the saved book to $AB_OUT and prints a digest. Run it in
two trees and compare the files byte for byte:

    git archive <base> src tests | tar -x -C /tmp/base
    (cd /tmp/base && AB_OUT=/tmp/a.txt AB_SLOTS=4 AB_PD=1 AB_ROT=1 \
        python3 <this file>)
    (cd <tree>    && AB_OUT=/tmp/b.txt AB_SLOTS=4 AB_PD=1 AB_ROT=1 \
        python3 <this file>)
    cmp /tmp/a.txt /tmp/b.txt

AB_SLOTS (MAX_MARKETS), AB_PD=1 (pause-depth), AB_PS=1 (pause-side),
AB_ROT=1 (slot rotation at its defaults, pace 3/min) or 2 (rotation with
short timers so it fires inside the scenario), AB_ROUNDS (default 40),
AB_REPORT=1 (heartbeats), AB_SAFETY=1 (safety checks),
AB_PILOT=<usd> (campaign loss stop in force, counting resting bids),
AB_EXACT0=1 (PMUS_RN1_LOSS_STOP_EXACT off where the tree has it),
AB_WAL0=1 (PMUS_TWO_SIDED_RESERVATION_WAL off where the tree has it),
AB_STRIP_CRYPTO_HB=1 (drop the additive `"crypto":{"on":false}` heartbeat
key before comparing against a tree that predates the crypto lane).
29 Nov 2026: c173371c9 against the integrated sports + crypto tree --
identical in all of 4/2 slots x {proposed, rotation firing, safety, base};
the heartbeat differs only by that one key. Theoretical scenario: no venue,
no orders, no money."""
import hashlib, io, json, os, re, sys, tempfile, contextlib, itertools
from decimal import Decimal as D
sys.path.insert(0, os.getcwd())
for _k in [k for k in os.environ if k.startswith(("PMUS_", "RAILWAY_GIT"))]: os.environ.pop(_k)
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from src import pmus_sports_phase as PH
from tests.test_pmus_sports_two_sided import FakeVenue

class Clock:
    def __init__(self): self.t = 1_800_000_000.0
    def time(self): self.t += 0.001; return self.t
    def monotonic(self): self.t += 0.001; return self.t - 1_700_000_000.0
    def sleep(self, s): self.t += s
    def __getattr__(self, n):
        import time as _t; return getattr(_t, n)
CL = Clock(); M.time = CL

class G:
    require = True; max_age = 20.0
    def __init__(self, mids):
        self.mids = dict(mids); self.stats = {"blocked": 0, "ok": 0, "no_intl": 0}
        g = self
        class Intl:
            def fresh(self, tok, age):
                m = g.mids.get(tok)
                if m is None: return None
                m = D(str(m)); return {"bid": m - D("0.005"), "ask": m + D("0.005"), "t": 0}
        self.intl = Intl()
    def token(self, slug): return slug
    def prefetch(self, slugs): pass
    def track(self, slugs): self.tracked = list(slugs)
    def verdict(self, slug, prices, tick): return {"ok": True, "why": "x"}
    def status(self): return {}

MK = ["aec-cfb-%s-%s-2026-11-29" % (a, b) for a, b in (("aaa","bbb"),("ccc","ddd"),("eee","fff"),("ggg","hhh"),("iii","jjj"),("kkk","lll"))]
os.environ[M.ENABLED_ENV] = "YES"
for k in (M.SUBMISSION_LOCK_ENV,): os.environ.pop(k, None)
M.TOTAL_CAP = D("200"); M.SLATE = "both"; M.RN1_FAIR_STABLE_S = 0.0
R.ON = True; R.EDGE_GATE = False
R.QTY = D("2"); R.PAIR_CAP = D("0.97"); R.PER_MARKET_USD = D("12"); R.RESIDUAL_CAP_USD = D("5")
R.TOTAL_SPEND_USD = D("60"); R.TOTAL_UNMATCHED_USD = D("20")
M.RN1_PREGAME_QTY = D("2"); M.RN1_LIVE_QTY = D("2")
M.RN1_TRADING_FIRST = True; M.RN1_TF_SELECT = "only"; M.RN1_TF_EDGE_USD = D("0.02")
M.RN1_TF_HEDGE_GIVE_USD = D("0.01"); M.RN1_TF_WEAKEN_USD = D("0.02"); M.RN1_RESELECT = True
M.MAX_MARKETS = int(os.getenv("AB_SLOTS", "4")); M.MAX_TRACKED = 2 * M.MAX_MARKETS
M.RN1_PAUSE_DEPTH = os.getenv("AB_PD") == "1"
M.RN1_PAUSE_SIDE = os.getenv("AB_PS") == "1"
if os.getenv("AB_ROT") == "1":
    M.RN1_SLOT_ROTATE = True; M.RN1_OPEN_PACE_PER_MIN = 3
if os.getenv("AB_ROT") == "2":
    M.RN1_SLOT_ROTATE = True; M.RN1_SLOT_ROTATE_PERSIST_S = 40.0; M.RN1_SLOT_ROTATE_GAP_S = 60.0; M.RN1_SLOT_ROTATE_MIN_HOLD_S = 60.0; M.RN1_OPEN_PACE_PER_MIN = 3
if os.getenv("AB_GATE") == "1":
    M.FINAL_GATE = True
if os.getenv("AB_EXACT0") == "1" and hasattr(M, "RN1_LOSS_STOP_EXACT"):
    M.RN1_LOSS_STOP_EXACT = False             # the earlier stop arithmetic
if os.getenv("AB_WAL0") == "1" and hasattr(M, "RESERVATION_WAL"):
    M.RESERVATION_WAL = False                 # the earlier order of writes
if os.getenv("AB_PILOT"):
    M.PILOT_LOSS_USD = D(os.environ["AB_PILOT"])   # campaign stop in force
NR = int(os.getenv("AB_ROUNDS", "40"))
buf = io.StringIO()
with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(buf):
    v = FakeVenue(); v.states = {}
    v.books = {s: (D("0.48"), D("0.50")) for s in MK}
    v.bbo = lambda slug: {"bid": v.books[slug][0], "ask": v.books[slug][1]} if slug in v.books else None
    e = M.Engine(v, M.Book(__import__("pathlib").Path(td) / "s.json"))
    e.guard = G({s: "0.53" for s in MK}); e.since = None
    if os.getenv("AB_PILOT"):
        e._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0", "unconfirmed": []}
        e._pilot_at = CL.monotonic() + 10 ** 6
    e.slate_targets = lambda: [{"slug": s, "market_meta": {"bestBidQuote": str(b), "bestAskQuote": str(a)}} for s, (b, a) in v.books.items()]
    e.reward_programs = lambda slugs: {}
    def steps():
        for s in list(e.active()):
            e.step_market(s)
    def fill(n=1):
        k = 0
        for oid, o in v.orders.items():
            if o["open"] and k < n:
                o.update(filled=o["qty"], open=False); k += 1
    for rnd in range(NR):
        e.select(v.account()); steps()
        if rnd % 5 == 1: fill(1)
        if rnd % 7 == 3:
            s_ = MK[rnd % len(MK)]; b, a = v.books[s_]
            v.books[s_] = (b - D("0.01"), a - D("0.01")) if rnd % 2 else (b + D("0.01"), a + D("0.01"))
        if rnd % 40 == 12:
            e.guard.mids[MK[4]] = "0.62"; e.guard.mids[MK[0]] = "0.49"
        if rnd % 40 == 18:
            os.environ[M.SUBMISSION_LOCK_ENV] = "1"
        if rnd % 40 == 21:
            os.environ.pop(M.SUBMISSION_LOCK_ENV, None)
        if rnd % 40 == 25:
            PH_pause = PH.pause_until
            PH.pause_until = lambda *a, **k: CL.t + 60.0
        if rnd % 40 == 30:
            PH.pause_until = PH_pause
        if rnd % 40 in (9, 27):
            for s_ in list(e.active()):
                prev = {"bid": v.books[s_][0], "ask": v.books[s_][1]}
                v.books[s_] = (prev["bid"] - D("0.01"), prev["ask"] - D("0.01"))
                e.react(s_, [(prev, {"bid": v.books[s_][0], "ask": v.books[s_][1]}, CL.monotonic())])
        if os.getenv("AB_REPORT") and rnd % 10 == 9: e.report()
        if os.getenv("AB_SAFETY") and rnd % 6 == 5: e.safety_check(v.account()) if hasattr(e, "safety_check") else None
        CL.t += 20
    book = re.sub(r'"t": "20[^"]*"', '"t": "-"', json.dumps(e.b.d, sort_keys=True, default=str))
out = buf.getvalue()
norm = re.sub(r'"t":"[^"]*",?', '', out)
ISO = r'20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)?'
norm = re.sub(ISO, 'TS', norm); book = re.sub(ISO, 'TS', book)
# the book's day counters carry the wall-clock UTC date ("day": {"date":
# ...}); without this a baseline written yesterday differs from today's
DAY = r'("date": ?)"20\d\d-\d\d-\d\d"'
norm = re.sub(DAY, r'\1"DATE"', norm); book = re.sub(DAY, r'\1"DATE"', book)
if os.getenv("AB_STRIP_CRYPTO_HB"): norm = norm.replace('"crypto":{"on":false},', '')
print(len(out.splitlines()), "log lines;", len(v.orders), "orders;",
      "log", hashlib.sha256(norm.encode()).hexdigest()[:16],
      "book", hashlib.sha256(book.encode()).hexdigest()[:16])
open(os.environ["AB_OUT"], "w").write(norm + "\n#BOOK\n" + book)
