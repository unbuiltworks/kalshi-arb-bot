"""RESEARCH ONLY. Post-add decision delay for the replay (owner, #251 7930286834): after a fill leaves the
holdings unequal, no NEW quote is admitted until the first decision at least `delay_s` later. It only withholds
fresh quotes. Fills and exposure are booked as they happen, resting orders are kept or withdrawn by the unchanged
rules, and every cutoff and safety check still runs. It never uses a later book. Not a live rule.
"""
from decimal import Decimal as D

UP, DOWN = "UP", "DOWN"


class PostAddDelay:
    def __init__(self, delay_s):
        self.delay_s = float(delay_s)
        self.last = None            # holdings seen at the previous decision
        self.since = None           # time of the decision that first saw the latest unequal-leaving fill
        self.waits = []             # [t_fill_seen, t_first_eligible or None]

    def observe(self, t, qty):
        """Call once per decision with the current holdings. Returns True if a fresh quote may be admitted."""
        q = (D(str(qty[UP])), D(str(qty[DOWN])))
        t = float(t)
        if self.last is not None and q != self.last:
            if q[0] != q[1]:        # a fill left the holdings unequal: (re)start the wait from this decision
                self.since = t
                self.waits.append([t, None])
            else:                   # the complement filled: nothing to wait for
                self.since = None
        self.last = q
        if self.since is None:
            return True
        if t - self.since >= self.delay_s:
            if self.waits and self.waits[-1][1] is None:
                self.waits[-1][1] = t
            return True
        return False
