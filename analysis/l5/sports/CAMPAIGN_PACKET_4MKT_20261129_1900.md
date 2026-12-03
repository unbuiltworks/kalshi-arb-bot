# Authorization packet: six-hour, four-market sports campaign, 29 Nov 2026

**This is a request for explicit authorization. Nothing in it has been deployed or armed.** The sports service is locked (`why: locked`) on `010af7729` after the campaign 89 close-out (89c).

## 1. Release

| | |
|---|---|
| Release SHA | **`9311b543f0bf8a351cfc088e88689c645c655340`** |
| Branch | `release/pmus-sports-4mkt-9311b543f` (code `c173371c9`, dev `dev/l5-four-market`) |
| Contents | Release C `4bf99cc6d` (the live `010af7729` plus read-only selection ranking), the throughput work, economic slot rotation, the opening-pace guard and the pause-depth completion fix. All new flags default off |
| Regression | 6,467 passed, 26 failed; the 26 are the known baseline set. 71 new tests; 18 further NFL tests on the dev branch (`a0d7674e8`, tests and a note only) |
| Image | Clean no-cache build (`sha256:b7ae9630e926…`); 67/67 modules import with no network; new flags read off; `MAX_MARKETS` code default unchanged |
| Flag-off equivalence | Scripted scenario byte-identical to the base tree with the new flags unset |

## 2. Window

**29 Nov 19:00Z – 30 Nov 01:00Z (2 PM – 8 PM Eastern), six hours.** Completions-only grace to 03:00Z. Close-out 03:02Z. No automatic repeat. Six hours is inside the existing window-length guard (21,600 s); no guard is changed.

Slate in the window: about 45 college basketball games, 10 NBA, 2 NHL, 9 matched NFL games (six kick off 18:00Z, two 21:05–21:25Z, one 01:20Z). No college football.

## 3. Configuration: changes only

| Variable | Now | Proposed |
|---|---|---|
| Image | `010af7729` | `9311b543f` |
| `PMUS_TWO_SIDED_MAX_MARKETS` | 2 | **4** (and `max_markets` 4 in the campaign file if one is used) |
| `PMUS_RN1_PAUSE_DEPTH` | unset | **1** (completions unchanged while paused) |
| `PMUS_RN1_SLOT_ROTATE` | unset | **1** (defaults: margin 2¢, hold 300 s, persist 600 s, backoff 600 s, gap 600 s) |
| `PMUS_RN1_OPEN_PACE_PER_MIN` | unset | **3** |
| `PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS` | `nba,nhl,cbb,cfb` | **`nba,nhl,cbb,cfb,nfl`** (scope change; see §5) |
| `PMUS_TWO_SIDED_SUBMISSION_LOCK` | `1` | `1` through the disarmed deploy, then `window:2026-11-29T19:00:00Z/2026-11-30T01:00:00Z` |
| `PMUS_RN1_PILOT_LOSS_USD` | 6.50 | **6.50** = lower of $6.50 and lifetime room $7.2443 rounded down to $7.00 |

**Unchanged financial limits (read from the 03:21Z boot):** 2-contract orders; 2¢ entry edge against the conservative independent fair; hedge at fair + 1¢; 2¢ falling-fair filter; pair cap 0.97; $12 per market; $60 campaign spend; $10 aggregate unpaired; $5 residual cap; $10 daily stop; $20 drawdown limit (room $12.84); maker-only, post-only; tracked-market ceiling 6; strict sports; moneylines only; independent-fair-only selection; watchdog with cancel enabled; safety latch on; crypto disarmed; combos in shadow; soccer off; pause-side off.

**Loss bound.** The campaign stop counts realized loss, unpaired inventory as worthless, and every resting or reserved bid, across all four markets; tests confirm it cannot be passed at four slots. Four markets × two 2-contract bids rest at most about $8 at once, so the stop, not the caps, is what binds.

## 4. Expected economics (THEORETICAL; nothing here is realized)

| | 2 slots (live policy) | Proposed |
|---|---|---|
| 28 Nov out-of-sample replay, 9.45 h | −$1.59 / 1 fill | +$0.29 / +$0.23, 5 / 3 fills |
| Committed capital, time-weighted | $2.2 | about $5 |
| Signed requests | 0.31/s measured | ≤ 0.8/s modelled, budget 1.0/s |

- Fill counts are tiny; no difference is statistically established. Rotation fired 3 times in replay and changed nothing; it has run only against fake venues.
- Live results so far: campaign 87 +$0.235 and campaign 89 +$0.25, 17 of 18 fills in college football. **There is no college football on Sunday.** In replay NBA and NHL never filled and college basketball filled 2 times in 1,084 orders. A zero-fill or near-zero-fill window is a likely outcome.
- Rewards: not assumed. Paid so far for campaigns 87 and 89: $0.

## 5. NFL (included: readiness checks passed)

- **Scope:** only `aec-nfl-*` game-winner moneylines can be selected; no NFL spreads or totals are listed.
- **Fair:** 9 of 11 games resolve on the international book with the team-to-side mapping verified on each. NE–LAC and CAR–TB are listed internationally under another date, get no fair, and will not be opened.
- **Settlement:** a tie settles $0.50 a side on both venues, so the fair stays valid and a pair still pays $1; an unpaired leg bought at p settles at 0.50 − p. Overtime counts on both.
- **Controls:** every limit applies unchanged; no openings in Q4 or overtime.
- **Risks:** first quarter-cent-tick book this controller has quoted live; postponement beyond two days settles differently on the two venues (exposure capped by the $12 per-market cap and the campaign stop); the sportsbook fair for NFL is not verified, so the international book is the only fair; in-play NFL liquidity is unmeasured (pre-game books look deep, like NBA).
- **To exclude NFL**, keep `OPEN_GATE_ALLOW_SPORTS` as it is; nothing else changes.

## 6. Sequence and gates

1. **Disarmed deploy** of `9311b543f` with the lock at 1 and the §3 variables. *(Needs authorization.)*
2. **Verify locked:** boot shows `max_markets` 4, the new flags on, `allow_sports` as authorized, `why: locked`; watchdog OK with 0 orders; reconcile 0/0; audit fresh; international guard connected; no `released_unqualified_market`; lifetime room ≥ the stop; drawdown room ≥ the stop. Any failure: stay locked.
3. **Arm for 19:00Z** by setting the window lock. *(Needs authorization.)*
4. **In-window checks** at 19:15Z, 20:30Z, 22:00Z and 23:30Z: scope, post-only, fills, worst case against the stop, fair coverage ≥ 80% by 19:20Z, signed request rate and 429s by route, `ROTATED` / `ROTATE_KEPT` events, pace deferrals, NFL tick handling. On any anomaly: lock = 1 and report.
5. **Close-out 03:02Z:** lock = 1, reconcile fills, cash, settlements, rewards, fees.

## 7. Shared risk allocation

| Limit | Value | Sports campaign | Left for anything else |
|---|---|---|---|
| Lifetime loss room | $7.2443 (about $7.33 once two pairs book) | $6.50 | $0.74 |
| Daily stop | $10.00 | $6.50 | $3.50 |
| Drawdown room | $12.84 | $6.50 | $6.34 |

Crypto stays disarmed in this campaign; this release contains no armed crypto path. Concurrent crypto is a separate packet (crypto Stage A at 10 contracts a side). On the integrated tree the sports campaign stop also counts crypto resting bids, so the two cannot simply be added; the crypto packet will state the exact allowance.

## 8. To authorize

Reply with:
- disarmed deployment of `9311b543f0bf8a351cfc088e88689c645c655340` with the lock held at 1;
- the §3 variables, saying whether NFL is included;
- the window 29 Nov 19:00Z – 30 Nov 01:00Z with completions-only grace to 03:00Z;
- the campaign stop $6.50.

## 9. Revision 1 (03:45Z): earlier windows

The owner asked for the earliest viable window. Two windows are proposed in place of §2; everything else in this packet stands.

**Window A — tonight, late college football (earliest).** At 03:38Z the venue lists 9 college-football, 4 NHL, 2 college-basketball and 1 NBA moneyline markets in play; Sacramento State–Hawaii kicks off 04:00Z and the late games finish about 06:30–07:30Z. College football in play is the only book type that has filled live (17 of 18 fills).
- Arm as soon as the disarmed deploy of `9311b543f` verifies (about 15 minutes after authorization) with `window:<arm time>/2026-11-29T07:30:00Z`; completions-only grace 7,200 s to 09:30Z; close-out 09:32Z.
- Configuration as §3 (four markets, pause-depth, rotation, pace 3/min). NFL in the list has no effect tonight (no NFL game).
- Stop $6.50 (room $7.2443).
- The value of the window falls with every minute of delay; if arming would land after 05:30Z, skip A.

**Window B — Sunday, 29 Nov 18:00Z – 30 Nov 00:00Z** (replaces 19:00Z–01:00Z). Completions-only grace to 02:00Z; close-out 02:02Z. It starts at the NFL early kick-offs (six games in play 18:00–21:15Z), covers the late NFL games, the 19:00Z and 21:00Z college-basketball blocks and the early NBA tips. A 17:00Z start adds only two college-basketball tips.
- Stop: the lower of $6.50 and the lifetime room reconciled at Window A's close-out, rounded down to $0.25. Window B is not armed unless A is closed out and reconciled.

Neither window repeats automatically. Shared risk: A and B are sequential, never concurrent; each is bounded by its own stop and by the lifetime room at its start.

## 10. Revision 2 (04:20Z): release replaced — loss-stop valuation fix

**`9311b543f` is withdrawn. The release for this packet is now `1c92611cf995ed2ffe14659baf31c9220c886360`** (`release/pmus-sports-4mkt-1c92611cf`, code `0536ec0fd`): `9311b543f`'s code plus the NFL tests and one fix.

- **Defect (also in the releases that ran campaigns 87 and 89):** the campaign loss stop valued a resting bid at the blended average cost of the side it adds to, so a bid dearer than inventory already held was counted for less than it can lose. With pairs held and the 2¢ extension ceiling binding the gap is at most $0.04 per bid ($0.27 across four markets); if a balanced market's bid is treated as a fresh opening the envelope is up to $2.24 per market.
- **Fix:** each market's resting increment is now the larger of the old figure and the exact worst case (every losing-side bid fills, no winning-side bid does), checked against brute force over fill subsets and outcomes. Default on (`PMUS_RN1_LOSS_STOP_EXACT`, 1); tighten-only; it feeds the final gate, the account-risk figure and the heartbeat. Completions stay exempt.
- **Past campaigns:** neither came near its stop (largest worst case about −$1.9 against $6.50), so no limit was breached.
- **Regression:** 6,497 passed, the same 26 known failures; 12 new tests; the four-market bound tests now also assert the true worst case. With the escape flag set the scenario is byte-identical to `c173371c9`; with the fix on, the same orders and book, differing only in refusal text by 1–2¢.
- **Image:** clean build from the committed tree, `sha256:c390bfcf…`, 64/64 modules import, flag on by default.

Windows (§9): Window A (tonight) is offered only if arming lands before 05:30Z; Window B is Sunday 18:00Z–00:00Z. Configuration (§3) is unchanged apart from the image.
