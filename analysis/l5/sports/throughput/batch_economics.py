"""Batch economics AFTER the per-child read-back (29 Nov).

OFFLINE / THEORETICAL. Replays the recorded slates under today's limits
(stop $6.50, allocator on) at 4 / 8 / 16 slots, queue fill model (the one
with the most orders), and counts, for every market step, how many orders
it places and how many it cancels. From that mix:

  single placement  = preview + order                       2 requests each
  batch create      = 1 create + 1 exact read-back a child  1 + N a step
  single cancel     = cancel + final-state read             2 a leg
  batched cancel    = 1 cancel + final-state read a leg     1 + C a step

(the fill poll's own reads of an order are the same in every variant and
are left out). Variants: read-back replaced by ONE open-order list read a
step (1 + 1), and single placement without the preview (1 each).

    python3 analysis/l5/sports/throughput/batch_economics.py
"""
import collections
import json
import sys

sys.path.insert(0, 'analysis/l5/sports/throughput')
import capacity_matrix as CM  # noqa: E402
import scale_common as SCM  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402

HIST = {"place": collections.Counter(), "cancel": collections.Counter(),
        "mix": collections.Counter()}
_orig = B.Market._replace


def _replace(self, targets, t):
    c0, p0 = self.cancels, self.decisions.get("placed", 0)
    before = set(self.orders)
    try:
        return _orig(self, targets, t)
    finally:
        p = self.decisions.get("placed", 0) - p0
        c = self.cancels - c0
        if p:
            HIST["place"][p] += 1
            roles = {self.orders[k]["role"] == "complete"
                     for k in self.orders if k not in before}
            HIST["mix"]["completion+opening" if roles == {True, False}
                        else "completion only" if roles == {True}
                        else "opening only"] += 1
        if c:
            HIST["cancel"][c] += 1


B.Market._replace = _replace


def costs(h):
    steps = sum(h.values())
    n = sum(k * v for k, v in h.items())
    return steps, n


def main():
    out = {}
    print("| slate | slots | orders | place steps | steps placing 1 / 2 / 3 "
          "/ 4+ | orders per step | placement requests: single / batch + "
          "read-back / batch + one list read / single no preview | cancels "
          "| cancel steps | steps cancelling 1 / 2 / 3+ | cancel requests: "
          "single / batched | completion+opening steps |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for slate in ("cfb_sat_28nov", "cfb_sat_21nov"):
        for n in (4, 8, 16):
            for h in HIST.values():
                h.clear()
            CM.job((slate, n, 300, "now", "queue", None))
            ps, po = costs(HIST["place"])
            cs, co = costs(HIST["cancel"])
            pl, ca = HIST["place"], HIST["cancel"]
            single, batch = 2 * po, ps + po
            lst, nopre = 2 * ps, po
            out["%s|%d" % (slate, n)] = {
                "orders": po, "place_steps": ps, "place_hist": dict(pl),
                "cancels": co, "cancel_steps": cs, "cancel_hist": dict(ca),
                "mix": dict(HIST["mix"]),
                "req_place": {"single": single, "batch_readback": batch,
                              "batch_list": lst, "single_no_preview": nopre},
                "req_cancel": {"single": 2 * co, "batched": cs + co}}
            print("| %s | %d | %d | %d | %d / %d / %d / %d | %.2f | %d / %d "
                  "(%+.0f%%) / %d (%+.0f%%) / %d (%+.0f%%) | %d | %d | %d / "
                  "%d / %d | %d / %d (%+.0f%%) | %d |" % (
                      slate[8:], n, po, ps, pl[1], pl[2], pl[3],
                      sum(v for k, v in pl.items() if k >= 4),
                      po / ps if ps else 0, single, batch,
                      100.0 * (batch - single) / single if single else 0,
                      lst, 100.0 * (lst - single) / single if single else 0,
                      nopre,
                      100.0 * (nopre - single) / single if single else 0,
                      co, cs, ca[1], ca[2],
                      sum(v for k, v in ca.items() if k >= 3),
                      2 * co, cs + co,
                      100.0 * (cs + co - 2 * co) / (2 * co) if co else 0,
                      HIST["mix"]["completion+opening"]))
    json.dump(out, open("analysis/l5/sports/throughput/"
                        "batch_economics_result.json", "w"), indent=1,
              sort_keys=True)


if __name__ == "__main__":
    main()
