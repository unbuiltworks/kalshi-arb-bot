"""Offline-only campaign schedule audit. No venue, credentials or execution imports."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

@dataclass(frozen=True)
class Window:
    name: str
    earliest: datetime
    end: datetime
    grace_end: datetime
    latest_start: datetime

def handoff(window: Window, *, now: datetime, flat: bool, reconciled: bool,
            locked: bool, lifetime_room: Decimal, daily_room: Decimal,
            drawdown_room: Decimal, requested_stop: Decimal):
    """Advisory only; never grants authorization or arms a campaign."""
    times = (now, window.earliest, window.end, window.grace_end, window.latest_start)
    if any(t.utcoffset() is None for t in times):
        raise ValueError("timezone-aware timestamps required")
    if not window.earliest <= window.latest_start < window.end <= window.grace_end:
        raise ValueError("invalid window")
    if now < window.earliest or now > window.latest_start:
        return "outside_start_window", Decimal(0)
    if not (flat and reconciled and locked):
        return "prior_campaign_not_closed", Decimal(0)
    rooms = (lifetime_room, daily_room, drawdown_room, requested_stop)
    if any(not x.is_finite() or x <= 0 for x in rooms):
        return "no_risk_room", Decimal(0)
    quarter = Decimal("0.25")
    stop = (min(rooms) // quarter) * quarter
    return ("review_required", stop) if stop > 0 else ("no_risk_room", Decimal(0))

def opening_hours(windows):
    """Union of planned opening intervals, excluding completion-only grace."""
    intervals = sorted((w.earliest, w.end) for w in windows)
    merged = []
    for start, end in intervals:
        if start.utcoffset() is None or end.utcoffset() is None or end <= start:
            raise ValueError("invalid opening interval")
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return sum((end-start for start,end in merged), timedelta()).total_seconds()/3600
