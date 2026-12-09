"""Capped multi-wallet pull of public Polymarket TRADE+REDEEM activity.

Reuses analysis/l5/bonereaper_recent/fetch_activity.py (endpoint, kept
fields, pacing); only adds a wallet argument and a page cap. READ-ONLY public
data. Raw output goes to a scratch dir, not the repo.

usage: collect.py <wallet> <out.jsonl> <max_pages>
"""
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "bonereaper_recent"))
import fetch_activity as fa  # noqa: E402


def main():
    w, out, cap = sys.argv[1], sys.argv[2], int(sys.argv[3])
    cursor, pages, n = None, 0, 0
    with open(out, "w") as fh:
        while pages < cap:
            q = {"user": w, "limit": 1000, "type": "TRADE,REDEEM"}
            if cursor:
                q["cursor"] = cursor
            url = fa.BASE + "?" + urllib.parse.urlencode(q)
            for attempt in range(5):
                try:
                    req = urllib.request.Request(url, headers={
                        "Accept": "application/json", "User-Agent": "research-client"})
                    with urllib.request.urlopen(req, timeout=40) as r:
                        doc = json.loads(r.read().decode())
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(3 * (attempt + 1))
            else:
                print(w, "GAVE_UP pages", pages, "rows", n)
                return 1
            rows = doc.get("data") or []
            pages += 1
            for r in rows:
                fh.write(json.dumps({k: r.get(k) for k in fa.KEEP},
                                    separators=(",", ":")) + "\n")
                n += 1
            pg = doc.get("pagination") or {}
            cursor = pg.get("next_cursor")
            if not rows or not pg.get("has_more") or not cursor:
                print(w, "EXHAUSTED pages", pages, "rows", n)
                return 0
            time.sleep(1.0)
    print(w, "CAPPED pages", pages, "rows", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
