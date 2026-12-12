"""Derive the PAIR-mode (phased=2) achievable-complement table from SIMULATED MAKER FILLS on TRAINING tapes
only (first 60% of the chronologically sorted cache keys, the same split sim_ww.py uses; held-out windows are
never read).

For every training window, every 5th second t, each side X with a print, and each offset d in 0..0.50:
a resting maker BUY of `lot` shares on X at (last print of X at t) - d becomes active at t + lat and fills
under sim_ww.py's own fill model (a print strictly <= px - 1 tick fills min(remaining, qshare * print size)).
The sample is "filled" if the whole lot fills before the window ends. For each bucket of seconds remaining
(30 s buckets) and fill probability p, the table entry is the LARGEST offset d whose simulated full-fill rate
is >= p. Symmetric in side; no direction is used. OFFLINE, SIMULATED.
Usage: python derive_ctarget.py cache.pkl [lat=2] [qshare=0.5] [lot=0.5]"""
import pickle, sys
from collections import defaultdict

PS = (0.25, 0.5, 0.75)
BUCKET = 30
OFFS = [i / 100 for i in range(51)]


def derive(W, keys, lat=2, qs=0.5, lot=0.5, step=5):
    n = defaultdict(int)
    hit = defaultdict(lambda: [0] * len(OFFS))
    for k in keys:
        tr = W[k]["trades"]
        for tok in ("U", "D"):
            ser = sorted((t, px, sz) for t, tk, px, sz, _ in tr if tk == tok)
            if not ser:
                continue
            for t in range(0, 300, step):
                last = None
                for u, px, _ in ser:
                    if u > t:
                        break
                    last = px
                if last is None:
                    continue
                b = min((300 - t - 1) // BUCKET, 9)
                n[b] += 1
                fut = [(px, sz) for u, px, sz in ser if u >= t + lat]
                for i, d in enumerate(OFFS):
                    p = round(last - d, 2)
                    if p < 0.01:
                        break
                    rem = lot
                    for px, sz in fut:
                        if px <= p - 0.01 + 1e-9:
                            rem -= min(rem, qs * sz)
                            if rem <= 1e-9:
                                break
                    if rem <= 1e-9:
                        hit[b][i] += 1
    out = {}
    for b in sorted(n):
        out[b] = {}
        for p in PS:
            ok = [OFFS[i] for i in range(len(OFFS)) if hit[b][i] >= p * n[b]]
            out[b][p] = max(ok) if ok else None      # None: even at the current price fill rate < p
    return out, n, hit


if __name__ == "__main__":
    W = pickle.load(open(sys.argv[1], "rb"))
    lat = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    qs = float(sys.argv[3]) if len(sys.argv) > 3 else 0.5
    lot = float(sys.argv[4]) if len(sys.argv) > 4 else 0.5
    keys = sorted(W); cut = int(len(keys) * 0.6)
    out, n, hit = derive(W, keys[:cut], lat, qs, lot)
    print("training windows: %d (held-out %d excluded); lat %ds qshare %.2f lot %.2f"
          % (cut, len(keys) - cut, lat, qs, lot))
    print("s_remaining   n   fill@d=0  @0.05  @0.10  @0.20  @0.30 | max d with fill rate >= " +
          " ".join("%.2f" % p for p in PS))
    for b in sorted(out):
        h = hit[b]
        print("%3d-%3d %6d  %s | %s" % (b * BUCKET, b * BUCKET + 29, n[b],
                                       "  ".join("%.2f" % (h[i] / n[b]) for i in (0, 5, 10, 20, 30)),
                                       "  ".join(str(out[b][p]) for p in PS)))
    for p in PS:
        print("p=%.2f table:" % p, tuple(out[b][p] for b in sorted(out)))
