"""Offline per-window repair allowance for research.portfolio_accum. Simulation only: no transport, no live hook,
and the allowance values are sensitivity inputs, not approved limits.

One cumulative allowance per window. A charge is the worst incremental floor drop of an admitted clip over any
subset of fills (fees included by the caller). While the order is outstanding or its cancel is unconfirmed the
unfilled part stays RESERVED; a filled part becomes SPENT for good; only a confirmed unfilled remainder is
released. Spent allowance never comes back: not on a rebound, not on a restart (dump()/load() carry it).
"""
from decimal import Decimal as D

ZERO = D(0)


class Ledger:
    def __init__(self, allowance):
        self.allowance = D(allowance)
        self.spent = ZERO
        self.open = []          # [side, price, qty, charge, held_at_admission, filled_so_far]

    def _split(self, o):
        part = o[3] * o[5] / o[2]
        return part, o[3] - part

    def used(self):
        return self.spent + sum(sum(self._split(o)) for o in self.open)

    def left(self):
        return max(ZERO, self.allowance - self.used())

    def admit(self, side, price, qty, charge, held):
        if charge > ZERO:
            self.open.append([side, D(price), D(qty), D(charge), D(held), ZERO])

    def refresh(self, held, outstanding):
        """held {side: qty now}; outstanding = {(side, price)} still resting or cancel-pending."""
        keep = []
        for o in self.open:
            o[5] = max(o[5], min(o[2], max(ZERO, D(held[o[0]]) - o[4])))     # fills never shrink
            if (o[0], o[1]) in outstanding and o[5] < o[2]:
                keep.append(o)
            else:
                self.spent += self._split(o)[0]                             # remainder released, fill kept
        self.open = keep

    def dump(self):
        return {"allowance": str(self.allowance), "spent": str(self.spent),
                "open": [[o[0]] + [str(x) for x in o[1:]] for o in self.open]}

    @classmethod
    def load(cls, d):
        x = cls(d["allowance"])
        x.spent = D(d["spent"])
        x.open = [[o[0]] + [D(v) for v in o[1:]] for o in d["open"]]
        return x
