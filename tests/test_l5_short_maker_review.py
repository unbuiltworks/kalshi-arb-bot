import json

import pytest
from scripts import l5_btc5m_arming_package as pkg

ARGS = """--short-maker-review --windows 3 --live-max-windows 3
--campaign-id offline --deployment fixture --t0 2030-01-01T03:30Z
--issued 2030-01-01T02:30Z --hard-expiry 2030-01-01T03:45Z
--maker-only --winwin-phased 2 --two-sided-open --open-qty 0.50
--campaign-loss-usd 0.50 --exposure-usd 1 --window-loss-usd 0.50
--day-realized-usd 0 --daily-loss-usd 2""".split()


def test_only_review(capsys):
    assert pkg.main(ARGS) == 0
    doc = json.loads(capsys.readouterr().out)
    assert set(doc) == {"t0_utc", "windows", "hard_expiry_utc", "validation"}
    assert doc["validation"]["ok"] and doc["windows"] == 3


@pytest.mark.parametrize("extra", [
    "--windows 4", "--live-max-windows 12", "--selective-taker",
    "--mh-fallback", "--mh-completion", "--accumulation-all",
    "--hard-expiry 2030-01-01T03:50Z", "--out-dir forbidden",
    "--ww-open-taker-pair-cap 1", "--taker-open-pair-cap 1"])
def test_closed(extra):
    with pytest.raises(SystemExit):
        pkg.main(ARGS + extra.split())


@pytest.mark.parametrize("flag", ["--short-maker-review", "--maker-only",
                                   "--two-sided-open"])
def test_required(flag):
    with pytest.raises(SystemExit):
        pkg.main([x for x in ARGS if x != flag])
