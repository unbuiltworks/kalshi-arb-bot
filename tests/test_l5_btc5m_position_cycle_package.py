"""Synthetic package checks. No service, credentials, real campaign or network."""
import json

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_stage_limits as STAGE
from tests.test_l5_btc5m_package_inventory_first import COMMON, FROZEN, MODE, _main

CONTROL = COMMON + ["--maker-only", "--winwin-phased", "2",
                    "--two-sided-open", "--orders-per-window", "4"]
CYCLE = CONTROL + ["--position-cycle"]
RECOVERY_FLAGS = ["--ww-open-taker-pair-cap", "1.15", "--ww-open-taker-max-loss-usd", "0.04",
                  "--ww-open-taker-wait-s", "0", "--ww-open-taker-move-ticks", "8"]
RECOVERY = [s for s in CYCLE if s != "--maker-only"] + RECOVERY_FLAGS


@pytest.fixture(autouse=True)
def reset_limits():
    P.set_stage(None)
    try:
        yield
    finally:
        P.set_stage(None)


def test_two_sided_maker_only_package(capsys):
    rc, out = _main(capsys, CYCLE)
    assert rc == 0 and out["validation"] == {"ok": True, "failures": []}
    arm = out["arm_set"]
    assert X.position_cycle_fault(arm, arming=True) is None
    assert all(arm[key] == "ON" for key in (
        X.POSITION_CYCLE_ENV, X.OPEN_PAIR_OR_SKIP_ENV, X.OPEN_PAIR_PREVALIDATE_ENV,
        X.PRESEND_REFRESH_ENV, "L5_BTC5M_WINWIN_SEED", "L5_BTC5M_OPEN_QTY_STRICT"))
    assert arm[X.WINDOW_ORDER_CAP_ENV] == "4"
    assert arm["L5_BTC5M_ACCUMULATION"] == "ALL"
    assert json.loads(arm["L5_BTC5M_WINWIN_SEED_PARAMS"]) == {
        "phased": 2, "two_sided_open": True, "max_imbalance_shares": "0.50",
        "retain_frac": 0.5, "last_add_s": 210, "late_from_s": 210, "complete_until_s": 295}
    assert X.INVENTORY_FIRST_ENV not in arm
    assert not set(P.INVENTORY_FIRST_ABSENT).intersection(arm)
    assert json.loads(arm["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert {k: v for k, v in arm.items() if "TAKER" in k} == {"L5_BTC5M_TAKER_COMPLETION": "NO"}
    stage = json.loads(arm[STAGE.ENV])
    assert stage["windows"] == "3" and stage["stage"] == "0.5x3"
    assert all(stage[key] == val for key, val in FROZEN.items())
    assert not set(STAGE.ALLOWANCE_KEYS).intersection(stage)
    assert all(json.loads(arm[key])[STAGE.DOC_FIELD] == stage for key in STAGE.AUTHORIZING_DOCS)
    assert not P.stage_failures(arm)
    assert out["closeout_set"] == dict(P.closeout_set(), **{X.POSITION_CYCLE_ENV: ""})


@pytest.mark.parametrize("recovery", [False, True])
def test_explicit_cap_and_recovery_permissions(capsys, monkeypatch, recovery):
    """REWRITTEN (owner: exactly four orders per window, existing timing).
    The 8-order alternative is refused by the tool and by the fault check."""
    cap = "4"
    flags = list(RECOVERY if recovery else CYCLE)
    eight = list(flags)
    eight[eight.index("--orders-per-window") + 1] = "8"
    with pytest.raises(SystemExit, match="NEEDS:--orders-per-window 4"):
        P.main(eight)
    assert not capsys.readouterr().out
    rc, out = _main(capsys, flags)
    assert rc == 0 and out["validation"] == {"ok": True, "failures": []}
    arm = out["arm_set"]
    assert arm[X.WINDOW_ORDER_CAP_ENV] == cap
    monkeypatch.setenv(X.WINDOW_ORDER_CAP_ENV, cap)
    assert X.window_order_cap() == (int(cap), None)
    assert X.position_cycle_fault(arm, arming=True) is None
    assert X.position_cycle_fault(arm) is None
    assert X.position_cycle_fault(dict(arm, **{X.WINDOW_ORDER_CAP_ENV: "8"}),
                                  arming=True) == X.POSITION_CYCLE_INVALID + ":BOUND"
    text = " ".join(out["approval_summary"])
    assert "At most 4 orders of any kind are sent per window, counted in time order" in text
    assert "adds new risk until 210 seconds" in text and "runner stops at 270 seconds" in text
    assert "260" not in text
    assert "Worst case 10 orders sent per window" in text
    assert arm[X.TAKER_COMPLETION_ENV] == "NO"
    assert json.loads(arm["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is recovery
    stage = json.loads(arm[STAGE.ENV])
    assert stage == P.small_stage_table(3, taker_allowance=recovery)
    assert all(stage[k] == value for k, value in FROZEN.items())
    assert STAGE.scaled_stage(arm) == STAGE.parse(stage)
    assert all(json.loads(arm[k])[STAGE.DOC_FIELD] == stage for k in STAGE.AUTHORIZING_DOCS)
    terms = X.ww_open_taker_cfg(arm)
    if recovery:
        assert out["variables"][X.TAKER_SLIPPAGE_TICKS_ENV] == arm[X.TAKER_SLIPPAGE_TICKS_ENV] == "0"
        # REWRITTEN: only the immediate IOC variant exists. Its close-out
        # only disarms; the grants are retired by first_check_retirement.
        assert out["closeout_set"] == P.closeout_set()
        monkeypatch.setenv(X.TAKER_SLIPPAGE_TICKS_ENV, arm[X.TAKER_SLIPPAGE_TICKS_ENV])
        assert X.taker_slippage_ticks() == 0
        assert terms["fb_move_ticks"] == 8 and terms["fb_wait_s"] == 0
        assert arm[X.WW_OPEN_TAKER_WAIT_ENV] == "0"
        assert terms["fallback_retries"] == 0 and terms["fallback_deadline_s"] == 120
        assert str(terms["open_recovery_pair_cap"]) == "1.15"
        assert str(terms["open_recovery_max_loss_usd"]) == stage["taker_allowance_usd"] == "0.04"
        assert stage["taker_allowance_per_contract_usd"] == "0.08"
    else:
        assert X.TAKER_SLIPPAGE_TICKS_ENV not in arm
        assert terms is None and not set(STAGE.ALLOWANCE_KEYS).intersection(stage)
    with pytest.raises(ValueError, match="ORDER_CAP_CONFLICT"):
        P.arm_set(arm, {X.WINDOW_ORDER_CAP_ENV: "8" if cap == "4" else "4"})


@pytest.mark.parametrize("value", [None, "", "1", "-1", "bad", " 0", "00"])
def test_recovery_never_inherits_slippage(capsys, value):
    _, out = _main(capsys, RECOVERY)
    arm = out["arm_set"]
    key = X.TAKER_SLIPPAGE_TICKS_ENV
    changed = dict(arm)
    if value is None:
        changed.pop(key)
    else:
        changed[key] = value
    for arming in (False, True):
        assert X.position_cycle_fault(changed, arming=arming) == X.POSITION_CYCLE_INVALID + ":" + key
    with pytest.raises(ValueError, match=key):
        P.arm_set(arm, {key: value})


@pytest.mark.parametrize("flag,wrong", [
    ("--ww-open-taker-pair-cap", "1.16"), ("--ww-open-taker-max-loss-usd", "0.05"),
    ("--ww-open-taker-wait-s", "29"), ("--ww-open-taker-move-ticks", "7"),
])
def test_recovery_terms_required_exactly(capsys, flag, wrong):
    i = RECOVERY.index(flag)
    for replacement in ([], [flag, wrong]):
        with pytest.raises(SystemExit, match=flag):
            P.main(RECOVERY[:i] + replacement + RECOVERY[i+2:])
        assert not capsys.readouterr().out


@pytest.mark.parametrize("flags", [
    ["--maker-only"], ["--selective-taker"], ["--maker-hybrid"],
    ["--taker-open-pair-cap", "1.00"], ["--inventory-first"], ["--orders-per-window", "9"],
])
def test_recovery_rejects_other_paths(capsys, flags):
    with pytest.raises(SystemExit, match=flags[0]):
        P.main(RECOVERY + flags)
    assert not capsys.readouterr().out


@pytest.mark.parametrize("key,value", [
    (X.WW_OPEN_TAKER_ENV, "OFF"), (X.WW_OPEN_TAKER_CAP_ENV, "1.16"),
    (X.WW_OPEN_TAKER_CAP_ENV, "1e99999"),
    pytest.param(X.WW_OPEN_TAKER_WAIT_ENV, "1" * 5000, id="oversized-wait"),
    (X.WW_OPEN_TAKER_LOSS_ENV, "0.05"), (X.WW_OPEN_TAKER_WAIT_ENV, ""),
    (X.WW_OPEN_TAKER_MOVE_ENV, "3"), (X.WW_OPEN_TAKER_DEADLINE_ENV, "0"),
    (X.WW_OPEN_TAKER_ORDERS_ENV, "2"), (X.WW_OPEN_TAKER_FEE_ROUNDING_ENV, "VENUE"),
    (X.WW_OPEN_TAKER_RETRY_ENV, "2"), (X.WW_COMBINED_ENV, "ON"),
    (X.TAKER_COMPLETION_ENV, "YES"), (X.WINDOW_ORDER_CAP_ENV, "9"),
    (X.RECOVERY_TAKER_ENV, "ON"), ("L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT", "0.09"),
])
def test_recovery_runtime_conflicts(capsys, key, value):
    _, out = _main(capsys, RECOVERY)
    arm = out["arm_set"]
    changed = dict(arm, **{key: value})
    for arming in (False, True):
        assert X.position_cycle_fault(changed, arming=arming)
    with pytest.raises(ValueError):
        P.arm_set(arm, {key: value})


@pytest.mark.parametrize("key,value", [
    ("taker_allowed", False), ("taker_allowed", 1), ("scope", {"taker_allowed": False}),
    (STAGE.DOC_FIELD, P.small_stage_table(3, taker_allowance=False)),
])
def test_recovery_requires_matching_envelope_on_every_step(capsys, key, value):
    _, out = _main(capsys, RECOVERY)
    arm = out["arm_set"]
    doc = json.loads(arm["L5_PERSISTENT_ENVELOPE"])
    doc[key] = value
    arm["L5_PERSISTENT_ENVELOPE"] = json.dumps(doc)
    for arming in (False, True):
        assert X.position_cycle_fault(arm, arming=arming)


@pytest.mark.parametrize("allowance", [None, "0.09"])
def test_recovery_rejects_missing_or_increased_stage_permission(capsys, allowance):
    _, out = _main(capsys, RECOVERY)
    arm = out["arm_set"]
    stage = P.small_stage_table(3, taker_allowance=allowance is not None)
    if allowance:
        stage["taker_allowance_per_contract_usd"] = allowance
    arm[STAGE.ENV] = json.dumps(stage)
    for key in STAGE.AUTHORIZING_DOCS:
        doc = json.loads(arm[key])
        doc[STAGE.DOC_FIELD] = stage
        arm[key] = json.dumps(doc)
    for arming in (False, True):
        assert X.position_cycle_fault(arm, arming=arming) == X.POSITION_CYCLE_INVALID + ":RECOVERY_ALLOWANCE"


@pytest.mark.parametrize("field", ["last_add_s", "late_from_s", "complete_until_s"])
def test_reject_changed_deadlines(capsys, field):
    _, out = _main(capsys, CYCLE)
    arm = out["arm_set"]
    key = "L5_BTC5M_WINWIN_SEED_PARAMS"
    seed = json.loads(arm[key])
    seed[field] += 1
    arm[key] = json.dumps(seed)
    assert X.position_cycle_fault(arm) == X.POSITION_CYCLE_INVALID + ":BOUND"


@pytest.mark.parametrize("args", [CONTROL, MODE])
def test_off_by_default(capsys, args):
    rc, out = _main(capsys, args)
    assert rc == 0
    assert "L5_BTC5M_POSITION_CYCLE" not in out["arm_set"]
    assert out["closeout_set"] == P.closeout_set()
    assert any("daily loss (envelope + approval) = campaign loss + exposure" in line
               for line in out["approval_summary"])
    assert any(line.startswith("Funding / headroom needed (one window's gross exposure")
               for line in out["approval_summary"])
    if args == CONTROL:
        assert set(STAGE.ALLOWANCE_KEYS) <= set(out["stage"])


def test_written_approval_summary_contains_cycle_terms(capsys, tmp_path):
    rc, out = _main(capsys, RECOVERY + ["--out-dir", str(tmp_path)])
    assert rc == 0
    summary = (tmp_path / "SUMMARY.md").read_text()
    assert "\n".join(out["approval_summary"]) in summary
    assert "The deadline is 120 seconds" in summary
    assert "daily loss (envelope + approval) = campaign loss + exposure" not in summary


@pytest.mark.parametrize("flags", [
    ["--inventory-first"], ["--no-completion"], ["--ww-open-taker-pair-cap", "1.15"],
    ["--ww-open-taker-max-loss-usd", "0.04"], ["--ww-open-taker-wait-s", "0"],
    ["--ww-open-taker-move-ticks", "10"], ["--selective-taker"],
    ["--maker-hybrid"], ["--mh-fallback"], ["--mh-completion"], ["--taker-open-h2"],
    ["--taker-open-pair-cap", "0.99"], ["--ww-completion-payoff", "ON"],
    ["--adaptive-completion", "ON"], ["--profit-lock-retain", "0.5"],
    ["--dynamic-accum"], ["--orders-per-window", "5"], ["--winwin-phased", "1"],
])
def test_named_conflict_before_emission(capsys, flags):
    with pytest.raises(SystemExit) as exc:
        P.main(CYCLE + flags)
    assert flags[0] in str(exc.value)
    assert not capsys.readouterr().out


@pytest.mark.parametrize("flag,n", [
    ("--stage", 2), ("--maker-only", 1), ("--two-sided-open", 1), ("--winwin-phased", 2),
    ("--accumulation-all", 1), ("--orders-per-window", 2), ("--hard-expiry", 2),
    ("--live-max-windows", 2), ("--release-sha", 2),
])
def test_required_options(capsys, flag, n):
    i = CYCLE.index(flag)
    with pytest.raises(SystemExit) as exc:
        P.main(CYCLE[:i] + CYCLE[i+n:])
    assert flag in str(exc.value)
    assert not capsys.readouterr().out


@pytest.mark.parametrize("key,value", [
    (X.OPEN_PAIR_OR_SKIP_ENV, "OFF"), (X.OPEN_PAIR_PREVALIDATE_ENV, "OFF"),
    (X.PRESEND_REFRESH_ENV, "OFF"), (X.WW_OPEN_TAKER_ENV, "ON"),
    (X.TAKER_COMPLETION_ENV, "YES"), (X.INVENTORY_FIRST_ENV, "ON"),
    (X.TAKER_SLIPPAGE_TICKS_ENV, "0"),
    (X.POSITION_CYCLE_ENV, "OFF"), (P.CAMPAIGN_OVERLAP_ENV, "ON"),
    (STAGE.ENV, json.dumps(P.small_stage_table(3, taker_allowance=True))),
    ("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD", "9"),
])
def test_reject_unsafe_merged_arm(capsys, key, value):
    _, out = _main(capsys, CYCLE)
    with pytest.raises(ValueError):
        P.arm_set(out["arm_set"], {key: value})


@pytest.mark.parametrize("key,value", [
    ("contracts", "9"), ("windows", "9"), (STAGE.SCALING_KEY, None),
])
def test_stage_label_cannot_mask_changed_metadata(capsys, key, value):
    _, out = _main(capsys, CYCLE)
    arm = out["arm_set"]
    stage = json.loads(arm[STAGE.ENV])
    if value is None:
        stage.pop(key)
    else:
        stage[key] = value
    arm[STAGE.ENV] = json.dumps(stage)
    for arming in (False, True):
        assert X.position_cycle_fault(arm, arming=arming) == X.POSITION_CYCLE_INVALID + ":STAGE"


@pytest.mark.parametrize("windows", [None, "2", "9", "invalid"])
def test_cycle_requires_three_authorized_windows(capsys, windows):
    _, out = _main(capsys, CYCLE)
    arm = out["arm_set"]
    if windows is None:
        arm.pop(X.INVENTORY_FIRST_WINDOWS_ENV)
    else:
        arm[X.INVENTORY_FIRST_WINDOWS_ENV] = windows
    for arming in (False, True):
        assert X.position_cycle_fault(arm, arming=arming) == (
            X.POSITION_CYCLE_INVALID + ":" + X.INVENTORY_FIRST_WINDOWS_ENV)


@pytest.mark.parametrize("early", [0, 20])
def test_cycle_completion_budget_covers_every_step(capsys, early):
    _, out = _main(capsys, CYCLE)
    arm = out["arm_set"]
    arm["L5_BTC5M_EVENT_WAKEUP"] = "ON" if early else "OFF"
    arm["L5_BTC5M_WAKE_MAX_EARLY_STEPS"] = str(early)
    required = 3 * (54 + early)
    key = "L5_LIVE_AUTH_MAX_COMPLETE"
    for arming in (False, True):
        for value in ("bad", "1", str(required - 1)):
            arm[key] = value
            assert X.position_cycle_fault(arm, arming=arming).startswith(
                X.POSITION_CYCLE_INVALID + ":" + key + "_")
        arm[key] = str(required)
        assert X.position_cycle_fault(arm, arming=arming) is None
    with pytest.raises(ValueError, match=key):
        P.arm_set(arm, {key: "1"})
