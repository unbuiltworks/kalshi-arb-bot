"""Test-only comparison of a simultaneous two-sided opening."""
def opening_trace(events):
    # Only the first two SENDs at the same recorded opening instant may swap.
    # Preserve every field and the entire subsequent sequence.
    if len(events) >= 2:
        a, b = events[:2]
        if (a[:3] == ["SEND", 0.0, "DOWN"] and b[:3] == ["SEND", 0.0, "UP"]
                and a[5] is True and b[5] is True):
            return [b, a, *events[2:]]
    return events
