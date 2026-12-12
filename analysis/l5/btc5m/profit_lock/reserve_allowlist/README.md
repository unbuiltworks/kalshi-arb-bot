# Reserve allowlist for arming (implements POLICY_QUANTIFIED_RESERVE_DRAFT; default OFF, NOT ACTIVE)

Code: `src/l5_arm_reserve_allowlist.py`; wired in `src/l5_btc5m_runner.py`
(`prearm_headroom_gate` at arming, `account_risk` on every pre-trade re-check).
Inert unless `L5_ARM_RESERVE_ALLOWLIST` is set; setting it needs the owner's own
words for an exact release SHA. Headroom is never changed (the -0.16 stays deducted).

Fill at authorization (campaign id = the run's `L5_EXPERIMENT_ID`; expiry <= 7 days after issue):

    python3 analysis/l5/btc5m/profit_lock/reserve_allowlist/pin.py \
        --campaign-id <L5_EXPERIMENT_ID> --issued <UTC> --expires <UTC>

It prints `L5_ARM_RESERVE_ALLOWLIST=...` and `L5_ARM_RESERVE_ALLOWLIST_SHA256=...`.

Limitation: the published snapshot rows (`reserve.largest`) carry market/usd/reason
but not the evidence hash; that is pinned in the allowlist and compared only if a
row carries it. "No open position/order" is not in the snapshot; the lane's own
exposure and ownership gates still apply, and each market must have closed before
`issued_utc`.
