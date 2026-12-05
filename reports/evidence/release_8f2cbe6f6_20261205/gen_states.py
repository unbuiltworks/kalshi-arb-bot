import random, json
from decimal import Decimal as D
rng = random.Random(20261205); out = []
SIDES = ["UP", "DOWN"]
for n in range(12000):
    bid = D(rng.randint(3, 95)) / 100
    ask = bid + D(rng.choice([1, 1, 1, 2, 3])) / 100
    if ask >= 1: ask = D("0.99")
    uq, dq = (D(rng.randint(0, 25)) / 100 for _ in range(2))
    held = {"UP": {"qty": str(uq), "cost": str(uq * bid)}, "DOWN": {"qty": str(dq), "cost": str(dq * (1 - ask))}}
    resting = [{"id": "o%d" % k, "side": rng.choice(SIDES), "price": str(D(rng.randint(3, 95)) / 100),
                "qty": str(D(rng.randint(1, 8)) / 100), "age_s": rng.random() * 60,
                "reason": rng.choice(["STRADDLE_LEG", "STRADDLE_COMPLETION", "STRADDLE_LEG", "STRADDLE_RECOVERY", None]),
                **({"cancel_pending": True} if rng.random() < 0.1 else {})} for k in range(rng.randint(0, 4))]
    for o in resting:
        if o["reason"] is None: del o["reason"]
    last = {s: str(D(rng.randint(5, 95)) / 100) for s in SIDES if (uq if s == "UP" else dq) > 0 and rng.random() < 0.9}
    p_up = None if rng.random() < 0.5 else round(rng.uniform(0.02, 0.98), 4)
    out.append(dict(t=float(rng.choice([rng.uniform(0, 300), rng.uniform(150, 290)])),
                    book={"bid": str(bid), "ask": str(ask), "age_s": round(rng.random() * 2, 2),
                          "bid_shares": str(rng.randint(1, 3000)), "ask_shares": str(rng.randint(1, 3000))},
                    inventory=held, resting=resting, p_up=p_up, p_source="VENUE_INDEX",
                    p_age_s=round(rng.random() * 5, 2), last_fill_px=last))
json.dump(out, open("states.json", "w"))
print(len(out))
