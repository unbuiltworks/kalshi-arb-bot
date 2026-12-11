"""Join recorder raw trade prints to our own BTC5m order lifecycle (OFFLINE).

Inputs
  --raw   recorder raw tape files /state/.../raw/pmus_ws_YYYYMMDD_HH.jsonl
          (rows {"kind":"ws","t":<receive ISO>,"msg":<venue frame>});
          for 2026-12-11 the windows 14:00-17:05Z need hours 14,15,16,17.
  --steps STEP tapes: JSON files with Railway log exports ({"deploy":[{message:
          "L5_BTC5M_STEP {...}"}]}) or steps.json lists (fcvtape2/3/4 format).
Output: one row per own order (ids hashed, never printed) with place/terminal
step time, outcome (FILL/CANCEL/OPEN), the first print that could have
filled it (UP BUY at px: print <= px; DOWN BUY at px: UP print >= 1-px),
print volume at/through our level during its life, and a validation flag:
  FILL_NO_PRINT     detected fill with no eligible print in [place-2s, detect]
  NOFILL_THROUGH    no fill although prints traded THROUGH our price
  OK                otherwise
Prints are parsed with the recorder's own `_walk_market_events`.
Timing caveat: STEP fill detection is the step grid (~5 s); the print
time bounds the fill time from below. Exchange tradeTime is used when
present, else the receive time `t`.
Usage: python3 -I join_prints.py --raw DIR_OR_FILES... --steps DIR... [--out f.csv]
"""
import argparse, csv, glob, hashlib, json, os, sys
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../..")))
from src.pmus_ws_evidence_recorder import _walk_market_events  # noqa: E402


def ts(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x) / (1000.0 if x > 1e11 else 1.0)
    s = str(x).replace("Z", "+00:00")
    if "." in s:                                 # trim ns -> us
        head, tail = s.split(".", 1)
        frac = "".join(c for c in tail if c.isdigit())
        s = head + "." + frac[:6] + tail[len(frac):]
    return datetime.fromisoformat(s).timestamp()


def files(args):
    out = []
    for a in args:
        out += sorted(glob.glob(os.path.join(a, "*"))) if os.path.isdir(a) else [a]
    return out


def load_prints(paths, slugs):
    P = {}
    for f in paths:
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                ev = []
                _walk_market_events(row.get("msg"), ev)
                for e in ev:
                    if e["kind"] != "trade" or e["price"] is None:
                        continue
                    s = next((x for x in slugs if e["slug"].endswith(x)), None)
                    if s is None:
                        continue
                    t = ts(e.get("trade_time")) or ts(row.get("t"))
                    P.setdefault(s, []).append((t, float(e["price"]), float(e["qty"] or 0)))
    for v in P.values():
        v.sort()
    return P


def load_steps(paths):
    R = []
    for f in paths:
        x = json.load(open(f))
        if isinstance(x, dict):
            for e in x.get("deploy") or []:
                m = e.get("message", "")
                if m.startswith("L5_BTC5M_STEP "):
                    try:
                        R.append(json.loads(m[14:]))
                    except ValueError:
                        pass
        elif isinstance(x, list):
            R += x
    seen, out = set(), []
    for r in sorted(R, key=lambda r: r["utc"]):
        k = (r["market"], r.get("step_seq"), r["utc"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def orders(steps):
    O = {}
    for r in steps:
        t = ts(r["utc"])
        for p in r.get("placed") or []:
            if isinstance(p, list) and len(p) >= 4:
                O.setdefault(p[3], dict(slug=r["market"], side=p[0], px=float(p[1]),
                                        qty=float(p[2]), t0=t, arm=r.get("maker_exec")))
        for f in r.get("fills") or []:
            if isinstance(f, list) and len(f) >= 4 and f[3] in O:
                O[f[3]].setdefault("tf", t)
        for c in r.get("cancelled") or []:
            c = c.get("id") if isinstance(c, dict) else c
            if c in O:
                O[c].setdefault("tc", t)
    return O


def eligible(side, px, price):
    return price <= px + 1e-9 if side == "UP" else price >= 1 - px - 1e-9


def through(side, px, price):
    return price < px - 1e-9 if side == "UP" else price > 1 - px + 1e-9


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", nargs="+", required=True)
    ap.add_argument("--steps", nargs="+", required=True)
    ap.add_argument("--out", default="-")
    a = ap.parse_args()
    O = orders(load_steps(files(a.steps)))
    P = load_prints(files(a.raw), {o["slug"][-30:] for o in O.values()})
    rows = []
    for oid, o in O.items():
        end = o.get("tf") or o.get("tc")
        pr = [x for x in P.get(o["slug"][-30:], [])
              if o["t0"] - 2 <= x[0] <= (end or o["t0"] + 300)]
        el = [x for x in pr if eligible(o["side"], o["px"], x[1])]
        th = [x for x in pr if through(o["side"], o["px"], x[1])]
        out = "FILL" if "tf" in o else "CANCEL" if "tc" in o else "OPEN"
        flag = ("FILL_NO_PRINT" if out == "FILL" and not el
                else "NOFILL_THROUGH" if out != "FILL" and th else "OK")
        rows.append(dict(order=hashlib.sha256(str(oid).encode()).hexdigest()[:10],
                         slug=o["slug"], side=o["side"], px=o["px"], qty=o["qty"],
                         outcome=out, life_s=None if end is None else round(end - o["t0"], 2),
                         first_print_s=None if not el else round(el[0][0] - o["t0"], 2),
                         vol_at_or_through=round(sum(x[2] for x in el), 4),
                         vol_through=round(sum(x[2] for x in th), 4),
                         n_prints=len(pr), flag=flag,
                         arm=json.dumps((o.get("arm") or {}).get("cells"), sort_keys=True)))
    fh = sys.stdout if a.out == "-" else open(a.out, "w", newline="")
    w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["order"])
    w.writeheader()
    w.writerows(rows)
    print("orders %d, with prints %d, flags %s" % (
        len(rows), sum(r["n_prints"] > 0 for r in rows),
        {f: sum(r["flag"] == f for r in rows) for f in ("OK", "FILL_NO_PRINT", "NOFILL_THROUGH")}),
        file=sys.stderr)


if __name__ == "__main__":
    main()
