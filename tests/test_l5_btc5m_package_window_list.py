"""The package generator's explicit window list and the small three-window stage.

Offline and deterministic: a fixed build clock (`issued`), synthetic identities, no network, no
account data. Tooling only: nothing here reads or changes lane behaviour. What is proved:

  * `--window-starts` writes every window field from the list (not necessarily consecutive) and
    ends the package at the end of the LAST listed window, and the generator's own `validate()`
    accepts that package against its stated list and refuses any package that differs from it;
  * `--stage 0.5` is the 0.50-contract table the earlier "0.5x3" packages carried, for 1 to 3
    windows, and passes the stage module's own parser unchanged;
  * the named refusals: duplicate, off-grid, past, too many windows, a caller's hard expiry that
    is not the last listed window's end, and the overlap switch carried by a set for this stage;
  * without the option nothing changes: the same package is built as before.
"""
import datetime as dt
import itertools
import json

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_hard_expiry as HX
from src import l5_campaign_approval as CA

UTC = dt.timezone.utc
M = dt.timedelta(minutes=1)
ISSUED = dt.datetime(2030, 1, 1, 11, 45, tzinfo=UTC)          # the fixed build clock
T = dt.datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
ALTERNATING = [T, T + 10 * M, T + 20 * M]                      # trade, skip, trade, skip, trade
SPACED_15 = [T, T + 15 * M, T + 30 * M]
CONSECUTIVE = [T, T + 5 * M, T + 10 * M]
LIMITS = dict(loss_usd="0.50", window_loss_usd="0.50", exposure_usd="1.00", daily_loss_usd="4",
              stop_k="3", stop_usd="0.15")
#: the table the earlier three-window packages carried (tests/test_l5_btc5m_short_stage_review.py)
TABLE_0_5_X3 = dict(stage="0.5x3", contracts="0.50", windows="3", scaling="OPEN_QTY",
                    exposure_usd="1.00", side_usd="1.00", campaign_loss_usd="0.50",
                    daily_loss_usd="4", window_loss_usd="0.50", unmatched_usd="0.40",
                    taker_allowance_usd="0.04", taker_allowance_per_contract_usd="0.08")


@pytest.fixture(autouse=True)
def _no_stage_left_selected():
    P.set_stage(None)
    yield
    P.set_stage(None)


@pytest.fixture
def fixed_nonces(monkeypatch):
    """The only random input of the generator (document nonces), made repeatable."""
    def arm():
        c = itertools.count(1)
        monkeypatch.setattr(P.secrets, "token_hex", lambda n=4: "%0*x" % (2 * n, next(c)))
    arm()
    return arm


def _kw(starts, **over):
    kw = dict(t0=starts[0], issued=ISSUED, deployment="offline", n=len(starts),
              accumulation=True, maker_only=False, **LIMITS)
    kw.update(over)
    return kw


def _build(starts, listed=True, hard_expiry="END", **over):
    """The small-stage package for `starts`; `listed=False` uses T0 + N consecutive windows."""
    P.set_stage(P.SMALL_STAGE, len(starts))
    end = starts[-1] + 5 * M if hard_expiry == "END" else hard_expiry
    return P.build(campaign_id="offline", accumulation_all=True, dynamic_accum=True,
                   open_qty="0.50", window_loss_usd_all="0.50", unmatched_usd="0.40",
                   release_sha="0" * 40, hard_expiry=end,
                   ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.04",
                   ww_open_taker_wait_s=30, ww_open_taker_move_ticks=20,
                   window_starts=list(starts) if listed else None, **_kw(starts, **over))


def _validate(pkg, starts, listed=True, **over):
    return P.validate(pkg, window_starts=list(starts) if listed else None, **_kw(starts, **over))


def _docs(pkg):
    return (json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"]),
            json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"]),
            json.loads(pkg["L5_PERSISTENT_ENVELOPE"]),
            json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"]))


def _names(bad):
    return {(a, c) for a, _b, c in bad}


# ------------------------------------------------------------------ the small stage

def test_small_stage_is_the_table_the_earlier_packages_carried():
    assert P.small_stage_table(3) == TABLE_0_5_X3
    for n in (1, 2, 3):
        table = P.small_stage_table(n)
        assert P.STAGE.parse(table) is not None
        assert table == dict(TABLE_0_5_X3, stage="0.5x%d" % n, windows=str(n))
    assert P.SMALL_STAGE in P.STAGE_CHOICES and P.SMALL_STAGE not in P.STAGE.STAGES
    P.set_stage(P.SMALL_STAGE, 3)
    assert P.STAGE_TABLE == TABLE_0_5_X3 and P.small_stage_selected()


def test_small_stage_allows_at_most_three_windows():
    with pytest.raises(SystemExit, match="TOO_MANY_WINDOWS_FOR_STAGE"):
        P.set_stage(P.SMALL_STAGE, 4)
    with pytest.raises(SystemExit, match="TOO_MANY_WINDOWS_FOR_STAGE"):
        P.set_stage(P.SMALL_STAGE, 12)
    with pytest.raises(SystemExit, match="needs 1 to 3 windows"):
        P.set_stage(P.SMALL_STAGE, None)
    with pytest.raises(SystemExit, match="needs 1 to 3 windows"):
        P.set_stage(P.SMALL_STAGE, 0)


def test_existing_stages_are_selected_exactly_as_before():
    for name in ("1", "5", "10", "20"):
        P.set_stage(name)
        assert P.STAGE_TABLE == P.STAGE.STAGES[name] and not P.small_stage_selected()
        P.set_stage(name, 3)                      # a window count never alters an existing stage
        assert P.STAGE_TABLE == P.STAGE.STAGES[name]
    with pytest.raises(SystemExit, match="--stage is one of 1/5/10/20"):
        P.set_stage("0.25")
    #: a same-limits table for more windows is not the small stage
    P.STAGE_TABLE = dict(TABLE_0_5_X3, stage="0.5x12", windows="12")
    assert not P.small_stage_selected()


# ------------------------------------------------------------------ building from a list

@pytest.mark.parametrize("starts", [ALTERNATING, SPACED_15, CONSECUTIVE, [T], [T, T + 20 * M]])
def test_every_window_field_is_written_from_the_list(starts):
    pkg = _build(starts)
    appr, probe, envl, halt = _docs(pkg)
    end = P._z(starts[-1] + 5 * M)
    assert appr["window_starts"] == [P._z(t) for t in starts]
    assert appr["starts_utc"] == P._z(starts[0]) and appr["last_open_utc"] == P._z(starts[-1])
    assert appr["max_windows"] == len(starts)
    assert probe["markets"] == [P.slug(t) for t in starts]
    assert pkg["L5_LIVE_AUTH_MAX_WINDOWS"] == str(len(starts))
    assert pkg["L5_BTC5M_ACCUMULATION_DOC_SHA256"] == PROBE.campaign_document_sha256(
        pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    #: one end everywhere: the end of the LAST listed window
    assert {pkg[HX.HARD_EXPIRY_ENV], pkg["L5_BTC5M_NOT_AFTER"], pkg["L5_LIVE_AUTH_NOT_AFTER"],
            appr["hard_expiry_utc"], appr["expires_utc"], envl["expires_utc"],
            probe["expires_utc"], halt["expires_utc"]} == {end}
    assert json.loads(pkg[P.STAGE.ENV]) == P.small_stage_table(len(starts))
    assert P.CAMPAIGN_OVERLAP_ENV not in pkg and P.CAMPAIGN_OVERLAP_ENV not in P.arm_set(pkg, {})


@pytest.mark.parametrize("starts", [ALTERNATING, SPACED_15, CONSECUTIVE, [T], [T, T + 20 * M]])
def test_the_generators_own_validation_accepts_the_listed_package(starts):
    pkg = _build(starts)
    assert _validate(pkg, starts) == []
    assert P.stage_failures(pkg) == []
    assert P.window_count_failures(pkg, len(starts), live_env_max_windows=str(len(starts))) == []
    assert HX.package_failures(pkg) == []
    assert P.daily_headroom_failures(pkg, "0", worst_case=True) == []
    #: the completed executor set too (side cap, strict opening, stage readiness rows)
    assert _validate(P.arm_set(pkg, {}), starts) == []


@pytest.mark.parametrize("starts", [ALTERNATING, SPACED_15])
def test_listed_windows_are_granted_and_skipped_windows_refused_by_the_release_parsers(starts):
    pkg = _build(starts)

    class Store:
        def get(self, key):
            return pkg["L5_CAMPAIGN_APPROVAL_BTC5M"].encode() if key == CA.APPROVAL_KEY else None

    env = {PROBE.CAMPAIGN_DOC_ENV: pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
           PROBE.LOSS_HALT_ENV: pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"], P.STAGE.ENV: pkg[P.STAGE.ENV]}
    granted, refused = [], []
    t = starts[0]
    with P._stage_env(pkg):
        while t <= starts[-1]:
            at = t + dt.timedelta(seconds=5)
            st = CA.ApprovalGate(Store(), max_age_s=CA.MAX_CAMPAIGN_S, now_fn=lambda at=at: at).state()
            assert st["approved"], st
            no = CA.opening_refusal(st["scope"], P.slug(t))
            doc = PROBE.read_campaign_document(P.slug(t), at, env=env)
            if t in starts:
                assert no is None and doc["ok"] and doc["campaign_windows"] == len(starts)
                granted.append(t)
            else:
                assert no["reason"] == "WINDOW_NOT_IN_AUTHORIZED_SET"
                assert not doc["ok"] and doc["reason"] == "PROBE_OTHER_MARKET"
                refused.append(t)
            t += 5 * M
    assert granted == starts and refused


# ------------------------------------------------------------------ named refusals at build

def test_a_duplicate_window_is_refused():
    with pytest.raises(SystemExit, match="WINDOW_LIST_DUPLICATE"):
        _build([T, T + 10 * M, T + 10 * M])


def test_an_off_grid_window_is_refused():
    with pytest.raises(SystemExit, match="WINDOW_LIST_OFF_GRID"):
        _build([T, T + 12 * M, T + 20 * M])
    with pytest.raises(SystemExit, match="WINDOW_LIST_OFF_GRID"):
        _build([T, T + 10 * M + dt.timedelta(seconds=30), T + 20 * M])
    with pytest.raises(SystemExit, match="WINDOW_LIST_OFF_GRID"):
        _build([T + 1 * M, T + 11 * M, T + 21 * M])            # the first one too, by name


def test_a_past_window_is_refused_against_the_build_clock():
    with pytest.raises(SystemExit, match="WINDOW_LIST_START_NOT_IN_THE_FUTURE"):
        _build([ISSUED - 5 * M, T, T + 10 * M])
    with pytest.raises(SystemExit, match="WINDOW_LIST_START_NOT_IN_THE_FUTURE"):
        _build([ISSUED, T, T + 10 * M])                       # at the clock is not after it
    with pytest.raises(SystemExit, match="WINDOW_LIST_START_NOT_IN_THE_FUTURE"):
        P.window_list([T, T + 10 * M], issued=T + 5 * M)


def test_an_unordered_empty_or_unreadable_list_is_refused():
    with pytest.raises(SystemExit, match="WINDOW_LIST_NOT_INCREASING"):
        _build([T + 10 * M, T, T + 20 * M])
    with pytest.raises(SystemExit, match="WINDOW_LIST_EMPTY"):
        P.window_list([], ISSUED)
    with pytest.raises(SystemExit, match="WINDOW_LIST_UNREADABLE"):
        P.window_list("2030-01-01T12:00:00Z,not-a-time", ISSUED)
    with pytest.raises(SystemExit, match="WINDOW_LIST_UNREADABLE"):
        P.window_list("2030-01-01T12:00:00", ISSUED)           # no zone
    assert P.window_list("2030-01-01T12:00:00Z, 2030-01-01T12:10:00Z", ISSUED) == [T, T + 10 * M]


def test_more_windows_than_the_stage_allows_is_refused():
    four = [T, T + 10 * M, T + 20 * M, T + 30 * M]
    with pytest.raises(SystemExit, match="TOO_MANY_WINDOWS_FOR_STAGE"):
        _build(four)                                           # the stage refuses four
    P.set_stage(P.SMALL_STAGE, 3)
    with pytest.raises(SystemExit, match="TOO_MANY_WINDOWS_FOR_STAGE"):
        P.build(campaign_id="offline", accumulation_all=True, dynamic_accum=True,
                open_qty="0.50", window_loss_usd_all="0.50", unmatched_usd="0.40",
                window_starts=four, **_kw(four))               # a three-window table, four listed


def test_a_list_above_the_document_maxima_is_refused():
    many = [T + 5 * M * i for i in range(PROBE.MAX_CAMPAIGN_WINDOWS + 1)]
    with pytest.raises(SystemExit, match="WINDOW_LIST_SPAN_ABOVE_MAX|WINDOW_LIST_ABOVE_MAX_WINDOWS"):
        P.window_list(many, ISSUED)
    with pytest.raises(SystemExit, match="WINDOW_LIST_SPAN_ABOVE_MAX"):
        P.window_list([T, T + 120 * M], ISSUED)
    assert len(P.window_list([T, T + 115 * M], ISSUED)) == 2


def test_a_callers_hard_expiry_that_is_not_the_last_listed_end_is_refused():
    for wrong in (T + 15 * M,                                  # the consecutive end
                  T + 20 * M,                                  # the last listed START
                  T + 30 * M):                                 # five minutes late
        with pytest.raises(SystemExit, match="OWNER_HARD_EXPIRY_DIFFERS_FROM_PACKAGE_END"):
            _build(ALTERNATING, hard_expiry=wrong)
    assert _build(ALTERNATING, hard_expiry=T + 25 * M)[HX.HARD_EXPIRY_ENV] == P._z(T + 25 * M)


def test_the_list_must_agree_with_t0_and_the_window_count():
    with pytest.raises(SystemExit, match="WINDOW_LIST_FIRST_DIFFERS_FROM_T0"):
        _build(ALTERNATING, t0=T + 5 * M)
    P.set_stage(P.SMALL_STAGE, 3)
    with pytest.raises(SystemExit, match="WINDOW_LIST_COUNT_DIFFERS_FROM_WINDOWS"):
        P.build(campaign_id="offline", accumulation_all=True, dynamic_accum=True,
                open_qty="0.50", window_loss_usd_all="0.50", unmatched_usd="0.40",
                window_starts=[T, T + 10 * M], **_kw(ALTERNATING))


# ------------------------------------------------------------------ validate() refuses a package that differs

def _edit(pkg, key, fn):
    out = dict(pkg)
    doc = json.loads(out[key])
    fn(doc)
    out[key] = json.dumps(doc, separators=(",", ":"))
    return out


def test_validation_without_the_list_still_refuses_a_non_consecutive_package():
    """No bypass: the unlisted (consecutive) check is unchanged and does not pass this package."""
    pkg = _build(ALTERNATING)
    bad = _validate(pkg, ALTERNATING, listed=False)
    assert ("probe_campaign", "PROBE_OTHER_MARKET") in _names(bad)
    assert ("not_after", "NOT_THE_LAST_WINDOW_END") in _names(bad)


def test_validation_refuses_a_package_built_for_another_list():
    pkg = _build(ALTERNATING)
    assert ("window_list", "DIFFERS_FROM_THE_STATED_LIST") in _names(_validate(pkg, SPACED_15))
    assert ("window_list", "NOT_THE_LAST_LISTED_WINDOW_END") in _names(_validate(pkg, SPACED_15))
    assert _validate(pkg, CONSECUTIVE)                         # nor the consecutive list


def test_validation_refuses_an_unlisted_window_added_to_the_documents():
    pkg = _build(ALTERNATING)
    extra = T + 5 * M                                          # the first skipped window
    widened = _edit(pkg, "L5_CAMPAIGN_APPROVAL_BTC5M", lambda d: d.update(
        window_starts=sorted(d["window_starts"] + [P._z(extra)]), max_windows=4))
    bad = _validate(widened, ALTERNATING)
    assert ("window_list", "approval.window_starts", "DIFFERS_FROM_THE_STATED_LIST") in bad
    assert ("window_list", P._z(extra), "APPROVAL_DOES_NOT_REFUSE_UNLISTED_WINDOW") in bad
    widened = _edit(pkg, "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", lambda d: d.update(
        markets=sorted(d["markets"] + [P.slug(extra)])))
    bad = _validate(widened, ALTERNATING)
    assert ("window_list", "probe.markets", "DIFFERS_FROM_THE_STATED_LIST") in bad
    assert ("window_list", P._z(extra), "DOCUMENT_DOES_NOT_REFUSE_UNLISTED_WINDOW") in bad


def test_validation_refuses_a_listed_window_missing_from_the_documents():
    pkg = _build(ALTERNATING)
    narrowed = _edit(pkg, "L5_CAMPAIGN_APPROVAL_BTC5M", lambda d: d.update(
        window_starts=d["window_starts"][:1] + d["window_starts"][2:], max_windows=2))
    bad = _validate(narrowed, ALTERNATING)
    assert ("window_list", "approval.window_starts", "DIFFERS_FROM_THE_STATED_LIST") in bad
    assert ("window_list", "approval.max_windows", "DIFFERS_FROM_THE_STATED_LIST") in bad
    narrowed = _edit(pkg, "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", lambda d: d.update(
        markets=d["markets"][:1] + d["markets"][2:]))
    bad = _validate(narrowed, ALTERNATING)
    assert ("window_list", "probe.markets", "DIFFERS_FROM_THE_STATED_LIST") in bad
    assert ("probe_campaign", "PROBE_OTHER_MARKET") in _names(bad)
    assert ("window_list", "L5_LIVE_AUTH_MAX_WINDOWS", "DIFFERS_FROM_THE_STATED_LIST") in \
        _validate({**pkg, "L5_LIVE_AUTH_MAX_WINDOWS": "2"}, ALTERNATING)


def test_validation_refuses_an_end_that_is_not_the_last_listed_window_end():
    pkg = _build(ALTERNATING)
    late = P._z(T + 30 * M)
    for key in (HX.HARD_EXPIRY_ENV, "L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER"):
        assert ("window_list", key, "NOT_THE_LAST_LISTED_WINDOW_END") in \
            _validate({**pkg, key: late}, ALTERNATING)
    for key, name in (("L5_CAMPAIGN_APPROVAL_BTC5M", "approval.hard_expiry_utc"),
                      ("L5_CAMPAIGN_APPROVAL_BTC5M", "approval.expires_utc"),
                      ("L5_PERSISTENT_ENVELOPE", "envelope.expires_utc"),
                      ("L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "probe.expires_utc"),
                      ("L5_BTC5M_CAMPAIGN_LOSS_HALT", "halt.expires_utc")):
        moved = _edit(pkg, key, lambda d, f=name.split(".")[1]: d.update({f: late}))
        assert ("window_list", name, "NOT_THE_LAST_LISTED_WINDOW_END") in \
            _validate(moved, ALTERNATING), name


def test_validation_reports_an_unusable_stated_list_by_name():
    pkg = _build(ALTERNATING)
    bad = P.validate(pkg, window_starts=[T, T + 10 * M, T + 10 * M], **_kw(ALTERNATING))
    assert ("window_list", None, "WINDOW_LIST_DUPLICATE") in bad
    bad = P.validate(pkg, window_starts=[T, T + 10 * M], **_kw(ALTERNATING))
    assert ("window_list", "n", "LISTED_COUNT_DIFFERS_FROM_WINDOWS") in bad


# ------------------------------------------------------------------ overlap is not carried

def test_the_overlap_switch_carried_by_a_set_is_refused_for_this_stage():
    from src import l5_btc5m_runner as RUN
    assert P.CAMPAIGN_OVERLAP_ENV == RUN.CAMPAIGN_OVERLAP_ENV
    pkg = _build(ALTERNATING)
    row = ("overlap", P.CAMPAIGN_OVERLAP_ENV, "CAMPAIGN_OVERLAP_PRESENT_IN_PACKAGE")
    for value in (RUN.CAMPAIGN_OVERLAP_TOKEN, "ON", ""):       # present at all, whatever it says
        carried = {**pkg, P.CAMPAIGN_OVERLAP_ENV: value}
        assert row in P.stage_failures(carried)
        assert row in _validate(carried, ALTERNATING)
        assert row in _validate(P.arm_set(carried, {}), ALTERNATING)
    assert row not in _validate(pkg, ALTERNATING)
    assert P.CAMPAIGN_OVERLAP_ENV in P.OVERLAP_NOTE and "service" in P.OVERLAP_NOTE
    assert any(line.startswith("Overlap: ") for line in P.approval_summary(pkg))


def test_the_overlap_rule_is_this_stages_only():
    P.set_stage("1")
    st = P.STAGE.STAGES["1"]
    t = [T + 5 * M * i for i in range(int(st["windows"]))]
    kw = dict(t0=T, issued=ISSUED, deployment="offline", n=len(t), accumulation=True,
              loss_usd=st["campaign_loss_usd"], window_loss_usd=st["window_loss_usd"],
              exposure_usd=st["exposure_usd"], daily_loss_usd=st["daily_loss_usd"])
    pkg = P.build(campaign_id="offline", accumulation_all=True, dynamic_accum=True,
                  open_qty=st["contracts"], window_loss_usd_all=st["window_loss_usd"],
                  unmatched_usd=st["unmatched_usd"], **kw)
    assert P.validate(pkg, **kw) == []
    assert P.validate({**pkg, P.CAMPAIGN_OVERLAP_ENV: "ONE_VERIFIED_UNSETTLED_WINDOW"}, **kw) == []
    assert not any(line.startswith("Overlap: ") for line in P.approval_summary(pkg))


# ------------------------------------------------------------------ no option, no change

def test_without_the_option_the_package_is_the_consecutive_one(fixed_nonces):
    plain = _build(CONSECUTIVE, listed=False)
    fixed_nonces()
    listed = _build(CONSECUTIVE)
    assert plain == listed                                     # byte for byte, key for key
    assert list(plain) == list(listed)
    appr, probe, _e, _h = _docs(plain)
    assert appr["window_starts"] == [P._z(t) for t in CONSECUTIVE]
    assert probe["markets"] == [P.slug(t) for t in CONSECUTIVE]
    assert _validate(plain, CONSECUTIVE, listed=False) == []
    assert _validate(plain, CONSECUTIVE) == []


def test_without_the_option_an_unstaged_package_is_unchanged(fixed_nonces):
    kw = dict(t0=T, issued=ISSUED, deployment="offline", n=12, loss_usd="0.20")
    plain = P.build(campaign_id="offline", **kw)
    fixed_nonces()
    listed = P.build(campaign_id="offline", window_starts=[T + 5 * M * i for i in range(12)], **kw)
    assert plain == listed and list(plain) == list(listed)
    assert P.validate(plain, **kw) == []
    assert P.validate(plain, window_starts=[T + 5 * M * i for i in range(12)], **kw) == []
    assert P.CAMPAIGN_OVERLAP_ENV not in plain


# ------------------------------------------------------------------ the command line

def _z(t):
    return P._z(t)


CLI = ["--campaign-id", "offline", "--deployment", "offline", "--issued", _z(ISSUED),
       "--accumulation-all", "--dynamic-accum", "--open-qty", "0.50", "--campaign-loss-usd", "0.50",
       "--window-loss-usd", "0.50", "--window-loss-usd-all", "0.50", "--unmatched-usd", "0.40",
       "--exposure-usd", "1.00", "--daily-loss-usd", "4", "--stop-consecutive-losses", "3",
       "--stop-loss-per-window-usd", "0.15", "--ww-open-taker-pair-cap", "1.15",
       "--ww-open-taker-max-loss-usd", "0.04", "--ww-open-taker-wait-s", "30",
       "--ww-open-taker-move-ticks", "20", "--release-sha", "0" * 40, "--day-realized-usd", "0"]


def _starts_arg(starts):
    return ",".join(_z(t) for t in starts)


def _main(capsys, *args):
    rc = P.main(list(args))
    return rc, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("starts", [ALTERNATING, SPACED_15])
def test_cli_builds_and_validates_the_listed_package(capsys, starts):
    rc, out = _main(capsys, *CLI, "--stage", "0.5", "--window-starts", _starts_arg(starts),
                    "--hard-expiry", _z(starts[-1] + 5 * M), "--live-max-windows", "3")
    assert rc == 0 and out["validation"] == {"ok": True, "failures": []}
    assert out["windows"] == 3 and out["t0_utc"] == _z(starts[0])
    assert out["window_starts_utc"] == [_z(t) for t in starts]
    assert out["hard_expiry_utc"] == _z(starts[-1] + 5 * M)
    assert out["stage"] == TABLE_0_5_X3
    skipped = out["windows_not_listed_utc"]
    assert skipped and not set(skipped) & set(out["window_starts_utc"])
    assert len(skipped) + 3 == int((starts[-1] - starts[0]) / (5 * M)) + 1
    assert out["overlap"]["package_carries_" + P.CAMPAIGN_OVERLAP_ENV] is False
    assert "service" in out["overlap"]["note"]
    appr = json.loads(out["variables"]["L5_CAMPAIGN_APPROVAL_BTC5M"])
    assert appr["window_starts"] == out["window_starts_utc"]
    assert P.CAMPAIGN_OVERLAP_ENV not in out["variables"] and P.CAMPAIGN_OVERLAP_ENV not in out["arm_set"]
    assert out["arm_set"]["L5_BTC5M_STRADDLE_MAX_SIDE_USD"] == "1.00"


def test_cli_small_stage_also_builds_consecutive_windows_from_t0(capsys):
    rc, out = _main(capsys, *CLI, "--stage", "0.5", "--t0", _z(T), "--windows", "3",
                    "--hard-expiry", _z(T + 15 * M))
    assert rc == 0 and out["validation"]["ok"] and "window_starts_utc" not in out
    assert json.loads(out["variables"]["L5_CAMPAIGN_APPROVAL_BTC5M"])["window_starts"] == \
        [_z(t) for t in CONSECUTIVE]


def test_cli_refusals(capsys):
    def refused(match, *args):
        with pytest.raises(SystemExit, match=match):
            P.main([*CLI, *args])
        capsys.readouterr()

    alt = _starts_arg(ALTERNATING)
    four = _starts_arg([T, T + 10 * M, T + 20 * M, T + 30 * M])
    refused("WINDOW_LIST_DUPLICATE", "--stage", "0.5", "--window-starts", _starts_arg([T, T, T + 10 * M]))
    refused("WINDOW_LIST_OFF_GRID", "--stage", "0.5", "--window-starts", _starts_arg([T, T + 7 * M]))
    refused("WINDOW_LIST_START_NOT_IN_THE_FUTURE", "--stage", "0.5", "--window-starts",
            _starts_arg([ISSUED - 10 * M, T]))
    refused("TOO_MANY_WINDOWS_FOR_STAGE", "--stage", "0.5", "--window-starts", four)
    refused("TOO_MANY_WINDOWS_FOR_STAGE", "--stage", "0.5", "--t0", _z(T))        # default 12 windows
    refused("OWNER_HARD_EXPIRY_DIFFERS_FROM_PACKAGE_END", "--stage", "0.5", "--window-starts", alt,
            "--hard-expiry", _z(T + 15 * M))
    refused("WINDOW_LIST_FIRST_DIFFERS_FROM_T0", "--stage", "0.5", "--window-starts", alt,
            "--t0", _z(T + 5 * M))
    refused("WINDOW_LIST_COUNT_DIFFERS_FROM_WINDOWS", "--stage", "0.5", "--window-starts", alt,
            "--windows", "2")
    #: one to three listed windows only with the small stage: the existing rules still stand
    refused("the accumulation package is 12 or 24 windows", "--window-starts", alt)
    refused("the accumulation package is 12 or 24 windows", "--stage", "1", "--window-starts", alt)


def test_cli_without_the_option_prints_no_new_field(capsys):
    rc, out = _main(capsys, "--campaign-id", "offline", "--deployment", "offline",
                    "--issued", _z(ISSUED), "--t0", _z(T), "--campaign-loss-usd", "0.20",
                    "--day-realized-usd", "0")
    assert rc == 0 and out["windows"] == 12 and out["validation"]["ok"]
    assert not {"window_starts_utc", "windows_not_listed_utc", "overlap", "stage"} & set(out)
    with pytest.raises(SystemExit) as exc:                     # --t0 is still required without a list
        P.main(["--campaign-id", "offline", "--campaign-loss-usd", "0.20"])
    assert exc.value.code == 2
    capsys.readouterr()
