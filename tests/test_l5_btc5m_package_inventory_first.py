"""The package generator's maker-only inventory-first option.

Offline and deterministic: a fixed build clock (`issued`), synthetic identities, no network, no
account data. Tooling only: the generator arms nothing. What is proved:

  * `--inventory-first` (with `--stage 0.5`, an explicit window list, `--maker-only` and
    `--accumulation-all`) emits the mode's package: selector ON, no two-sided opening, no taker
    of any kind, accumulation ON, retention 0.5, the SAME frozen limits as the control package;
  * the complete arm set has no fault under the lane's own check (`inventory_first_fault`,
    arming), and the campaign preflight's stage rows pass;
  * every contradicting option is refused BY NAME, and a conflicting arm set is refused by the
    conflict's name (the selector is no longer a research-only key);
  * without the option the control package is built exactly as before.
"""
import datetime as dt
import json

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_stage_limits as STAGE

UTC = dt.timezone.utc
M = dt.timedelta(minutes=1)
ISSUED = dt.datetime(2030, 1, 1, 11, 45, tzinfo=UTC)          # the fixed build clock
T = dt.datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
SPACED_15 = [T, T + 15 * M, T + 30 * M]
IFE = X.INVENTORY_FIRST_ENV
#: the frozen limits (unchanged from the control package's small stage)
FROZEN = dict(contracts="0.50", exposure_usd="1.00", side_usd="1.00", unmatched_usd="0.40",
              window_loss_usd="0.50", campaign_loss_usd="0.50", daily_loss_usd="4")


def _z(t):
    return P._z(t)


COMMON = ["--campaign-id", "offline", "--deployment", "offline", "--issued", _z(ISSUED),
          "--accumulation-all", "--open-qty", "0.50", "--campaign-loss-usd", "0.50",
          "--window-loss-usd", "0.50", "--window-loss-usd-all", "0.50", "--unmatched-usd", "0.40",
          "--exposure-usd", "1.00", "--daily-loss-usd", "4", "--stop-consecutive-losses", "3",
          "--stop-loss-per-window-usd", "0.15", "--release-sha", "0" * 40,
          "--day-realized-usd", "0", "--stage", "0.5",
          "--window-starts", ",".join(_z(t) for t in SPACED_15),
          "--hard-expiry", _z(SPACED_15[-1] + 5 * M), "--live-max-windows", "3"]
MODE = COMMON + ["--maker-only", "--inventory-first"]
#: the control package of the last approved kind (two-sided opening, taker recovery 0.04)
CONTROL = COMMON + ["--dynamic-accum", "--winwin-phased", "2", "--two-sided-open",
                    "--adaptive-completion", "ON", "--ac-budget-usd", "0.05",
                    "--ww-open-taker-pair-cap", "1.15", "--ww-open-taker-max-loss-usd", "0.04",
                    "--ww-open-taker-wait-s", "30", "--ww-open-taker-move-ticks", "20"]


@pytest.fixture(autouse=True)
def _no_stage_left_selected():
    P.set_stage(None)
    yield
    P.set_stage(None)


def _main(capsys, args):
    rc = P.main(list(args))
    return rc, json.loads(capsys.readouterr().out)


def _refused(capsys, args):
    with pytest.raises(SystemExit) as exc:
        P.main(list(args))
    capsys.readouterr()
    return str(exc.value)


def test_the_mode_package_is_emitted_and_validates(capsys):
    rc, out = _main(capsys, MODE)
    assert rc == 0 and out["validation"] == {"ok": True, "failures": []}
    arm = out["arm_set"]
    assert arm[IFE] == "ON" and arm["L5_BTC5M_WINWIN_SEED"] == "ON"
    assert json.loads(arm["L5_BTC5M_WINWIN_SEED_PARAMS"]) == {
        "phased": 2, "retain_frac": 0.5, "max_imbalance_shares": "0.50"}
    assert arm["L5_BTC5M_ACCUMULATION"] == "ALL"
    assert arm[P.PRESEND_REREAD_ENV] == "ON"
    assert arm["L5_BTC5M_TAKER_COMPLETION"] == "NO"
    #: the generator's standing rule for a package without dynamic accumulation; the switch
    #: sizes the controller's own decisions, none of which this mode places
    assert arm["L5_BTC5M_DYNAMIC_SIZING"] == "ON"
    assert arm["L5_BTC5M_OPEN_QTY"] == "0.50" and arm["L5_BTC5M_OPEN_QTY_STRICT"] == "ON"
    #: maker-only: no taker grant, allowance, permission or variable anywhere
    envl = json.loads(arm["L5_PERSISTENT_ENVELOPE"])
    assert envl["taker_allowed"] is False
    table = json.loads(arm[STAGE.ENV])
    assert not set(STAGE.ALLOWANCE_KEYS) & set(table) and STAGE.parse(table) is not None
    assert [k for k in arm if "TAKER" in k] == ["L5_BTC5M_TAKER_COMPLETION"]
    for k in P.INVENTORY_FIRST_ABSENT + ("L5_BTC5M_DYNAMIC_ACCUM", "L5_BTC5M_ADAPTIVE_COMPLETION",
                                         "L5_BTC5M_AC_LOSS_BUDGET_USD",
                                         "L5_BTC5M_WW_COMPLETION_PAYOFF"):
        assert k not in arm, k
    #: the lane's own check of the complete set
    assert X.inventory_first_fault(arm) is None
    assert X.inventory_first_fault(arm, arming=True) is None
    assert X.inventory_first_not_honoured(arm) == []
    assert X.blocked_open_experiments(arm) == ()
    eff = out["inventory_first"]["effective"]
    assert eff["on"] is True and eff["fault"] is None and eff["arming_fault"] is None
    assert (eff["complement_ceiling"], eff["retain_frac"], eff["clip_qty"],
            eff["open_qty_strict"], eff["presend_reread"]) == ("0.98", "0.5", "0.50", True, True)
    assert "owner's approval" in out["inventory_first"]["note"]
    assert "Taker recovery allowance: NONE" in "\n".join(out["approval_summary"])


def test_the_frozen_limits_are_the_control_packages(capsys):
    _rc, mode = _main(capsys, MODE)
    _rc, ctl = _main(capsys, CONTROL)
    assert ctl["validation"]["ok"] and mode["validation"]["ok"]
    for out in (mode, ctl):
        arm = out["arm_set"]
        table = json.loads(arm[STAGE.ENV])
        assert {k: table[k] for k in FROZEN} == FROZEN and table["windows"] == "3"
        assert arm["L5_BTC5M_STRADDLE_MAX_SIDE_USD"] == "1.00"
        assert arm["L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD"] == "0.40"
        assert arm["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] == "0.50"
        envl = json.loads(arm["L5_PERSISTENT_ENVELOPE"])
        assert (envl["max_aggregate_usd"], envl["max_per_market_usd"],
                envl["max_daily_loss_usd"]) == ("1.00", "1.00", "4")
        halt = json.loads(arm["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
        assert halt["max_loss_usd"] == "0.50"
        assert (halt[X.CONSEC_STOP_K_FIELD], halt[X.CONSEC_STOP_USD_FIELD]) == (3, "0.15")
        appr = json.loads(arm["L5_CAMPAIGN_APPROVAL_BTC5M"])
        assert appr["window_starts"] == [_z(t) for t in SPACED_15]
    #: the difference, by key name (documents differ only in taker / stage-allowance fields)
    a, c = mode["arm_set"], ctl["arm_set"]
    docs = {"L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M", "L5_BTC5M_CAMPAIGN_LOSS_HALT",
            "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "L5_BTC5M_ACCUMULATION_DOC_SHA256", STAGE.ENV}
    #: owner, 25 Dec: the mode's package always carries the per-window order cap (4)
    assert set(a) - set(c) == {IFE, P.PRESEND_REREAD_ENV, X.WINDOW_ORDER_CAP_ENV}
    assert a[X.WINDOW_ORDER_CAP_ENV] == "4"
    assert set(c) - set(a) == {
        "L5_BTC5M_DYNAMIC_ACCUM", "L5_BTC5M_ADAPTIVE_COMPLETION", "L5_BTC5M_AC_LOSS_BUDGET_USD",
        X.WW_OPEN_TAKER_ENV, X.WW_OPEN_TAKER_LOSS_ENV, "L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP",
        "L5_BTC5M_WW_OPEN_TAKER_WAIT_S", "L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS",
        "L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING"} & set(c)
    changed = {k for k in set(a) & set(c) if a[k] != c[k]} - docs
    assert changed == {"L5_BTC5M_WINWIN_SEED_PARAMS", "L5_BTC5M_DYNAMIC_SIZING"}
    assert json.loads(c["L5_BTC5M_WINWIN_SEED_PARAMS"])["two_sided_open"] is True
    for name in docs - {"L5_BTC5M_ACCUMULATION_DOC_SHA256"}:
        da, dc = json.loads(a[name]), json.loads(c[name])
        strip = lambda d: {k: v for k, v in d.items()                       # noqa: E731
                           if k not in ("nonce", "taker_allowed", STAGE.DOC_FIELD)
                           + STAGE.ALLOWANCE_KEYS}
        assert strip(da) == strip(dc), name
        ta, tc = (d if name == STAGE.ENV else d.get(STAGE.DOC_FIELD) for d in (da, dc))
        assert {k: v for k, v in tc.items() if k not in STAGE.ALLOWANCE_KEYS} == ta
    assert json.loads(c["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is True


@pytest.mark.parametrize("drop, name", [
    ("--maker-only", "NEEDS:--maker-only"),
    ("--accumulation-all", "NEEDS:--accumulation-all"),
])
def test_what_the_option_needs_is_refused_by_name(capsys, drop, name):
    args = [x for x in MODE if x != drop]
    assert _refused(capsys, args) == P.INVENTORY_FIRST_REFUSAL + ":" + name


def test_the_option_needs_the_small_stage_and_a_window_list(capsys):
    args = list(MODE)
    args[args.index("--stage") + 1] = "1"
    assert "NEEDS:--stage 0.5" in _refused(capsys, args)
    i = MODE.index("--window-starts")
    args = MODE[:i] + MODE[i + 2:] + ["--t0", _z(T), "--windows", "3"]
    args[args.index("--hard-expiry") + 1] = _z(T + 15 * M)
    assert _refused(capsys, args) == P.INVENTORY_FIRST_REFUSAL + ":NEEDS:--window-starts"


@pytest.mark.parametrize("extra, name", [
    (["--winwin-phased", "2", "--two-sided-open"], "--two-sided-open,--winwin-phased"),
    (["--winwin-phased", "2"], "--winwin-phased"),
    (["--ww-open-taker-pair-cap", "1.15", "--ww-open-taker-max-loss-usd", "0.04"],
     "--ww-open-taker-pair-cap,--ww-open-taker-max-loss-usd"),
    (["--ww-open-taker-wait-s", "30"], "--ww-open-taker-wait-s"),
    (["--ww-open-taker-move-ticks", "20"], "--ww-open-taker-move-ticks"),
    (["--ww-completion-payoff", "ACCUMULATION"], "--ww-completion-payoff"),
    (["--selective-taker"], "--selective-taker"),
    (["--taker-open-pair-cap", "1.02", "--taker-open-max-loss-usd", "0.04"],
     "--taker-open-pair-cap,--taker-open-max-loss-usd"),
    (["--taker-open-h2"], "--taker-open-h2"),
    (["--maker-hybrid"], "--maker-hybrid"),
    (["--mh-fallback"], "--mh-fallback"),
    (["--mh-completion"], "--mh-completion"),
    (["--mh-taker-pair-last-resort"], "--mh-taker-pair-last-resort"),
    (["--hybrid", "A"], "--hybrid"),
    (["--profit-accum"], "--profit-accum"),
    (["--profit-abc"], "--profit-abc"),
    (["--profit-lock-retain", "0.6"], "--profit-lock-retain"),
    (["--adaptive-completion", "ON", "--ac-budget-usd", "0.05"],
     "--adaptive-completion,--ac-budget-usd"),
    (["--dynamic-accum"], "--dynamic-accum"),
    (["--accum-selection"], "--accum-selection"),
    (["--window-loss-usd-s1", "0.60"], "--window-loss-usd-s1"),
])
def test_every_contradicting_option_is_refused_by_name(capsys, extra, name):
    assert _refused(capsys, MODE + extra) == P.INVENTORY_FIRST_REFUSAL + ":" + name


def test_a_limit_other_than_the_frozen_one_is_refused_by_the_stage(capsys):
    for flag, value, why in (("--unmatched-usd", "0.50", "above the code ceiling 0.40"),
                             ("--unmatched-usd", "0.30", "must equal the stage's"),
                             ("--exposure-usd", "2.00", "exposure"),
                             ("--campaign-loss-usd", "1.00", "campaign"),
                             ("--open-qty", "1.00", "must equal the stage's contracts")):
        args = list(MODE)
        args[args.index(flag) + 1] = value
        assert why in _refused(capsys, args), flag
    i = MODE.index("--window-starts")
    four = ",".join(_z(T + 15 * k * M) for k in range(4))
    args = MODE[:i + 1] + [four] + MODE[i + 2:]
    assert "TOO_MANY_WINDOWS_FOR_STAGE" in _refused(capsys, args)


def test_a_conflicting_arm_set_is_refused_by_the_conflicts_name(capsys):
    _rc, mode = _main(capsys, MODE)
    _rc, ctl = _main(capsys, CONTROL)
    P.set_stage(P.SMALL_STAGE, 3, taker_allowance=False)
    pkg, arm = mode["variables"], mode["arm_set"]
    also = {k: arm[k] for k in (IFE, "L5_BTC5M_WINWIN_SEED", "L5_BTC5M_WINWIN_SEED_PARAMS",
                                P.PRESEND_REREAD_ENV, "L5_BTC5M_ACCUMULATION")}
    assert P.arm_set(pkg, also)[IFE] == "ON"
    for extra, why in (
            ({X.WW_OPEN_TAKER_ENV: "ON"}, "WW_OPEN_TAKER"),
            ({X.SIMPLE_RULES_ENV: "ON"}, "SIMPLE_RULES"),
            ({"L5_BTC5M_PROFIT_ACCUM": "ON"}, "PROFIT_ACCUM"),
            ({"L5_BTC5M_WINWIN_SEED_PARAMS": '{"phased": 2, "two_sided_open": true}'},
             "TWO_SIDED_OPEN"),
            ({"L5_BTC5M_WINWIN_SEED_PARAMS": '{"phased": 2, "retain_frac": 0.4}'},
             "RETENTION_BELOW_HALF"),
            ({"L5_BTC5M_WINWIN_SEED": ""}, "WINWIN_SEED_OFF"),
            ({X.TAKER_COMPLETION_ENV: "YES"}, "TAKER_COMPLETION"),
            ({P.PRESEND_REREAD_ENV: ""}, "NO_PRESEND_REREAD"),
            ({IFE: "on"}, "VALUE_NOT_EXACTLY_ON"),
            ({"L5_BTC5M_WW_PREPAIR_ACCUM": "ON"}, "NOT_HONOURED:L5_BTC5M_WW_PREPAIR_ACCUM"),
            ({"L5_BTC5M_ADAPTIVE_COMPLETION": "ON"},
             "NOT_HONOURED:L5_BTC5M_ADAPTIVE_COMPLETION"),
            ({"L5_PERSISTENT_ENVELOPE": ctl["arm_set"]["L5_PERSISTENT_ENVELOPE"]},
             "TAKER_ALLOWED_IN_ENVELOPE")):
        with pytest.raises(ValueError) as exc:
            P.arm_set(pkg, dict(also, **extra))
        assert str(exc.value) == X.INVENTORY_FIRST_INVALID + ":" + why
    #: the package's own completeness check names what a hand-edited set breaks
    assert P.inventory_first_failures(arm) == []
    for k in P.INVENTORY_FIRST_ABSENT:
        assert ("inventory_first", k, "PRESENT_IN_PACKAGE") in P.inventory_first_failures(
            dict(arm, **{k: ""}))
    assert ("inventory_first", "L5_BTC5M_ACCUMULATION", "NOT_ON") in P.inventory_first_failures(
        {k: v for k, v in arm.items() if k != "L5_BTC5M_ACCUMULATION"})
    assert P.inventory_first_failures(ctl["arm_set"]) == []          # no selector: not this check
    #: the control set plus the bare selector is refused by name, never as research-only
    with pytest.raises(ValueError, match=X.INVENTORY_FIRST_INVALID + ":"):
        P.arm_set(ctl["arm_set"], {IFE: "ON"})


def test_the_stage_table_without_an_allowance_is_the_small_stage_only():
    full = P.small_stage_table(3)
    bare = P.small_stage_table(3, taker_allowance=False)
    assert {k: v for k, v in full.items() if k not in STAGE.ALLOWANCE_KEYS} == bare
    assert set(full) - set(bare) == set(STAGE.ALLOWANCE_KEYS)
    P.set_stage(P.SMALL_STAGE, 3, taker_allowance=False)
    assert P.STAGE_TABLE == bare and P.small_stage_selected()
    assert P._ceil("unmatched", "9") == "0.40" and P._ceil("side", "9") == "1.00"
    P.set_stage("1", taker_allowance=False)             # an existing stage is never altered
    assert P.STAGE_TABLE == STAGE.STAGES["1"]
    with pytest.raises(SystemExit, match=P.INVENTORY_FIRST_REFUSAL):
        P.inventory_first_vars()
    P.set_stage(P.SMALL_STAGE, 3)
    assert P.STAGE_TABLE == full
    with pytest.raises(SystemExit, match=P.INVENTORY_FIRST_REFUSAL):
        P.inventory_first_vars()


def test_without_the_option_nothing_of_the_mode_is_printed(capsys):
    rc, out = _main(capsys, CONTROL)
    assert rc == 0 and out["validation"]["ok"]
    assert "inventory_first" not in out
    assert IFE not in out["arm_set"] and P.PRESEND_REREAD_ENV not in out["arm_set"]
    assert out["stage"] == P.small_stage_table(3)
    assert out["arm_set"]["L5_BTC5M_DYNAMIC_SIZING"] == "OFF"
    rc, out = _main(capsys, ["--campaign-id", "offline", "--deployment", "offline",
                             "--issued", _z(ISSUED), "--t0", _z(T), "--campaign-loss-usd", "0.20",
                             "--day-realized-usd", "0"])
    assert rc == 0 and out["validation"]["ok"] and "inventory_first" not in out
    assert out["arm_set"]["L5_BTC5M_DYNAMIC_SIZING"] == "ON"
