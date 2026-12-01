"""Sanitization scan over every output file (gz decompressed). Prints hit counts per pattern and examples."""
import gzip, os, re, sys, collections
ROOT = sys.argv[1]
PATS = {"key=": r"(?i)key=", "token": r"(?i)token", "secret": r"(?i)secret", "Bearer": r"(?i)bearer",
        "@": r"@", "0x40hex": r"0x[0-9a-fA-F]{40}", "railway.internal": r"railway\.internal", "http(s)://": r"https?://",
        "raw venue order id (12 upper-alnum)": r"\b(?=[0-9A-Z]*[0-9][0-9A-Z]*[0-9])(?=[0-9A-Z]*[A-Z][0-9A-Z]*[A-Z])[0-9A-Z]{12}\b",
        "uuid": r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}",
        "signature/password": r"(?i)signature|password|passwd|private_key|api_key"}
hits = collections.defaultdict(collections.Counter); ex = {}
for dp, _, fs in os.walk(ROOT):
    if "/.git" in dp: continue
    for fn in fs:
        p = os.path.join(dp, fn)
        op = gzip.open if fn.endswith(".gz") else open
        with op(p, "rt", errors="replace") as f:
            for line in f:
                for name, rx in PATS.items():
                    for m in re.finditer(rx, line):
                        ctx = line[max(0, m.start() - 40): m.end() + 40].replace("\n", " ")
                        hits[name][os.path.relpath(p, ROOT)] += 1
                        ex.setdefault((name, re.sub(r"[0-9]", "", ctx)[:30]), ctx)
for name in PATS:
    print(f"{name}: {sum(hits[name].values())} hits in {len(hits[name])} files")
    for k, v in list(hits[name].items())[:6]: print("   ", k, v)
print("--- distinct example contexts (max 40)")
for i, ((n, _), c) in enumerate(ex.items()):
    if i >= 40: break
    print(n, "|", c)
