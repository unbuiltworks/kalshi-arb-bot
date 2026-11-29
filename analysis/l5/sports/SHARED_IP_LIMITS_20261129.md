# Source-IP limits: what is established, what to read, what is safe (29 Nov 2026)

Nothing here was run against the venue or the host. Sources: this repo,
docs.polymarket.us (keyless, read 29 Nov), the venue's MIT SDK, and Railway's
public documentation (search results only: the full pages could not be
fetched from this session, so anything not quoted below is unverified).

## 1. Established

| Question | Answer | Source |
|---|---|---|
| Is the venue's limit per key or per address? | **Per address.** 25 requests/s (retail), "enforced per source IP and Cloudflare location, so requests using different API keys from the same IP share counters at that location". A second key buys nothing. | docs.polymarket.us rate-limits |
| Do public (keyless) reads count? | The rule names source IP, not key, so yes by its wording. Not stated separately. 28 Nov fits it: 41 HTTP 429 while signed traffic was under 1/s by construction and public reads ran about 3/s. | docs + REQUEST_AUDIT_20261128 (inference) |
| What does a 429 carry? | Body `{"status": 429}`; no `Retry-After`, no `X-RateLimit-*`. A 429 cannot be attributed to us or to another sender. | docs, SDK `_retry.py` |
| Does this repo pin an egress address or region? | **No.** None of the 14 `deploy/*/railway.json` files has a region, replica, static-IP or egress field; no repo document mentions one. It is a per-service setting held by the host, not in the repo. | grep of `deploy/`, repo docs |
| Does a Railway static outbound IP make the address ours alone? | **No.** "There is no guarantee that the IPv4 addresses assigned to your service are dedicated. They may be shared with other customers." The addresses are "tied to the region your service is deployed in" and apply only after a redeploy. | docs.railway.com, Static Outbound IPs, Caveats |
| Without static outbound IPs? | Not read this session. General knowledge only: egress from a shared pool that can change between deploys. | unverified |

**Consequence: with either setting the address may carry other tenants'
traffic to the same venue, and no setting in the repo or on the host removes
that.** The pessimistic assumption (shared address, unknown tenants) is the
correct design basis, not a temporary one. Only an egress this project
controls (own proxy / dedicated address) or a venue-side allowance would
change it; both are owner decisions outside this work.

## 2. What the coordinator must read in production (exact fields)

Per service that talks to the venue (sports controller, l5-pmus-live,
l5-btc5m-live, watchdog, ws recorder, sports collector, ledger):

1. `railway outbound-network status --json` (or Settings -> Networking):
   Static Outbound IPs enabled?, the IPv4 addresses listed, Outbound IPv6
   enabled?. Same addresses on two services = one venue counter for both.
2. Service region(s) and replica count (Settings -> Deploy/Scale). Different
   regions = different addresses and probably different Cloudflare locations.
3. Variables: `PMUS_TWO_SIDED_SIGNED_RPS`, `PMUS_TWO_SIDED_SIGNED_BURST`,
   `PMUS_TWO_SIDED_429_COOLDOWN_S`, `PMUS_TWO_SIDED_REQ_SCHED`, every
   `PMUS_REQ_SCHED_*`; `PMUS_RPS` on the two l5 services; whether the
   services use the same key id (yes/no only).
4. Sports controller heartbeat, `venue_requests`: `http_429`, `cooldowns`,
   `sent_rps`, `sent` by class; with the scheduler also `by_priority`,
   `overdraft`, `ip_public`, `ip_withheld`, `rate_now`, `slow`,
   `adaptive_ceiling_rps`.
5. Logs, last 7 days: count of HTTP 429 per hour per service, with the route.
   **The deciding observation:** any 429 in an hour where this project's own
   total (signed + public, all services) was under about 5/s means the
   counter is shared with someone else, or the venue's real limit is below
   25.

## 3. Limiter for the pessimistic case (implemented, all default off)

`src/pmus_request_scheduler.py`; rate itself unchanged
(`PMUS_TWO_SIDED_SIGNED_RPS`, default 1.0).

| Need | Mechanism | Setting |
|---|---|---|
| Cancels always have capacity | one token of the main bucket held back for class 0; a cancel waits at most 0.5 s and is then sent anyway (never refused); plus a second bucket only cancels and safety reads can draw | `PMUS_REQ_SCHED_CANCEL_RESERVE=1` (default), `PMUS_REQ_SCHED_EMERGENCY_RPS=0.5`, `_EMERGENCY_BURST=4` |
| Reconciliation always has capacity | account audit and inventory reconcile are class 0 (`safety()`): same reserve and emergency bucket; status reads are never refused (wait <= 5 s) | none |
| A 429 we did not cause | **new with this document:** adaptive ceiling. Each 429 (at most once per 15 s cool-down) halves the main rate, floor 0.25/s; each 300 s without one adds 0.25/s back up to the configured rate. Saved-up tokens are dropped. It can only lower the rate. | `PMUS_REQ_SCHED_ADAPTIVE=1` (`_ADAPTIVE_FLOOR_RPS`, `_ADAPTIVE_RECOVER_S`, `_ADAPTIVE_STEP_RPS`) |
| Our own share of the address | IP bucket: every signed request and every public read draws it; openings and research are withheld under its reserve; cancels, completions, status and public reads never | `PMUS_REQ_SCHED_IP_RPS=6`, `_IP_RESERVE=0.2` (6 = a quarter of the documented 25: this bot measured 3.8 public + 0.3 signed at 2 slots, about +0.1 public a market) |
| Other services of this project | a 429 or cap published by any service slows this one; missing or stale document = slow rate | `PMUS_REQ_SCHED_SHARED_URL` (unset until a service publishes one) |
| Openings waste nothing | atomic preview+order reservation | `PMUS_REQ_SCHED_ATOMIC_PLACE=1` |

What no local limiter can do: if another sender exhausts the address, the
venue refuses **our cancels too**. The bound on that is already in the
limits: the campaign stop and the aggregate unpaired ceiling count every
resting bid as filled, so bids that cannot be cancelled are exposure that
was already charged. The watchdog's cancel path leaves from its own service
(same address or not: item 1 of section 2).

## 4. Is 2 requests/s defensible before the address question is settled?

**No, not as the main rate.** Reasons, in order:

1. 429s were observed (28 Nov) with signed traffic under 1/s. Until section 2
   item 5 is read, the cause (our public bursts, another service of ours, or
   another tenant) is unknown; doubling the one component known not to be
   the cause proves nothing and adds to whatever is.
2. Eight markets do not need it: 0.71 to 0.85 signed/s as built, 0.37 to
   0.47 with the stream (REQUEST_BUDGET_20261129.md).
3. What 2/s buys in the traffic simulation at 8 markets is latency
   (completion p50/p90 1.0/1.0 s against 2.15/2.4 s at 1/s atomic) and
   +22% placements a pass (2.84 against 2.32), not safety.

Defensible now, at 1/s: the scheduler with atomic placement, the adaptive
ceiling and the 0.5/s emergency bucket. The emergency bucket adds no traffic
the plain budget does not already send (the plain budget never delays
cancels or safety reads and overdraws for them).

2/s becomes defensible when both hold: (a) one eight-market window at 1/s
with `http_429` = 0 and the 7-day log read of section 2 item 5 showing no
429 at low own-traffic; (b) it runs with `PMUS_REQ_SCHED_ADAPTIVE=1` and
`PMUS_REQ_SCHED_IP_RPS` set, so the first refusal halves it again. It
remains an owner setting.
