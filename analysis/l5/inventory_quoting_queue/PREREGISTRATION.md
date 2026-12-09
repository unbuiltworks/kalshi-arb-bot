# Inventory-aware quoting (A) and queue-position fill models (B): pre-registration

Written 2026-12-09 **before any result was computed**. Offline research only:
no orders, no deploy, no setting changed. Labels: REPLAY / THEORETICAL.
Base: `dev/l5-accumulation-paradigms` 02c9aa4c.

## A. Avellaneda–Stoikov adapted to a 0/1 binary ("AS-binary")

State: YES quantity Qy, NO quantity Qn, all-in cost; net directional
inventory q = Qy − Qn (matched pairs carry no settlement risk); mid p
(YES probability, book mid); settlement payoff vector (Qy − cost, Qn − cost).

* Mean–variance utility under p = mid (no directional skill assumed):
  U = E_p[payoff] − (γ/2)·Var_p[payoff], with Var_p = q²·p(1−p).
* Remaining variance. AS uses σ²(T−t) for inventory liquidated at T. A 0/1
  contract held to settlement has terminal variance exactly p(1−p) whatever the
  path (bounded martingale), so the held-to-settlement limit is
  V = p(1−p) (= min(σ²τ, p(1−p)) when τ is long; sports games settle hours
  later, and the tape carries no reliable game end). Fixed: V = p(1−p).
* Reservation price r = p − γ·q·V. Quotes: YES bid = r − h, YES ask = r + h,
  posted as NO bid = 1 − (r + h). Half spread h = h0 ticks (the AS term
  (1/γ)ln(1+γ/k) ≈ 1/k is the fill-intensity term; it is set by h0, chosen on
  train). Prices floored to tick, post-only (never ≥ the opposite ask),
  0.05 ≤ px ≤ 0.95.
* Inventory-dependent size (Guéant / hummingbot `eta`): side size =
  round(5·exp(−η·q_s)), q_s = q for YES, −q for NO, η = 0.1, clipped to
  [0, 15]; the side that reduces |q| may size up to |q| (≤ 15).
* Win-Win integration (expected profit, not floor): a quote of n at b on a
  side is kept only if ΔU = n·(p_s − b) − (γ/2)·V·(q'² − q²) > 0. The settlement
  floor is a **constraint** (authorized limits, unchanged from configs B–D):
  worst floor over every fill subset of outstanding orders ≥ −$5, all-in cost
  ≤ $12 per market, |q| ≤ 15. It is not the objective.
* Order refresh: the existing replay keeps queue priority when price is
  unchanged and remaining ≥ half the new size (hummingbot refresh tolerance
  analogue); otherwise cancel-replace with 3 s latency.
* Grid (9 points, all with inventory skew; γ = 0 is excluded so this is never
  the fixed two-tick B arm): γ ∈ {0.005, 0.01, 0.02}, h0 ∈ {1, 2, 3} ticks.
  **Selection on train 21 Nov only**, by strict-fill net. One holdout run on
  28 Nov of the selected point (all 9 also reported, labelled post hoc).
* Engine: `replay_abcd.sim` (same frames, 3 s latency, 60 s gap void) with
  strict (traded strictly through) and optimistic (ask ≤ px) fill bounds.
  Comparators: arm A (existing controller, `run_a`) under through and touch
  (and queue for reference); config C on the same engine.
* Metrics: net per available (settled) market; worst market; mean final floor;
  matched / residual; fill markout per contract at +60 s (side mid − px);
  capital-seconds (Σ cost × time from fill to the market's last frame).
* **GO to a disarmed realtime shadow only if**, on holdout 28 Nov:
  strict net > 0 **and** net per market > arm A under both bounds
  (strict vs A-through, optimistic vs A-touch) **and** worst market ≥ −$5.
  Otherwise NO-GO. A GO licenses a shadow only, never a live change.

## B. Queue-position fill models vs our confirmed fills

Sample: BTC5m exp40 qualifying orders (acked, not rejected, at/below bid,
tape-covered) from the analyzer rows (dev/l5-btc5m-exp40 e0f8d6b1) joined to
the recorder ladder (4 rungs) and trade tape. Order lifetime = venue create to
last transact (fill or cancel). Truth = venue filled_qty > 0.

Models (hftbacktest semantics, re-implemented in Python, buy side):
fill if a print trades strictly through px, or the ask reaches ≤ px, or
the estimated front queue goes below 0 on prints at px.
* M_strict: through/crossing only (no at-price fills).
* M_touch: any at-price print fills.
* M_riskadverse: RiskAdverseQueueModel (front −= prints at px; front =
  min(front, displayed)).
* M_prob_pow{2,3}: ProbQueueModel + PowerProbQueueFunc(n).
* M_prob_log: ProbQueueModel + LogProbQueueFunc.
* M_prob_pow3_3: ProbQueueModel + PowerProbQueueFunc3(3).
Front at placement = displayed size at px at placement (our order not yet
shown). Score: accuracy, balanced accuracy, fill-rate bias. Best = highest
balanced accuracy; tie → simplest.
Toxicity test: among fills, Spearman(queue-ahead at placement, +60 s fill
markout) and the markout difference between above- and below-median queue
(window-clustered bootstrap). Bosona: no public queue data exists for third
parties; only stated, not tested.
Integration proposal only if the best model's balanced accuracy ≥ 0.75 and
beats both M_strict and M_touch.
