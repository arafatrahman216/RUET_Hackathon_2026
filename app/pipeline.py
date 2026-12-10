"""Processing one event that is next in seq order (Problem Statement §10).

Called only while the session lock is held, so every step below is atomic per night.
"""
from app import config
from app.constants import ACK, MONEY_IN, MONEY_OUT
from app.features import FactContext
from app.rules.compiler import CompiledRule
from app.rules.evaluator import evaluate
from app.session import Hold, Session

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


# --- step 4: rule engine ---------------------------------------------------------------
def combine(matched: list[CompiledRule]) -> tuple[str, list[str]]:
    """Final decision and reason_codes from the matched rules (in evaluation order).

    CONFIRMED by the organizers (10 Dec 2026):
      - the strictest matched decision wins: DECLINE > HOLD > APPROVE (RULE_COMBINE=severity);
      - reason_codes come ONLY from matched rules whose decision is the winning decision.
    Not specified, kept as before: evaluation order, de-duplicated, NONE dropped when a
    fraud reason is present (NONE means "nothing to report").
    RULE_COMBINE=last|first remain only as switches; severity is the confirmed policy.
    """
    if config.RULE_COMBINE == "last":
        decision = matched[-1].decision
    elif config.RULE_COMBINE == "first":
        decision = matched[0].decision
    else:
        decision = max((r.decision for r in matched), key=SEVERITY.__getitem__)
    reasons: list[str] = []
    for r in matched:
        if r.decision == decision and r.reason not in reasons:
            reasons.append(r.reason)
    if len(reasons) > 1 and "NONE" in reasons:
        reasons.remove("NONE")
    return decision, reasons


def run_rules(session: Session, ctx: FactContext) -> tuple[str, list[str], list[CompiledRule]]:
    rs = session.ruleset
    matched: list[CompiledRule] = []
    for rule in rs.rules:                             # sorted (priority, id); enabled only
        if evaluate(rule.when, ctx.get):
            matched.append(rule)
            if rule.stop:
                break
    if not matched:
        return rs.default["decision"], [rs.default["reason"]], []
    decision, reasons = combine(matched)
    return decision, reasons, matched


# --- money events ------------------------------------------------------------------------
def _resp(decision, reasons, balance, explanation, matched=(), actions=(), facts=None) -> dict:
    body = {"decision": decision, "reason_codes": list(reasons), "matched_rules": list(matched),
            "actions": list(actions), "balance_after": balance, "explanation": explanation}
    if facts is not None:
        body["facts"] = facts
    return body


def process_money(s: Session, ev: dict) -> dict:
    acct = s.accounts[ev["account_id"]]
    amount = ev["amount"]

    # 1. money coming in: always credited, even into a frozen account
    if ev["type"] in MONEY_IN:
        acct.balance += amount
        return _resp("APPROVE", ["NONE"], acct.balance, f"{ev['type']} of {amount} credited; no rules.")
    # 2. frozen
    if acct.frozen:
        return _resp("DECLINE", ["ACCOUNT_FROZEN"], acct.balance, f"Account {acct.account_id} is frozen.")
    # 3. funds
    if acct.balance < amount:
        return _resp("DECLINE", ["INSUFFICIENT_FUNDS"], acct.balance,
                     f"Available balance {acct.balance} is lower than amount {amount}.")

    # 4. rule engine. Facts are captured now, before any money moves.
    ctx = FactContext(s, ev)
    decision, reasons, matched = run_rules(s, ctx)
    facts = ctx.as_json(s.ruleset.facts_read())
    matched_ids = [r.id for r in matched]
    why = f"{decision} by {', '.join(matched_ids)}" if matched else f"{decision} by default (no rule matched)"

    # 5. hold capacity: per Dhaka-clock hour of the event's ts; only final HOLDs count
    if decision == "HOLD":
        hour = ev["ts"][:13]
        if s.holds_per_hour.get(hour, 0) >= s.config["hold_capacity_per_hour"]:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            why += "; hold capacity for this hour used up, approved"
        else:
            s.holds_per_hour[hour] = s.holds_per_hour.get(hour, 0) + 1

    # 6. freeze
    actions = []
    if decision == "DECLINE" and any(r.decision == "DECLINE" and r.freeze for r in matched):
        acct.frozen = True
        actions = [{"type": "FREEZE", "account_id": acct.account_id}]
        why += "; account frozen"

    # 7. apply the money effect
    internal_to = (ev["counterparty"]["account_id"]
                   if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" else None)
    if decision == "APPROVE":
        acct.balance -= amount
        if internal_to:
            s.accounts[internal_to].balance += amount
    elif decision == "HOLD":
        acct.balance -= amount                         # reserved
        s.holds[ev["seq"]] = Hold(ev["seq"], acct.account_id, amount, internal_to)

    fact_txt = ", ".join(f"{k}={v}" for k, v in facts.items())
    return _resp(decision, reasons, acct.balance, f"{why}; facts: {fact_txt}.",
                 matched_ids, actions, facts)


# --- analyst verdicts (§10.4) ------------------------------------------------------------
def process_verdict(s: Session, ev: dict) -> None:
    ref = ev["ref_seq"]
    hold = s.holds.get(ref)                            # exists only if our stored decision was HOLD
    if hold and hold.open:
        hold.open = False
        if ev["verdict"] == "FRAUD":
            s.accounts[hold.account_id].balance += hold.amount        # released
        elif hold.internal_to:
            s.accounts[hold.internal_to].balance += hold.amount       # captured + credited
    if ev["verdict"] == "FRAUD":
        target = s.processed.get(ref)                  # None if never processed / given up / future
        if target and target["type"] == "TRANSFER":
            s.confirmed_fraud_payees.add(target["counterparty"]["account_id"])


def process(s: Session, ev: dict) -> dict:
    t = ev["type"]
    if t in MONEY_IN or t in MONEY_OUT:
        return process_money(s, ev)
    if t == "ANALYST_VERDICT":
        process_verdict(s, ev)
    return dict(ACK)
