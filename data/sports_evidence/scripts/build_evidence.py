"""Build data/sports_evidence from locally fetched Railway log pages and local tapes.

Inputs (not committed; paths given by env/args):
  RAW   dir of Railway pages: <cid>.jsonl.gz and <cid>_post.jsonl.gz, lines {"ts","m"}
  SCR   scratchpad holding local tapes/exports (tonight/, nflchk/tape/, rec/, raw3/, acq/,
        profcamp/, reward_rows_union.json, settle_c.json)
  REPO  git repo (for committed caches on origin/research/l5-taker-completion)
  SALT  file with the random salt (never committed)
Output: OUT (= data/sports_evidence)
"""
import csv, glob, gzip, hashlib, io, json, os, re, subprocess, sys, statistics
from collections import defaultdict, Counter
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sanitize import Sanitizer

RAW = os.environ["RAW"]; SCR = os.environ["SCR"]; REPO = os.environ["REPO"]
OUT = os.environ["OUT"]; SALT = open(os.environ["SALT"]).read().strip()
TAKER_BRANCH = "origin/research/l5-taker-completion"
S = Sanitizer(SALT)

CAMPS = [  # id, dir, campaign start, campaign end, fetch start, fetch end, source, label
    ("c02", "c02_20261122T0125-0132", "2026-11-22T01:25", "2026-11-22T01:32", "2026-11-22T00:55", "2026-11-22T02:00", "railway", "RN1 replica 5-contract, profitable (+$0.35)"),
    ("c04", "c04_20261122T2135-2241", "2026-11-22T21:35", "2026-11-22T22:41", "2026-11-22T21:05", "2026-11-22T23:10", "railway", "RN1 2-contract NFL+NBA, profitable (+$0.54)"),
    ("c05", "c05_20261123T1715-1907", "2026-11-23T17:15", "2026-11-23T19:07", "2026-11-23T16:45", "2026-11-23T19:35", "railway", "RN1 wide slate, 3 ATP in-play, profitable (+$0.33)"),
    ("c06", "c06_20261124T0120-0220", "2026-11-24T01:20", "2026-11-24T02:20", "2026-11-24T00:50", "2026-11-24T02:50", "railway", "RN1 1-contract ATP, profitable (+$0.03)"),
    ("c07", "c07_20261124T1700-20261127T2353", "2026-11-24T17:00", "2026-11-27T23:53", "2026-11-24T16:30", "2026-11-27T23:59", "of_json", "reward-net ranking ladders (B/C/D-26Nov), loss (-$12.42); ORDER/FILL only"),
    ("c08", "c08_20261128T0025-0515", "2026-11-28T00:25", "2026-11-28T05:15", "2026-11-27T23:55", "2026-11-28T05:45", "raw3+extract", "reward economics v2 (85), loss (-$1.52); partial"),
    ("c09", "c09_20261128T1615-1915", "2026-11-28T16:15", "2026-11-28T19:15", "2026-11-28T15:45", "2026-11-28T19:45", "railway", "trading-first (87), CFB, profitable (+$0.235)"),
    ("c10", "c10_20261128T2215-20261129T0315", "2026-11-28T22:15", "2026-11-29T03:15", "2026-11-28T21:45", "2026-11-29T03:45", "railway", "trading-first + eviction fix (89), CFB, profitable (+$0.25)"),
    ("c11", "c11_20261129T0528-0730", "2026-11-29T05:28", "2026-11-29T07:30", "2026-11-29T04:58", "2026-11-29T08:00", "railway", "trading-first 4 slots (Window A), profitable (+$0.12)"),
    ("c12", "c12_20261129T1745-20261130T0055", "2026-11-29T17:45", "2026-11-30T00:55", "2026-11-29T17:15", "2026-11-30T01:25", "railway", "S1-S3 NFL/NHL, marginal (~+$0.095)"),
    ("c13", "c13_20261130T0055-1550", "2026-11-30T00:55", "2026-11-30T15:50", "2026-11-30T00:25", "2026-11-30T16:00", "acq_export", "adaptive/retain/reward-led, loss (-$0.15); partial local export"),
    ("c14", "c14_20261130T1630-2023", "2026-11-30T16:30", "2026-11-30T20:23", "2026-11-30T16:00", "2026-11-30T20:53", "railway", "Configuration D best-bid ladder, loss (-$7.15)"),
]
EXCLUDED_KINDS = ["heartbeat", "COMBO_*", "CRYPTO_*/crypto_* and crypto slugs", "MANUAL_ORDER_IDS", "MANUAL_FILL_STUDY",
                  "XV_PAPER_*", "registry_read", "reward_discovery", "place_refused_submission_lock", "ws_error_frame",
                  "LIVE_FAIR with why=live_fair_no_fresh_source (c12 from ~17:36Z on, c14)", "L5_LIVE_HB (other service)"]


def iso(t):
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    t = str(t).replace("+00:00", "Z")
    if not t.endswith("Z"):
        t += "Z"
    return t


def key_ts(t):
    return iso(t)[:26]


def P(t):
    return datetime.fromisoformat(iso(t)[:26].rstrip("Z")).replace(tzinfo=timezone.utc)


def in_win(t, a, b):
    k = iso(t)[:16]
    return a <= k <= b


def sport_of(slug):
    p = (slug or "").split("-")
    return p[1] if len(p) > 1 else ""


def gz_lines(p):
    with gzip.open(p, "rt") as f:
        for l in f:
            if l.strip():
                yield json.loads(l)


def git_show(path, branch=TAKER_BRANCH):
    return subprocess.run(["git", "-C", REPO, "show", f"{branch}:{path}"], capture_output=True, check=True).stdout


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


MANIFEST = []


def manifest(path, rows, tmin, tmax, source, campaign):
    MANIFEST.append({"path": os.path.relpath(path, OUT), "sha256": sha256(path), "bytes": os.path.getsize(path),
                     "rows": rows, "t_min": tmin, "t_max": tmax, "source": source, "campaign": campaign})


def write_jsonl_gz(path, recs, source, campaign, tkey="ts_log"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ts = []
    with gzip.open(path, "wt", compresslevel=9) as f:
        for r in recs:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
            if r.get(tkey):
                ts.append(r[tkey])
    manifest(path, len(recs), min(ts) if ts else None, max(ts) if ts else None, source, campaign)


def write_csv(path, rows, cols, source, campaign, tkey=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    ts = [r[tkey] for r in rows if tkey and r.get(tkey)]
    manifest(path, len(rows), min(ts) if ts else None, max(ts) if ts else None, source, campaign)


# ---------------------------------------------------------------- settlement sources
settle = {}  # slug -> (yes_px, source)
for slug, px in json.loads(git_show("analysis/l5/sports/taker_completion/settle_cache.json")).items():
    if px is not None:
        settle[slug] = (str(px), "settle_cache.json (branch research/l5-taker-completion) (public venue/gamma)")
for slug, px in json.load(open(os.path.join(SCR, "profcamp/settle.json"))).items():
    if px is not None and slug not in settle:
        settle[slug] = (str(px), "profcamp settle.json (public venue final price)")
try:
    for slug, d in json.load(open(os.path.join(SCR, "settle_c.json"))).items():
        op = json.loads(d.get("outcomePrices") or "null") if isinstance(d, dict) else None
        if op and slug not in settle:
            settle[slug] = (str(op[0]), "settle_c.json gamma outcomePrices[0] (orientation unverified)")
except Exception:
    pass

# ---------------------------------------------------------------- account-level latest rows
latest = [S.line(r["ts"], r["m"]) for r in gz_lines(os.path.join(RAW, "latest_post.jsonl.gz"))]
latest = [r for r in latest if r]
latest.sort(key=lambda r: r["ts_log"])
acct_dir = os.path.join(OUT, "account")
venue_realized = {}
audit = [r for r in latest if r["kind"] == "ACCOUNT_AUDIT"]
if audit:
    a = audit[-1]
    venue_realized = a.get("realized_by_market") or {}
    write_jsonl_gz(os.path.join(acct_dir, "account_audit_latest.jsonl.gz"), [a], "Railway ACCOUNT_AUDIT (latest, 1 Dec)", "all")
ledger = [r for r in latest if r["kind"] in ("REWARD_LEDGER", "REWARD_LEDGER_RANK")]
write_jsonl_gz(os.path.join(acct_dir, "reward_ledger_1dec.jsonl.gz"), ledger, "Railway REWARD_LEDGER/_RANK 1 Dec", "all")
pil = [r for r in latest if r["kind"] == "PILOT_PNL"]

# reward rows: union of REWARD_CHECK rows seen in any fetched line + reward_rows_union.json
reward_rows = {}


def add_reward(row, src, seen):
    k = (row.get("marketSlug"), row.get("date"), row.get("programType"), str(row.get("reward")))
    prev = reward_rows.get(k)
    if prev is None or (seen or "") >= (prev.get("seen") or ""):
        reward_rows[k] = {"marketSlug": row.get("marketSlug"), "sport": sport_of(row.get("marketSlug")), "date": row.get("date"),
                          "reward_usd": row.get("reward"), "status": row.get("status"), "programType": row.get("programType"),
                          "seen": seen, "source": src}


for row in json.load(open(os.path.join(SCR, "reward_rows_union.json"))):
    add_reward(row, "reward_rows_union.json (REWARD_CHECK union, 27 Nov)", row.get("seen"))
reward_checks = []
for p in sorted(glob.glob(os.path.join(RAW, "*.jsonl.gz"))):
    for r in gz_lines(p):
        if '"kind":"REWARD_CHECK"' in r["m"]:
            s = S.line(r["ts"], r["m"])
            if s:
                reward_checks.append(s)
reward_checks.sort(key=lambda r: r["ts_log"])
for rc in reward_checks:
    for row in (rc.get("rows_brief") or []) + (rc.get("sample_ours") or []):
        add_reward(row, "Railway REWARD_CHECK rows_brief/sample_ours", rc["ts_log"][:19])
rw = sorted(reward_rows.values(), key=lambda r: (r["date"] or "", r["marketSlug"] or ""))
RW_COLS = ["marketSlug", "sport", "date", "reward_usd", "status", "programType", "seen", "source"]
write_csv(os.path.join(acct_dir, "reward_rows.csv"), rw, RW_COLS, "REWARD_CHECK rows (PAID/PENDING/SKIPPED), venue /v1/incentives/earnings", "all")
rc_summary = [{"ts_log": r["ts_log"], "credited_usd": r.get("credited_usd"), "accrued_not_credited_usd": r.get("accrued_not_credited_usd"),
               "by_status": r.get("by_status"), "rows": r.get("rows"), "rows_on_our_markets": r.get("rows_on_our_markets")} for r in reward_checks]
write_jsonl_gz(os.path.join(acct_dir, "reward_check_summaries.jsonl.gz"), rc_summary, "Railway REWARD_CHECK headline totals", "all")

# ---------------------------------------------------------------- per-campaign events
of_json = json.loads(git_show("analysis/l5/sports/reward_economics_20261127/orders_fills_22_27nov.json", "origin/dev/l5-coherent"))  # same bytes as profcamp/of.json
extract = json.loads(git_show("analysis/l5/sports/taker_completion/railway_extract_20261201.json"))
manual_settle = json.load(open(os.path.join(RAW, "manual_settlement_seen.json")))


def campaign_events(c):
    cid, d, cs, ce, fs, fe, src, lab = c
    recs = {}

    def add(ts, m, srcname):
        s = S.line(ts, m)
        if not s:
            return
        s["_source"] = srcname
        k = (key_ts(ts), hashlib.md5(m.encode()).hexdigest())
        recs[k] = s

    if src == "railway":
        for name in (cid, cid + "_post"):
            p = os.path.join(RAW, name + ".jsonl.gz")
            if os.path.exists(p):
                for r in gz_lines(p):
                    add(r["ts"], r["m"], "railway:get-logs" + (":post_window" if name.endswith("_post") else ""))
    elif src == "acq_export":
        for dct in gz_lines(os.path.join(SCR, "acq/ev.jsonl.gz")):
            if in_win(dct.get("t"), fs, fe):
                add(dct["t"], "PMUS_TWO_SIDED " + json.dumps(dct, separators=(",", ":")), "local:acq/ev.jsonl.gz (partial production export 30 Nov)")
    elif src == "raw3+extract":
        for l in open(os.path.join(SCR, "raw3/events.jsonl")):
            r = json.loads(l)
            if in_win(r["ts"], fs, fe):
                add(r["ts"], r["m"], "local:raw3/events.jsonl (production export 28 Nov 00:16-03:15Z)")
        for row in extract["fills"]:
            t, slug, side, px, qty, oid, phase, late = row
            if in_win(t, fs, fe):
                dct = {"kind": "FILL", "t": t + "+00:00", "slug": slug, "side": side, "px": px, "qty": qty, "order_id": oid, "phase": phase, "seen_late_s": late}
                add(t + "Z", "PMUS_TWO_SIDED " + json.dumps(dct), "committed:railway_extract_20261201.json (branch " + TAKER_BRANCH + ")")
    elif src == "of_json":
        for kind, rows in (("ORDER", of_json["orders"]), ("FILL", of_json["fills"])):
            for dct in rows:
                if in_win(dct["t"], fs, fe):
                    dct = dict(dct, kind=kind)
                    add(dct["t"], "PMUS_TWO_SIDED " + json.dumps(dct), "committed:orders_fills_22_27nov.json (ORDER/FILL only)")
    if src != "raw3+extract":
        have = set()
        for v in recs.values():
            if v["kind"] == "FILL":
                have.add((v.get("order_id"), iso(v.get("t") or v["ts_log"])[:19]))
        for row in extract["fills"]:
            t, slug, side, px, qty, oid, phase, late = row
            if in_win(t, fs, fe) and (S.h(oid), iso(t)[:19]) not in have:
                dct = {"kind": "FILL", "t": t + "+00:00", "slug": slug, "side": side, "px": px, "qty": qty, "order_id": oid, "phase": phase, "seen_late_s": late}
                add(t + "Z", "PMUS_TWO_SIDED " + json.dumps(dct), "committed:railway_extract_20261201.json (branch " + TAKER_BRANCH + ")")
    for m in manual_settle:
        if in_win(m["t"], fs, (P(fe) + timedelta(hours=14)).strftime("%Y-%m-%dT%H:%M")):
            if cid in ("c06", "c09"):
                add(m["t"], "PMUS_TWO_SIDED " + json.dumps({k: v for k, v in m.items() if k != "note"}), "railway:post_window (transcribed from an inline result)")
    out = sorted(recs.values(), key=lambda r: r["ts_log"])
    return out


def h_strings(x, acc):
    if isinstance(x, dict):
        for v in x.values():
            h_strings(v, acc)
    elif isinstance(x, list):
        for v in x:
            h_strings(v, acc)
    elif isinstance(x, str) and x.startswith("h_") and len(x) == 18:
        acc.add(x)


CLOSE_HINT = re.compile(r"(?i)cancel|closed|close|expire|reject|refus|pull|evict|release|replace|reprice")
summary = []
all_market_rows = []
for c in CAMPS:
    cid, d, cs, ce, fs, fe, src, lab = c
    cdir = os.path.join(OUT, "campaigns", d)
    ev = campaign_events(c)
    if not ev:
        summary.append({"campaign": cid, "dir": d, "events": 0})
        continue
    write_jsonl_gz(os.path.join(cdir, "events.jsonl.gz"), ev, src, cid)
    kinds = Counter(r["kind"] for r in ev)
    # ---- orders
    orders = {}
    previews = [r for r in ev if r["kind"] == "MICRO_PREVIEW"]
    for r in ev:
        if r["kind"] == "ORDER" and r.get("order_id"):
            oid = r["order_id"]
            if oid in orders:
                continue
            post_only = None
            for pv in previews:
                if pv.get("slug") == r.get("slug") and pv.get("side") == r.get("side") and str(pv.get("qty")) == str(r.get("qty")) \
                        and abs((P(pv["ts_log"]) - P(r["ts_log"])).total_seconds()) < 10:
                    post_only = pv.get("post_only")
            stage = r.get("stage") or ""
            mt = "taker" if "taker" in stage else ("maker_post_only" if post_only else ("maker_assumed" if post_only is None else "taker_or_crossing"))
            orders[oid] = {"t": r.get("t") or r["ts_log"], "slug": r.get("slug"), "sport": sport_of(r.get("slug")), "side": r.get("side"),
                           "px": r.get("px"), "qty": r.get("qty"), "stage": stage, "phase": r.get("phase"), "lane": r.get("lane"),
                           "ticks_behind_best_bid": r.get("ticks_behind_best_bid"), "post_only": post_only, "maker_taker": mt,
                           "order_hash": oid, "filled_qty": 0.0, "n_fills": 0, "first_fill_t": None, "first_other_ref_kind": None,
                           "first_other_ref_t": None, "source": r["_source"]}
    refs = defaultdict(list)
    for r in ev:
        if r["kind"] in ("ORDER", "FILL", "FILL_MARKOUT", "MICRO_PREVIEW"):
            continue
        acc = set(); h_strings(r, acc)
        for hsh in acc:
            refs[hsh].append((r["ts_log"], r["kind"]))
    # ---- fills
    markouts = {}
    for r in ev:
        if r["kind"] == "FILL_MARKOUT" and r.get("order_id"):
            markouts.setdefault((r["order_id"], str(r.get("qty")), str(r.get("px"))), r)
    fills, seenf = [], set()
    for r in ev:
        if r["kind"] != "FILL":
            continue
        k = (r.get("order_id"), iso(r.get("t") or r["ts_log"])[:19], str(r.get("qty")))
        if k in seenf:
            continue
        seenf.add(k)
        o = orders.get(r.get("order_id"), {})
        mk = markouts.get((r.get("order_id"), str(r.get("qty")), str(r.get("px")))) or {}
        pos = r.get("pos") or {}
        side = r.get("side")
        try:
            after = float(pos.get(side)) if pos.get(side) is not None else None
            before = after - float(r.get("qty")) if after is not None else None
        except Exception:
            after = before = None
        bb = mk.get("book_before") or {}
        h = mk.get("h") or {}
        row = {"t": iso(r.get("t") or r["ts_log"]), "slug": r.get("slug"), "sport": sport_of(r.get("slug")), "side": side, "px": r.get("px"),
               "qty": r.get("qty"), "stage": o.get("stage"), "role": mk.get("role"), "maker_taker": o.get("maker_taker", "unknown_no_order_line"),
               "order_hash": r.get("order_id"), "order_px": o.get("px"), "order_qty": o.get("qty"), "order_t": o.get("t"),
               "ticks_behind_best_bid": o.get("ticks_behind_best_bid"), "phase": r.get("phase"),
               "pos_yes_after": pos.get("YES"), "pos_no_after": pos.get("NO"), "side_inv_before": before, "side_inv_after": after,
               "unpaired_before": mk.get("unpaired_before"), "seen_late_s": r.get("seen_late_s"),
               "book_bid_before": bb.get("bid"), "book_ask_before": bb.get("ask"), "book_age_s": bb.get("age_s"), "entry_vs_mid": bb.get("entry_vs_mid"),
               "fair_before": mk.get("fair_before"),
               "markout_5s": (h.get("5") or {}).get("markout"), "markout_30s": (h.get("30") or {}).get("markout"),
               "markout_120s": (h.get("120") or {}).get("markout"), "markout_300s": (h.get("300") or {}).get("markout"),
               "in_campaign_window": in_win(r.get("t") or r["ts_log"], cs, ce), "label": "venue-reported fill (not realized until settlement)",
               "source": r["_source"]}
        fills.append(row)
        if o:
            try:
                o["filled_qty"] += float(r.get("qty") or 0)
            except Exception:
                pass
            o["n_fills"] += 1
            o["first_fill_t"] = o["first_fill_t"] or row["t"]
    for oid, o in orders.items():
        rr = sorted(refs.get(oid, []))
        if rr:
            o["first_other_ref_t"], o["first_other_ref_kind"] = rr[0]
            closes = [x for x in rr if CLOSE_HINT.search(x[1])]
            o["close_kind"] = closes[0][1] if closes else None
            o["close_t"] = closes[0][0] if closes else None
        if o["first_fill_t"]:
            o["time_to_first_fill_s"] = round((P(o["first_fill_t"]) - P(o["t"])).total_seconds(), 3)
        o["in_campaign_window"] = in_win(o["t"], cs, ce)
    FCOLS = ["t", "slug", "sport", "side", "px", "qty", "stage", "role", "maker_taker", "order_hash", "order_px", "order_qty", "order_t",
             "ticks_behind_best_bid", "phase", "pos_yes_after", "pos_no_after", "side_inv_before", "side_inv_after", "unpaired_before",
             "seen_late_s", "book_bid_before", "book_ask_before", "book_age_s", "entry_vs_mid", "fair_before", "markout_5s", "markout_30s",
             "markout_120s", "markout_300s", "in_campaign_window", "label", "source"]
    write_csv(os.path.join(cdir, "fills.csv"), sorted(fills, key=lambda x: x["t"]), FCOLS, src, cid, "t")
    OCOLS = ["t", "slug", "sport", "side", "px", "qty", "stage", "phase", "lane", "ticks_behind_best_bid", "post_only", "maker_taker",
             "order_hash", "filled_qty", "n_fills", "first_fill_t", "time_to_first_fill_s", "close_kind", "close_t",
             "first_other_ref_kind", "first_other_ref_t", "in_campaign_window", "source"]
    olist = sorted(orders.values(), key=lambda x: iso(x["t"]))
    for o in olist:
        o["t"] = iso(o["t"])
    write_csv(os.path.join(cdir, "orders.csv"), olist, OCOLS, src, cid, "t")
    # ---- markets
    pilots = [r for r in ev if r["kind"] == "PILOT_PNL" and isinstance(r.get("by_market"), dict)]
    econ = [r for r in ev if r["kind"] == "CAMPAIGN_ECONOMICS"]
    setl = {r.get("slug"): r for r in ev if r["kind"] == "SETTLEMENT_RECORDED"}
    starts = {}
    for r in ev:
        if r.get("slug") and r.get("start") and r["kind"] in ("SHARP_SHADOW", "SELECTED", "RN1_QUOTE"):
            starts.setdefault(r["slug"], r.get("start"))
    slugs = set(o["slug"] for o in orders.values()) | set(f["slug"] for f in fills)
    for p in pilots:
        slugs |= set(p["by_market"].keys())
    slugs.discard(None)
    mrows = []
    for slug in sorted(slugs):
        pb = None
        for p in pilots:
            if slug in p["by_market"]:
                pb = (p["ts_log"], p["by_market"][slug])
        ec = None
        for e in econ:
            bm = (e.get("by_market") or {}).get(slug)
            if bm:
                ec = bm
        mo = [o for o in orders.values() if o["slug"] == slug]
        mf = [f for f in fills if f["slug"] == slug]
        sp, ssrc = (None, None)
        if slug in setl:
            sp, ssrc = setl[slug].get("px"), "SETTLEMENT_RECORDED (bot log, venue public final price)"
        elif slug in settle:
            sp, ssrc = settle[slug]
        b = pb[1] if pb else {}
        mrows.append({"campaign": cid, "slug": slug, "sport": sport_of(slug), "game_start": starts.get(slug),
                      "n_orders": len(mo), "n_orders_filled": sum(1 for o in mo if o["n_fills"]), "n_fills": len(mf),
                      "filled_contracts": sum(float(f["qty"] or 0) for f in mf),
                      "pilot_ts": pb[0] if pb else None, "pilot_status": b.get("status"), "yes": b.get("yes"), "no": b.get("no"),
                      "avg_yes": b.get("avg_yes"), "avg_no": b.get("avg_no"), "completed_pairs": b.get("completed_pairs"), "pair_cost": b.get("pair_cost"),
                      "residual_side": b.get("residual_side"), "residual_qty": b.get("residual_qty"), "residual_cost": b.get("residual_cost"),
                      "pilot_realized_net": b.get("realized_net"), "pilot_worst_case_net": b.get("worst_case_net"), "fees_charged": b.get("fees_charged"),
                      "econ_net_realized_usd": (ec or {}).get("net_realized_usd"), "econ_settled_trading_usd": (ec or {}).get("settled_trading_usd"),
                      "econ_rewards_paid_usd": (ec or {}).get("rewards_paid_usd"), "econ_rewards_pending_usd": (ec or {}).get("rewards_pending_usd"),
                      "settle_px_yes": sp, "settle_source": ssrc,
                      "venue_realized_usd_acct_audit_1dec": venue_realized.get(slug),
                      "label": "pilot_* = bot PILOT_PNL (pair cash realized at pairing per bot; residual realizes at settlement); venue_realized = ACCOUNT_AUDIT venue rows (settled/realized)"})
    MCOLS = list(mrows[0].keys()) if mrows else ["campaign", "slug"]
    write_csv(os.path.join(cdir, "markets.csv"), mrows, MCOLS, src, cid)
    all_market_rows += mrows
    # ---- rewards for this campaign's markets
    crw = [r for r in rw if r["marketSlug"] in slugs]
    write_csv(os.path.join(cdir, "rewards.csv"), crw, RW_COLS, "REWARD_CHECK rows filtered to campaign markets", cid)
    # ---- coverage stats
    ts = [P(r["ts_log"]) for r in ev if r.get("_source", "").startswith(("railway:get-logs", "local", "committed"))]
    inwin = sorted(t for t in ts if cs <= t.strftime("%Y-%m-%dT%H:%M") <= ce)
    gaps = [(b - a).total_seconds() for a, b in zip(inwin, inwin[1:])]
    summary.append({"campaign": cid, "dir": d, "label": lab, "source": src, "campaign_window": [cs, ce], "fetch_window": [fs, fe],
                    "events": len(ev), "kinds": dict(kinds.most_common()), "orders": len(orders), "fills": len(fills),
                    "fills_in_window": sum(1 for f in fills if f["in_campaign_window"]), "markets": len(mrows),
                    "settled_markets_with_px": sum(1 for m in mrows if m["settle_px_yes"] is not None),
                    "reward_rows": len(crw), "max_gap_s_in_window": max(gaps) if gaps else None})
    print(cid, len(ev), "orders", len(orders), "fills", len(fills), "markets", len(mrows), "rw", len(crw), "maxgap", max(gaps) if gaps else None)

json.dump(summary, open(os.path.join(OUT, "coverage_summary.json"), "w"), indent=1)
manifest(os.path.join(OUT, "coverage_summary.json"), len(summary), None, None, "derived", "all")
MC = list(all_market_rows[0].keys())
write_csv(os.path.join(OUT, "markets_all_campaigns.csv"), all_market_rows, MC, "derived from campaign markets.csv", "all")


# ---------------------------------------------------------------- books
def us_state_key(r):
    return (r.get("ub"), r.get("ua"), r.get("ubq"), r.get("uaq"))


def book_rows_tonight(slugs, fs, fe):
    out = []
    for fn in ("quotes_a.jsonl", "quotes_b.jsonl"):
        for l in open(os.path.join(SCR, "tonight", fn)):
            r = json.loads(l)
            if r.get("slug") in slugs and in_win(r["t"], fs, fe):
                out.append({"t": iso(r["t"]), "slug": r["slug"], "us_state": r.get("us"), "us_bid": r.get("ub"), "us_bid_qty": r.get("ubq"),
                            "us_ask": r.get("ua"), "us_ask_qty": r.get("uaq"), "us_bid3_qty": r.get("ub3"), "us_ask3_qty": r.get("ua3"),
                            "us_shares_cum": r.get("shares"), "intl_bid": r.get("ib"), "intl_bid_qty": r.get("ibq"), "intl_ask": r.get("ia"),
                            "intl_ask_qty": r.get("iaq"), "src": "tonight/quotes_" + fn[7]})
    return out


def book_rows_tape(slugs, fs, fe):
    out = []
    for p in sorted(glob.glob(os.path.join(SCR, "nflchk/tape/cross_venue_20261128_*.jsonl"))):
        for l in open(p):
            r = json.loads(l)
            if "slug" not in r:
                continue
            s = "aec-" + r["slug"]
            if s in slugs and in_win(r.get("tu") or r.get("ti"), fs, fe):
                out.append({"t": iso(r.get("tu")), "slug": s, "us_state": r.get("us"), "us_bid": r.get("ub"), "us_bid_qty": r.get("ubq"),
                            "us_ask": r.get("ua"), "us_ask_qty": r.get("uaq"), "us_bid3": r.get("ub3"), "us_ask3": r.get("ua3"),
                            "us_shares_cum": r.get("ush"), "t_intl": iso(r["ti"]) if r.get("ti") else None, "intl_bid": r.get("ib"),
                            "intl_bid_qty": r.get("ibq"), "intl_ask": r.get("ia"), "intl_ask_qty": r.get("iaq"), "src": os.path.basename(p)})
    return out


cadence = {}
for c in CAMPS:
    cid, d, cs, ce, fs, fe, src, lab = c
    slugs = set(m["slug"] for m in all_market_rows if m["campaign"] == cid)
    rows = []
    if cid == "c04":
        rows = book_rows_tonight(slugs, fs, fe)
    elif cid in ("c09", "c10"):
        rows = book_rows_tape(slugs, fs, fe)
    if not rows:
        continue
    rows.sort(key=lambda r: (r["t"], r["slug"]))
    write_jsonl_gz(os.path.join(OUT, "campaigns", d, "books.jsonl.gz"), rows, "local public tape (see README)", cid, tkey="t")
    by = defaultdict(list)
    for r in rows:
        by[r["slug"]].append(r)
    samp, chg = [], []
    for s, rs in by.items():
        ts = [P(r["t"]) for r in rs]
        samp += [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
        last, lt = None, None
        for r in rs:
            k = (r["us_bid"], r["us_ask"], r["us_bid_qty"], r["us_ask_qty"])
            if k != last:
                if lt is not None:
                    chg.append((P(r["t"]) - lt).total_seconds())
                last, lt = k, P(r["t"])
    cadence[cid] = {"rows": len(rows), "markets": len(by), "median_sample_interval_s": statistics.median(samp) if samp else None,
                    "median_us_state_change_interval_s": statistics.median(chg) if chg else None}
    print("books", cid, cadence[cid])
json.dump(cadence, open(os.path.join(OUT, "books_cadence.json"), "w"), indent=1)
manifest(os.path.join(OUT, "books_cadence.json"), len(cadence), None, None, "derived", "all")

# ---------------------------------------------------------------- recordings (uncommitted tapes only)
rec = os.path.join(OUT, "recordings")
os.makedirs(rec, exist_ok=True)
p = os.path.join(rec, "tonight_quotes_20261122.jsonl.gz")
n = 0; tmin = tmax = None
with gzip.open(p, "wt", compresslevel=9) as f:
    for fn in ("quotes_a.jsonl", "quotes_b.jsonl"):
        for l in open(os.path.join(SCR, "tonight", fn)):
            r = json.loads(l); r["t_iso"] = iso(r["t"]); r["file"] = fn
            f.write(json.dumps(r, separators=(",", ":")) + "\n"); n += 1
            tmin = min(tmin or r["t_iso"], r["t_iso"]); tmax = max(tmax or r["t_iso"], r["t_iso"])
manifest(p, n, tmin, tmax, "local scratchpad tonight/quotes_[ab].jsonl (T1 sampler, ~3 s frames, 22 Nov NFL/NBA)", "c04 (and 22 Nov slate)")
p = os.path.join(rec, "cross_venue_20261129_1305-1605.jsonl.gz")
n = 0; tmin = tmax = None
with gzip.open(p, "wt", compresslevel=9) as f:
    for fp in sorted(glob.glob(os.path.join(SCR, "rec/cross_venue_20261129_*.jsonl"))):
        for l in open(fp):
            r = json.loads(l); r["file"] = os.path.basename(fp)
            f.write(json.dumps(r, separators=(",", ":")) + "\n"); n += 1
            if r.get("tu"):
                t = iso(r["tu"]); tmin = min(tmin or t, t); tmax = max(tmax or t, t)
manifest(p, n, tmin, tmax, "local scratchpad rec/cross_venue_20261129_*.jsonl (cross-venue sampler, 3 displayed levels)", "none (29 Nov daytime, no campaign)")

json.dump({"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "files": MANIFEST,
           "referenced_not_copied": [
               {"path": "analysis/l5/sports_wallets/cross_venue_20261128_1328_2255_slim.jsonl.gz", "branch": TAKER_BRANCH,
                "commit": subprocess.run(["git", "-C", REPO, "rev-parse", TAKER_BRANCH], capture_output=True, text=True).stdout.strip(),
                "blob": "59aaa6dd43072ee1e9b1eaa7d1f75a5df74ea825", "note": "28 Nov 13:28-22:55Z public tape (slim); c09/c10 books.jsonl.gz are subsets of the raw files behind it"},
               {"path": "analysis/l5/sports_wallets/cross_venue_20261128_1328_2255_depth.jsonl.gz", "branch": TAKER_BRANCH, "blob": "3f50e3128e767766a5613323d7aa2299571aeba9"},
               {"path": "analysis/l5/sports_wallets/cross_venue_20261121_2027_2217.jsonl.gz", "branch": TAKER_BRANCH, "blob": "a7b93781526b8aa09c32d72d570d69604766cf80"},
               {"path": "analysis/l5/sports_wallets/cross_venue_20261121_2218_0015_sizes.jsonl.gz", "branch": TAKER_BRANCH, "blob": "206b289ccb0ffbc1e2ed67ac3b1f03ecefda3c4d"},
               {"path": "analysis/l5/sports/throughput/brain_counterfactual_20261130_tape.jsonl.gz", "branch": TAKER_BRANCH, "note": "bot events 30 Nov 16:32-20:28Z (BEST_BID_QUOTE, ORDER, L5_BRAIN_*); not a public book tape"},
               {"path": "analysis/l5/sports/taker_completion/railway_extract_20261201.json", "branch": TAKER_BRANCH, "note": "FILL rows 27 Nov 21:30Z-1 Dec, FILL_MARKOUT, book_obs; used for c08 fills"},
               {"path": "analysis/l5/sports/taker_completion/settle_cache.json", "branch": TAKER_BRANCH, "note": "71 public settlement prices; used for markets.csv settle_px_yes"},
               {"path": "analysis/l5/sports/reward_economics_20261127/orders_fills_22_27nov.json", "branch": "origin/dev/l5-coherent", "note": "ORDER/FILL 22-27 Nov; used for c07"},
           ]}, open(os.path.join(OUT, "MANIFEST.json"), "w"), indent=1)
print("done", len(MANIFEST), "files")
