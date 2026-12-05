"""byte-identity of parity_driver outputs: release 8f2cbe6f6 (wt-navd) vs l5-btc5m-next tip, flag unset and YES"""
import sys, os, json, hashlib
d = sys.argv[1]
def L(n): return open(os.path.join(d, n), 'rb').read().splitlines()
def strip_eval(line):
    r = json.loads(line); (r.get("evaluation") or {}).pop("action_eval", None); return json.dumps(r, sort_keys=True)
def cmp(lab, a, b, f=None):
    A, B = L(a), L(b); assert len(A) == len(B)
    if f: A, B = [f(x) for x in A], [f(x) for x in B]
    diff = [i for i in range(len(A)) if A[i] != B[i]]
    print("%-78s %5d states | identical %5d | differ %d%s" % (lab, len(A), len(A) - len(diff), len(diff), "" if not diff else "  first %s" % diff[:5]))
    return not diff
ok = True
for c in ("R2", "R2_NEWOFF", "R2_GUARD", "R2_GUARD_EVAL", "R2_EVAL"):
    ok &= cmp("%s: release 8f2cbe6f6  vs  next, L5_BTC5M_STEP_LOG_EVAL unset" % c, "navd_%s.jsonl" % c, "next_unset_%s.jsonl" % c)
    ok &= cmp("%s: release 8f2cbe6f6  vs  next, L5_BTC5M_STEP_LOG_EVAL=YES" % c, "navd_%s.jsonl" % c, "next_YES_%s.jsonl" % c)
    ok &= cmp("%s: next unset  vs  next YES" % c, "next_unset_%s.jsonl" % c, "next_YES_%s.jsonl" % c)
for base, ev in (("R2", "R2_EVAL"), ("R2_GUARD", "R2_GUARD_EVAL")):
    ok &= cmp("next YES: %s vs %s (action_eval key removed: evaluator changes no decision)" % (base, ev), "next_YES_%s.jsonl" % base, "next_YES_%s.jsonl" % ev, strip_eval)
for f in sorted(os.listdir(d)):
    if f.endswith('.jsonl'):
        print("sha256 %s %s" % (hashlib.sha256(open(os.path.join(d, f), 'rb').read()).hexdigest()[:16], f))
print("ALL IDENTICAL" if ok else "DIFFERENCES FOUND")
