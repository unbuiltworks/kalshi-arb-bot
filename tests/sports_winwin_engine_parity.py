"""Engine-path parity harness for the Win-Win shadow hook (helper, not a
test module). `trace()` drives the existing best-bid engine fixture for a
few steps under the given env and returns every engine log line plus the
resting orders and the market book, with wall-clock fields removed. The
golden file was generated at 39d2a822 with this same harness."""
import json
from decimal import Decimal as D

from tests.test_pmus_sports_continuous_controller import SLUG, resting

VOLATILE = ("t", "ts", "at", "now", "since", "idle_since", "elapsed",
            "date", "updated", "placed_at", "created", "time",
            "resting_contract_s")


def _clean(x):
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()
                if k not in VOLATILE and not k.endswith(("_ms", "_at", "_t",
                                                          "_ts", "_iso"))}
    if isinstance(x, list):
        return [_clean(v) for v in x]
    return x


def trace(bb, capsys, monkeypatch, env):
    e, v, box = bb
    for k in ("SPORTS_WINWIN_SHADOW", "SPORTS_WINWIN_ACCUMULATION"):
        monkeypatch.delenv(k, raising=False)
    for k, val in env.items():
        monkeypatch.setenv(k, val)
    capsys.readouterr()
    snaps = []
    for p in ("0.55", "0.57", "0.53"):
        box["prob"] = {"p": D(p), "lo": D(p) - D("0.01"),
                       "hi": D(p) + D("0.01"), "source": "intl"}
        e.step_market(SLUG)
        lines = []
        for ln in capsys.readouterr().out.splitlines():
            if "{" in ln:
                try:
                    lines.append(_clean(json.loads(ln[ln.index("{"):])))
                except ValueError:
                    lines.append(ln)
        snaps.append({"log": lines, "resting": resting(v),
                      "book": _clean(json.loads(json.dumps(
                          e.b.d["markets"].get(SLUG), default=str)))})
    return json.loads(json.dumps(snaps, sort_keys=True, default=str))
