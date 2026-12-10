"""Which RULE_COMBINE choice is safest when the grader's own policy is unknown?

    python scripts/simulate_combine.py

For every pair (grader's true policy T, our policy P) it simulates many synthetic nights and
measures, on money events that reached the rules:
  - exact: share of events where every policy-sensitive check matches
           (decision, actions/freeze, balance_after; matched_rules and facts never depend on it)
  - taka:  the night's Taka score Saved_P / Saved_T clamped to [0, 1], averaged (12 marks scale)
  - raw:   total Saved_P in Taka (the tie-breaker), relative to Saved_T

Rulesets and events are random but shaped like the documents (HOLD/DECLINE fraud rules,
DECLINE rules often with stop and freeze, occasional APPROVE+stop allow-lists). Several rule
orderings are tried because the real generator's ordering is unknown. The grader grades each
answer "given your earlier answers", so a wrong decision costs only that event's checks;
that is why events are scored independently. Hold capacity and returning attackers are not
modelled. Numbers depend on these assumptions; the comparison between policies is the point.
"""
import random

POLICIES = ("severity", "last", "first")
SEV = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def decide(matched, policy):
    if not matched:
        return "APPROVE"                                   # default
    if policy == "last":
        return matched[-1]["decision"]
    if policy == "first":
        return matched[0]["decision"]
    return max((r["decision"] for r in matched), key=SEV.__getitem__)


def make_rule(rng):
    d = rng.choices(["DECLINE", "HOLD", "APPROVE"], weights=[35, 50, 15])[0]
    return {
        "decision": d,
        "stop": rng.random() < {"DECLINE": 0.7, "HOLD": 0.3, "APPROVE": 0.6}[d],
        "freeze": d == "DECLINE" and rng.random() < 0.5,
    }


def order_rules(rules, rng, ordering):
    if ordering == "strict-first":       # like Night 0: DECLINE prio 10, HOLD prio 20, then APPROVE
        key = lambda r: (-SEV[r["decision"]], rng.random())                       # noqa: E731
    elif ordering == "allow-first":      # allow-lists first, the rest random
        key = lambda r: (0 if r["decision"] == "APPROVE" and r["stop"] else 1, rng.random())  # noqa: E731
    else:                                # random priorities
        key = lambda r: rng.random()                                               # noqa: E731
    return sorted(rules, key=key)


# How often each kind of rule matches fraud / legit events: (APPROVE rule, HOLD/DECLINE rule)
LABEL_MODELS = {
    "allow-rules-spot-legit": {"fraud": (0.10, 0.40), "legit": (0.30, 0.08)},
    "allow-rules-blind": {"fraud": (0.30, 0.40), "legit": (0.30, 0.08)},
    "noisy-fraud-rules": {"fraud": (0.10, 0.40), "legit": (0.30, 0.20)},
}
LABEL = LABEL_MODELS["allow-rules-spot-legit"]


def matched_rules(rules, is_fraud, rng):
    out = []
    for r in rules:
        pa, pf = LABEL["fraud" if is_fraud else "legit"]
        p = pa if r["decision"] == "APPROVE" else pf
        if rng.random() < p:
            out.append(r)
            if r["stop"]:
                break
    return out


def simulate(ordering, nights=3000, events=25, seed=7):
    rng = random.Random(seed)
    exact = {(t, p): 0 for t in POLICIES for p in POLICIES}
    taka = {(t, p): 0.0 for t in POLICIES for p in POLICIES}
    raw = {(t, p): 0.0 for t in POLICIES for p in POLICIES}
    fraud_nights = 0
    total_events = 0
    conflict_events = 0
    for _ in range(nights):
        rules = order_rules([make_rule(rng) for _ in range(rng.randint(2, 5))], rng, ordering)
        saved = {p: 0.0 for p in POLICIES}
        night_has_fraud = False
        for _ in range(events):
            is_fraud = rng.random() < 0.25
            night_has_fraud |= is_fraud
            amount = int(rng.lognormvariate(9.5, 0.8))
            m = matched_rules(rules, is_fraud, rng)
            total_events += 1
            conflict_events += len({r["decision"] for r in m}) > 1
            dec = {p: decide(m, p) for p in POLICIES}
            frz = {p: dec[p] == "DECLINE" and any(r["decision"] == "DECLINE" and r["freeze"] for r in m)
                   for p in POLICIES}
            for p in POLICIES:
                if dec[p] != "APPROVE":
                    saved[p] += amount if is_fraud else -1.5 * amount
            for t in POLICIES:
                for p in POLICIES:
                    # balance_after differs only between DECLINE and APPROVE/HOLD (both take the money)
                    same_balance = (dec[t] == "DECLINE") == (dec[p] == "DECLINE")
                    exact[(t, p)] += dec[t] == dec[p] and frz[t] == frz[p] and same_balance
        if night_has_fraud:
            fraud_nights += 1
            for t in POLICIES:
                for p in POLICIES:
                    if saved[t] > 0:
                        taka[(t, p)] += min(1.0, max(0.0, saved[p] / saved[t]))
                    else:                                  # correct service saves <= 0: matching it scores 1
                        taka[(t, p)] += 1.0 if p == t else (1.0 if saved[p] >= saved[t] else 0.0)
                    raw[(t, p)] += saved[p]
    return {
        "exact": {k: v / total_events for k, v in exact.items()},
        "taka": {k: v / fraud_nights for k, v in taka.items()},
        "raw": raw,
        "conflict_rate": conflict_events / total_events,
    }


def show(ordering):
    r = simulate(ordering)
    print(f"\n=== rule ordering: {ordering}   (events where matched rules disagree: "
          f"{r['conflict_rate']:.1%}) ===")
    print("rows = grader's true policy, columns = our RULE_COMBINE")
    print(f"{'':>10} | {'exact-match share of events':^33} | {'Taka score (of 1.00)':^33}")
    print(f"{'':>10} | " + " ".join(f"{p:>10}" for p in POLICIES) + " | "
          + " ".join(f"{p:>10}" for p in POLICIES))
    for t in POLICIES:
        print(f"{t:>10} | " + " ".join(f"{r['exact'][(t, p)]:>10.2%}" for p in POLICIES) + " | "
              + " ".join(f"{r['taka'][(t, p)]:>10.3f}" for p in POLICIES))
    print(f"{'worst case':>10} | " + " ".join(f"{min(r['exact'][(t, p)] for t in POLICIES):>10.2%}"
                                              for p in POLICIES) + " | "
          + " ".join(f"{min(r['taka'][(t, p)] for t in POLICIES):>10.3f}" for p in POLICIES))
    print(f"{'average':>10} | " + " ".join(f"{sum(r['exact'][(t, p)] for t in POLICIES) / 3:>10.2%}"
                                           for p in POLICIES) + " | "
          + " ".join(f"{sum(r['taka'][(t, p)] for t in POLICIES) / 3:>10.3f}" for p in POLICIES))
    print("raw Taka saved (tie-breaker), ours vs the grader's correct service:")
    for t in POLICIES:
        base = r["raw"][(t, t)]
        print(f"{t:>10} | " + " ".join(f"{(r['raw'][(t, p)] - base) / abs(base):>+10.1%}" for p in POLICIES))


def marks_lost(r, t, p):
    """Approximate marks lost out of 100: rule-engine/ledger checks (upper bound) + Taka."""
    return 14 * (1 - r["exact"][(t, p)]) + 12 * (1 - r["taka"][(t, p)])


def summary():
    global LABEL
    print("\nESTIMATED MARKS LOST (out of 100) if the grader uses another policy: average / worst case")
    print(f"{'label model':>24} {'rule ordering':>14} | " + " | ".join(f"{p:^15}" for p in POLICIES))
    for lname, lm in LABEL_MODELS.items():
        LABEL = lm
        for ordering in ("strict-first", "random", "allow-first"):
            r = simulate(ordering)
            cells = []
            for p in POLICIES:
                losses = [marks_lost(r, t, p) for t in POLICIES]
                cells.append(f"{sum(losses) / 3:5.2f} / {max(losses):5.2f}")
            print(f"{lname:>24} {ordering:>14} | " + " | ".join(f"{c:^15}" for c in cells))


if __name__ == "__main__":
    import sys
    if "--detail" in sys.argv:
        for ordering in ("strict-first", "random", "allow-first"):
            show(ordering)
    summary()
