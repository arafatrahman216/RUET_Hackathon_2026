"""Builders for synthetic nights. Every expected answer in scenarios.py is worked out by
hand from the spec (Problem Statement + Rule Language), never by running the service."""
from datetime import datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))
BASE = datetime(2026, 12, 10, 21, 0, 0, tzinfo=DHAKA)
NOMEMO = object()

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def T(m: int, s: int = 0) -> str:
    """Timestamp m minutes (+ s seconds) after 21:00 Dhaka."""
    return (BASE + timedelta(minutes=m, seconds=s)).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def C(acct: str, **over) -> dict:
    c = {"id": "C-" + acct[2:], "segment": "SALARIED", "age_band": "26-35",
         "account_age_days": 1000, "last_active_days": 1, "avg_monthly_out": 30000,
         "home_geo": "Rajshahi"}
    c.update(over)
    return c


def ev(sid, seq, typ, ts, **f) -> dict:
    return {"session_id": sid, "seq": seq, "type": typ, "ts": ts, "received_at": ts, **f}


# --- rulesets -----------------------------------------------------------------------
def rule(rid, prio, text, enabled=True):
    return {"id": rid, "priority": prio, "enabled": enabled, "text": text}


def ruleset(rules, default=("APPROVE", "NONE"), version="T"):
    return {"version": version, "default": {"decision": default[0], "reason": default[1]},
            "rules": rules}


def start(sid, accounts, rules, cap=5, gap=1500, ts=None):
    """accounts: list of (account_id, balance)."""
    return ev(sid, 1, "SESSION_START", ts or T(0), config={
        "night_start": T(0), "night_end": T(420), "hold_capacity_per_hour": cap,
        "gap_timeout_ms": gap,
        "accounts": [{"account_id": a, "customer_id": "C-" + a[2:], "balance": b} for a, b in accounts],
        "rules": rules})


def rules_update(sid, seq, ts, rs):
    return ev(sid, seq, "RULES_UPDATE", ts, rules=rs)


def end(sid, seq, ts):
    return ev(sid, seq, "SESSION_END", ts)


# --- events -------------------------------------------------------------------------
def transfer(sid, seq, ts, acct, amount, cp="X-1", first_seen=None, rail="NPSB", device="D-1",
             geo="Dhaka", memo=NOMEMO, cust=None):
    e = ev(sid, seq, "TRANSFER", ts, customer=cust or C(acct), account_id=acct, amount=amount,
           rail=rail, device_id=device, geo=geo,
           counterparty={"account_id": cp, "bank": "Other Bank", "name": "Payee " + cp,
                         "first_seen": first_seen})
    if memo is not NOMEMO:
        e["memo"] = memo
    return e


def cashout(sid, seq, ts, acct, amount, agent="AG-1", geo="Dhaka", memo=NOMEMO):
    e = ev(sid, seq, "MFS_CASHOUT", ts, customer=C(acct), account_id=acct, amount=amount,
           agent_id=agent, geo=geo)
    if memo is not NOMEMO:
        e["memo"] = memo
    return e


def bill(sid, seq, ts, acct, amount, cat="ELECTRICITY"):
    return ev(sid, seq, "BILL_PAY", ts, customer=C(acct), account_id=acct, amount=amount,
              biller_category=cat)


def card(sid, seq, ts, acct, amount, card_id="K-1", mode="POS"):
    return ev(sid, seq, "CARD_TXN", ts, customer=C(acct), account_id=acct, amount=amount,
              card_id=card_id, merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
              entry_mode=mode)


def salary(sid, seq, ts, acct, amount):
    return ev(sid, seq, "SALARY_CREDIT", ts, customer=C(acct), account_id=acct, amount=amount,
              source="Acme Ltd")


def remit(sid, seq, ts, acct, amount):
    return ev(sid, seq, "REMITTANCE_IN", ts, customer=C(acct), account_id=acct, amount=amount,
              source_country="AE")


def login(sid, seq, ts, acct, device, success, geo="Dhaka"):
    return ev(sid, seq, "LOGIN", ts, customer=C(acct), device_id=device, geo=geo, success=success)


def sim_swap(sid, seq, ts, acct):
    return ev(sid, seq, "SIM_SWAP", ts, customer=C(acct))


def verdict(sid, seq, ts, ref, v):
    return ev(sid, seq, "ANALYST_VERDICT", ts, ref_seq=ref, verdict=v)


# --- expected bodies and compiled rules ----------------------------------------------
def money(decision, reasons, matched, balance, actions=(), facts=None):
    b = {"decision": decision, "reason_codes": list(reasons), "matched_rules": list(matched),
         "actions": list(actions), "balance_after": balance}
    if facts is not None:
        b["facts"] = facts
    return b


def freeze(acct):
    return [{"type": "FREEZE", "account_id": acct}]


def L(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def R(when, decision, reason, stop, freeze=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze},
            "stop": stop}


def ALL(*c):
    return {"all": list(c)}


def ANY(*c):
    return {"any": list(c)}


def NOT(c):
    return {"not": c}


def step(event, status, body, dim, note="", assume=(), raw=None, min_ms=None, max_ms=None):
    """assume: graded fields whose expected value rests on an assumption the docs leave open."""
    return {"event": event, "raw": raw, "status": status, "body": body, "dim": dim, "note": note,
            "assume": list(assume), "min_ms": min_ms, "max_ms": max_ms}


def group(steps, order=None, stagger_ms=50):
    """Sent concurrently; `order` = indexes into steps giving the send order."""
    return {"group": steps, "order": order or list(range(len(steps))), "stagger_ms": stagger_ms}


def sleep(ms):
    return {"sleep_ms": ms}
