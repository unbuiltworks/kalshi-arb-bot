"""OFFLINE: drive the REAL AuthBook._run against a simulated venue on a virtual
clock across six consecutive 5-minute windows. usage: <repo root> <label> [measured|venue_silent]"""
import asyncio, importlib.util, json, os, sys, types, datetime as dt
root = sys.argv[1]; label = sys.argv[2]; scenario = sys.argv[3] if len(sys.argv) > 3 else "measured"
sys.path.insert(0, root)
os.environ.setdefault("PMUS_API_KEY_ID", "dummy"); os.environ.setdefault("PMUS_API_SECRET_KEY", "ZHVtbXk=")
from src import pmus_ws_evidence_recorder as R
R.auth_headers = lambda *a, **k: {}
from src import l5_pmus_auth_book as AB
from src import l5_btc5m_runner as RUN
UTC = dt.timezone.utc
T_BOOT = dt.datetime(2026, 12, 6, 18, 6, 23, tzinfo=UTC).timestamp()
T_END = dt.datetime(2026, 12, 6, 18, 45, 0, tzinfo=UTC).timestamp()   # 1815..1840 = 6 windows
V = {"t": T_BOOT}
LIVE_AFTER = 5.0       # market first serves the socket at open+5s
PREOPEN_SILENT = 184.0 # measured: pre-open subscription silent to +184s
conns = []

class FakeWS:
    def __init__(self):
        self.subs = {}   # slug -> time subscribed on THIS connection
        conns.append(V["t"])
    async def __aenter__(self): V["t"] += 0.5; return self
    async def __aexit__(self, *a): return False
    async def send(self, raw):
        m = json.loads(raw)
        sub = m.get("subscribe")
        if sub and sub.get("subscription_type") == R.SUB_MARKET_DATA:
            for s in sub["market_slugs"]:
                self.subs.setdefault(s, V["t"])
            self.acks = getattr(self, "acks", []) + [{"subscriptionAck": {"request_id": sub["request_id"], "status": "OK"}}]
    async def recv(self):
        await asyncio.sleep(0)
        V["t"] += 0.5
        if getattr(self, "acks", None):
            return json.dumps(self.acks.pop(0))
        now = V["t"]; out = []
        for s, ts in self.subs.items():
            st = AB.slug_start(s)
            if st is None or now < st + LIVE_AFTER or now >= st + 300: continue
            if scenario == "venue_silent": continue
            if ts < st + LIVE_AFTER and now < st + PREOPEN_SILENT: continue  # subscribed before live: silent
            out.append({"marketData": {"marketSlug": s, "state": "MARKET_STATE_OPEN",
                        "bids": [{"px": "0.50", "qty": "10"}], "offers": [{"px": "0.52", "qty": "10"}]}})
        if not out:
            if now > T_END: raise SystemExit
            return json.dumps({"heartbeat": {}})
        return json.dumps(out)

fake = types.ModuleType("websockets"); fake.connect = lambda *a, **k: FakeWS()
sys.modules["websockets"] = fake
kw = dict(slugs_fn=RUN.wanted_5m_slugs, clock=lambda: V["t"])
if "window_s" in AB.AuthBook.__init__.__code__.co_varnames: kw["window_s"] = RUN.WINDOW_S
b = AB.AuthBook(**kw)
samples = {}
orig_ingest = b.ingest
def ingest(msg, now):
    orig_ingest(msg, now)
    ws = int(now // 300) * 300; slug = RUN.slug_for_start(ws)
    snap = b.snapshot(slug)
    if snap and slug not in samples: samples[slug] = round(now - ws, 1)
b.ingest = ingest
try: asyncio.run(b._run())
except SystemExit: pass
res = {}
for i in range(6):
    ws = int(dt.datetime(2026,12,6,18,15,tzinfo=UTC).timestamp()) + 300*i
    s = RUN.slug_for_start(ws)
    rc = sum(1 for c in conns if ws <= c < ws + 300)
    late = sum(1 for c in conns if ws + 300 <= c < ws + 900 and RUN.slug_for_start(int(c//300)*300) != s and False)
    res[s[-5:]] = {"first_book_s": samples.get(s), "reconnects_in_window": rc}
expired = sum(1 for c in conns if any((c - (int(c//300)*300)) > 30 and False for _ in [0]))
print(json.dumps({"code": label, "scenario": scenario, "windows": res, "total_connects": len(conns),
                  "control_frames_kept": len(getattr(b, "control_frames", [])) if hasattr(b, "control_frames") else "NOT_CAPTURED"}))
