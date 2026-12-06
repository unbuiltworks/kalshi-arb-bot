"""Six consecutive BTC5m windows through the real socket loop, offline."""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = os.path.join(ROOT, "analysis", "l5", "btc5m", "authbook_rollover_sim.py")


def run(scenario):
    out = subprocess.run([sys.executable, SIM, ROOT, "test", scenario],
                         capture_output=True, text=True, timeout=240,
                         cwd=ROOT, check=True).stdout.strip().splitlines()[-1]
    return json.loads(out)


def test_six_windows_each_get_a_fresh_two_sided_book():
    r = run("measured")
    assert len(r["windows"]) == 6
    for w, v in r["windows"].items():
        assert v["first_book_s"] is not None and v["first_book_s"] <= 10, w
        assert v["reconnects_in_window"] <= 3, w


def test_a_silent_venue_is_bounded_and_its_replies_are_captured():
    r = run("venue_silent")
    for w, v in r["windows"].items():
        assert v["first_book_s"] is None
        assert v["reconnects_in_window"] <= 20, w     # 10 fast + slow
    assert r["control_frames_kept"] > 0
