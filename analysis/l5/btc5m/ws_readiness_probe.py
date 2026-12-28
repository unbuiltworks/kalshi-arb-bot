"""READ-ONLY authenticated-socket readiness probe for BTC5m.

Runs the lane's OWN AuthBook (same module, same 5-minute selector, same
window length) for N consecutive windows and reports, per window, whether
and when the exact market had a fresh, usable two-sided authenticated book.
It submits nothing: the markets socket admits only subscribe/unsubscribe/
heartbeat frames (`guard_outbound`), and no order client is constructed.

Needs PMUS_API_KEY_ID / PMUS_API_SECRET_KEY in the environment (the lane's
own). Prints one JSON line per sample and a summary; exit 0 only if every
observed window became ready.

usage: python3 analysis/l5/btc5m/ws_readiness_probe.py [--windows 2] [--every 5]
"""
import argparse, json, sys, time
sys.path.insert(0, ".")
from src import l5_pmus_auth_book as AB
from src import l5_btc5m_runner as RUN


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", type=int, default=2)
    ap.add_argument("--every", type=float, default=5.0)
    a = ap.parse_args()
    book = AB.AuthBook(slugs_fn=RUN.wanted_5m_slugs,
                       window_s=RUN.WINDOW_S).start()
    start_ws = int(time.time() // RUN.WINDOW_S) * int(RUN.WINDOW_S)
    first = start_ws + int(RUN.WINDOW_S)          # first FULL window
    end = first + a.windows * int(RUN.WINDOW_S)
    ready_at = {}
    while time.time() < end:
        now = time.time()
        if now >= first:
            ws = int(now // RUN.WINDOW_S) * int(RUN.WINDOW_S)
            slug = RUN.slug_for_start(ws)
            h = book.health(slug, RUN.AUTH_READY_MAX_AGE_S)
            r = h["readiness"]
            if r["ok"] and slug not in ready_at:
                ready_at[slug] = round(now - ws, 1)
            print(json.dumps({"t_in_window_s": round(now - ws, 1),
                              "slug": slug, "ok": r["ok"],
                              "reason": r["reason"], "bid": r["bid"],
                              "ask": r["ask"], "connects": h["connects"],
                              "errors": h["errors"],
                              "control_frames": h["control_frames"]}),
                  flush=True)
        time.sleep(a.every)
    book.stop()
    slugs = [RUN.slug_for_start(first + i * int(RUN.WINDOW_S))
             for i in range(a.windows)]
    summary = {s: ready_at.get(s) for s in slugs}
    print(json.dumps({"summary_first_ready_offset_s": summary}))
    return 0 if all(v is not None for v in summary.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
