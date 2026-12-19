# BTC5m campaign close — required order (corrected 2026-12-15)

Incident c99 (15:00Z): watchdog expiry was moved to 15:00Z while the lane's own
expiry stayed at 16:00Z and its disarm redeploy started only at 15:01Z. The old
lane process submitted a 1500z order at 15:00:46, the watchdog saw a
post-expiry order it could not cancel, and latched BTC5M_CAMPAIGN_HARD_EXPIRY.

Invariant: the watchdog hard expiry must never be earlier than the lane's
effective expiry (src/l5_btc5m_hard_expiry.effective(): min of
L5_BTC5M_HARD_EXPIRY_UTC, L5_BTC5M_NOT_AFTER, L5_LIVE_AUTH_NOT_AFTER, envelope
and approval documents). The lane refuses any window that ends after its own
effective expiry (CAMPAIGN_HARD_EXPIRY_WINDOW_ENDS_AFTER), so it stops itself.

## Normal end (scheduled)
Lane and watchdog both carry END from the package. Nothing to do; confirm the
lane logs ENVELOPE_EXPIRED / no submissions after END and the watchdog shows 0
open orders. Then disarm.

## Early close at time C (C must be a window boundary)
1. Choose C at least 10 minutes ahead (deploy takes ~1–2 min; margin for build).
2. Lane: set L5_BTC5M_HARD_EXPIRY_UTC=C (lowers effective expiry; no limit
   raised) together with the disarm keys
   {L5_BTC5M_LIVE:"", PMUS_Q1_ARM:"", L5_SHADOW_ONLY:"1", L5_SUBMIT_PAUSE:"1"}
   in one variable change, and deploy the SAME release SHA.
3. Wait until the new lane deployment is SUCCESS, the previous one is REMOVED,
   and the new process logs a disarmed/shadow start. Confirm watchdog sweep
   open_orders 0.
4. Only after step 3: set the watchdog L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC=C (or
   leave it at END — it is a backstop and a later value is safe).
5. If step 3 is not complete by C − 2 min, do NOT move the watchdog earlier;
   leave it at END and let the lane's own expiry stop it.

Never lower the watchdog expiry while an armed lane process with a later
effective expiry is still running.
