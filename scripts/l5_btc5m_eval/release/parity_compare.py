"""Compare parity_driver outputs. usage: parity_compare.py OUTDIR"""
import sys, json, collections, os
d = sys.argv[1]
L = lambda n: [json.loads(x) for x in open(os.path.join(d, n))]
def strip_eval(r):
    r = json.loads(json.dumps(r)); (r.get("evaluation") or {}).pop("action_eval", None); return r
def cmp(lab, a, b, f=lambda r: r):
    A, B = L(a), L(b); assert len(A) == len(B)
    diff = [i for i in range(len(A)) if json.dumps(f(A[i]), sort_keys=True) != json.dumps(f(B[i]), sort_keys=True)]
    print("%-62s %5d states | identical %5d | differ %d%s" % (lab, len(A), len(A) - len(diff), len(diff),
          "" if not diff else "  first idx %s" % diff[:5]))
    return A, B, diff
A, _, _ = cmp("deployed 3e261e46e R2  vs  release 8f2cbe6f6 R2 (new options unset)", "o_dep_R2.jsonl", "o_rel_R2.jsonl")
cmp("release R2 (defaults)  vs  release R2 with new options explicitly OFF", "o_rel_R2.jsonl", "o_rel_R2_NEWOFF.jsonl")
cmp("084fbd031 R2  vs  release R2", "o_084_R2.jsonl", "o_rel_R2.jsonl")
cmp("084fbd031 guard (tol 0)  vs  release guard (tol 0)", "o_084_G.jsonl", "o_rel_R2_GUARD.jsonl")
_, B, _ = cmp("release guard  vs  release guard + evaluator (action_eval key removed)", "o_rel_R2_GUARD.jsonl",
              "o_rel_R2_GUARD_EVAL.jsonl", strip_eval)
cmp("release R2  vs  release R2 + evaluator (action_eval key removed)", "o_rel_R2.jsonl", "o_rel_R2_EVAL.jsonl", strip_eval)
_, G, gd = cmp("release R2  vs  release guard (EXPECTED to differ: the A/B effect)", "o_rel_R2.jsonl", "o_rel_R2_GUARD.jsonl")
E = L("o_rel_R2_EVAL.jsonl")
print("evaluator present in %d/%d R2_EVAL outputs; errors reported: %d" % (
    sum(1 for r in E if "action_eval" in (r.get("evaluation") or {})), len(E),
    sum(1 for r in E if "error" in json.dumps((r.get("evaluation") or {}).get("action_eval", {})).lower())))
c = collections.Counter((r.get("action"), r.get("why")) for r in A)
placing = sum(1 for r in A if any(o.get("op", "PLACE") == "PLACE" for o in r.get("orders", [])))
cancelling = sum(1 for r in A if any(o.get("op") == "CANCEL" for o in r.get("orders", [])))
print("coverage (deployed R2): %d states place an order, %d cancel; top outcomes:" % (placing, cancelling))
for k, v in c.most_common(12): print("   %5d  %s" % (v, k))
orders = lambda r: r.get("orders")
cmp("release R2  vs  release guard, ORDERS only (the A/B effect)", "o_rel_R2.jsonl", "o_rel_R2_GUARD.jsonl", orders)
R, G = L("o_rel_R2.jsonl"), L("o_rel_R2_GUARD.jsonl")
extra = collections.Counter(k for a, b in zip(R, G) for k in set(b.get("evaluation") or {}) - set(a.get("evaluation") or {}))
print("evaluation keys the guard adds:", dict(extra))
