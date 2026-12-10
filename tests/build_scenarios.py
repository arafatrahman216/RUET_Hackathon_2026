"""Builds tests/edge_nights/*.json: synthetic nights in Night 0 format, focused on edge cases.

    python tests/build_scenarios.py

Every expected value below is worked out BY HAND from the problem documents (never by running
the engine). Each night also carries "compiled": {rule text: compiled rule}, so the engine can be
tested without any LLM. The compiled forms are what each rule means; the texts are only labels.

Rule-combination policy CONFIRMED by the organizers: the strictest matched decision wins
(DECLINE > HOLD > APPROVE) and reason_codes come only from matched rules whose decision is the
winning one (evaluation order; de-duplicated and NONE dropped next to a fraud reason: our choice).
"""
import json
import os

OUT = os.path.join(os.path.dirname(__file__), "edge_nights")
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ts(h, m):
    return f"2026-12-10T{h:02d}:{m:02d}:00+06:00"


def cust(cid, home="Rajshahi", avg=3000):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
            "last_active_days": 1, "avg_monthly_out": avg, "home_geo": home}


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def money(decision, reasons, matched, balance, actions=(), facts=None):
    b = {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
         "actions": list(actions), "balance_after": balance}
    if facts is not None:
        b["facts"] = facts
    return b


def err(code):
    return {"error": code}


def freeze(acct):
    return [{"type": "FREEZE", "account_id": acct}]


class Night:
    def __init__(self, sid, description):
        self.sid = sid
        self.data = {"night": sid, "description": description, "waves": [],
                     "compiled": {}, "deliveries": []}

    def ev(self, seq, typ, t, **fields):
        return {"session_id": self.sid, "seq": seq, "type": typ, "ts": t, "received_at": t, **fields}

    def ruleset(self, version, rules):
        """rules: (id, priority, when, decision, reason, freeze, stop[, enabled])."""
        out = []
        for r in rules:
            rid, prio, when, dec, reason, frz, stop = r[:7]
            enabled = r[7] if len(r) > 7 else True
            text = f"[{self.sid} {version} {rid}] {dec} {reason} freeze={frz} stop={stop}"
            out.append({"id": rid, "priority": prio, "enabled": enabled, "text": text})
            self.data["compiled"][text] = {"when": when, "then": {"decision": dec, "reason": reason,
                                                                  "freeze": frz}, "stop": stop}
        return {"version": version, "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": out}

    def start(self, t, accounts, cap, rules):
        cfg = {"night_start": ts(22, 0), "night_end": "2026-12-11T04:00:00+06:00",
               "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
               "accounts": [{"account_id": a, "customer_id": c, "balance": b} for a, c, b in accounts],
               "rules": rules}
        return self.ev(1, "SESSION_START", t, config=cfg)

    def send(self, event, status, body, note=None, wave="seq", block=None, absent_facts=None, raw=None):
        d = {"wave": wave}
        if block is not None:
            d["block"] = block
        if raw is not None:
            d["raw"] = raw
        else:
            d["event"] = event
        d["status"] = status
        d["body"] = body
        if note:
            d["note"] = note
        if absent_facts:
            d["absent_facts"] = absent_facts
        self.data["deliveries"].append(d)

    def save(self, name):
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=1, ensure_ascii=False)


def transfer(n, seq, t, c, acct, amount, cp, name="Shop", rail="NPSB", first_seen=None,
             device="D-1", geo="Dhaka", memo=None, **extra):
    fields = dict(customer=c, account_id=acct, amount=amount, rail=rail, device_id=device, geo=geo,
                  counterparty={"account_id": cp, "bank": "Some Bank", "name": name, "first_seen": first_seen})
    if memo is not None:
        fields["memo"] = memo
    fields.update(extra)
    return n.ev(seq, "TRANSFER", t, **fields)


# ---------------------------------------------------------------------------------------
def combine_and_stop():
    n = Night("T-COMBINE", "How several matched rules combine; priority + id tie-break; stop as allow-list "
                           "and as escalation cap; freeze from a non-deciding DECLINE rule; disabled rule.")
    C = cust("C-1")
    amt = lambda v: leaf("event.amount", "gte", v)                                   # noqa: E731
    r1 = n.ruleset("R-1", [
        ("C-APPR", 30, leaf("txn.hour", "gte", 0), "APPROVE", "NONE", False, False),
        ("B-DECL", 20, amt(5000), "DECLINE", "ACCOUNT_TAKEOVER", False, False),
        ("Z-OFF", 1, leaf("f.out_count_10m", "gte", 0), "DECLINE", "ACCOUNT_TAKEOVER", True, True, False),
        ("A-HOLD", 10, amt(1000), "HOLD", "MULE_ACTIVITY", False, False),
        ("B-AAA", 20, amt(5000), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
        ("D-ALLOW", 5, leaf("event.counterparty.name", "eq", "Trusted Co"), "APPROVE", "NONE", False, True),
    ])
    n.send(n.start(ts(23, 0), [("A-1", "C-1", 100000)], 10, r1), 200, ACK)
    n.send(transfer(n, 2, ts(23, 0), C, "A-1", 500, "X-1"), 200,
           money("APPROVE", ["NONE"], ["C-APPR"], 99500, facts={"txn.hour": 23}),
           note="only C-APPR matches; disabled Z-OFF's fact must not be echoed",
           absent_facts=["f.out_count_10m"])
    n.send(transfer(n, 3, ts(23, 1), C, "A-1", 2000, "X-1"), 200,
           money("HOLD", ["MULE_ACTIVITY"], ["A-HOLD", "C-APPR"], 97500),
           note="HOLD + later APPROVE: strictest wins; NONE dropped from reasons")
    n.send(transfer(n, 4, ts(23, 2), C, "A-1", 6000, "X-1"), 200,
           money("DECLINE", ["ACCOUNT_TAKEOVER"], ["A-HOLD", "B-AAA", "B-DECL", "C-APPR"], 97500),
           note="tie at 20: B-AAA before B-DECL (codepoint); DECLINE wins; reasons only from DECLINE rules")
    n.send(transfer(n, 5, ts(23, 3), C, "A-1", 6000, "X-2", name="Trusted Co"), 200,
           money("APPROVE", ["NONE"], ["D-ALLOW"], 91500), note="APPROVE + stop acts as an allow-list")
    r2 = n.ruleset("R-2", [
        ("H-STOP", 10, amt(50000), "HOLD", "ACCOUNT_TAKEOVER", False, True),
        ("K-FRZ", 20, amt(3000), "DECLINE", "DORMANT_REACTIVATION", True, False),
        ("L-DEC", 30, amt(3000), "DECLINE", "MULE_ACTIVITY", False, False),
        ("M-NONE", 40, amt(3000), "HOLD", "NONE", False, False),
    ])
    n.send(n.ev(6, "RULES_UPDATE", ts(23, 4), rules=r2), 200, ACK)
    n.send(transfer(n, 7, ts(23, 5), C, "A-1", 60000, "X-1"), 200,
           money("HOLD", ["ACCOUNT_TAKEOVER"], ["H-STOP"], 31500),
           note="HOLD + stop: later DECLINE+freeze rules are never evaluated")
    n.send(transfer(n, 8, ts(23, 6), C, "A-1", 4000, "X-1"), 200,
           money("DECLINE", ["DORMANT_REACTIVATION", "MULE_ACTIVITY"], ["K-FRZ", "L-DEC", "M-NONE"],
                 31500, actions=freeze("A-1")),
           note="freeze because ANY matched DECLINE rule has freeze")
    n.send(n.ev(9, "BILL_PAY", ts(23, 7), customer=C, account_id="A-1", amount=10,
                biller_category="ELECTRICITY"), 200,
           money("DECLINE", ["ACCOUNT_FROZEN"], [], 31500))
    n.send(n.ev(10, "SALARY_CREDIT", ts(23, 8), customer=C, account_id="A-1", amount=1000, source="Acme"),
           200, money("APPROVE", ["NONE"], [], 32500), note="money in is credited even when frozen")
    n.send(n.ev(11, "ANALYST_VERDICT", ts(23, 9), ref_seq=3, verdict="FRAUD"), 200, ACK)
    n.send(n.ev(12, "ANALYST_VERDICT", ts(23, 10), ref_seq=7, verdict="LEGIT"), 200, ACK)
    n.send(n.ev(13, "MFS_CASHOUT", ts(23, 11), customer=C, account_id="A-1", amount=50, agent_id="AG-1",
                geo="Dhaka"), 200,
           money("DECLINE", ["ACCOUNT_FROZEN"], [], 34500),
           note="FRAUD on held seq 3 released 2000; LEGIT on seq 7 captured (no change)")
    n.send(n.ev(14, "SESSION_END", ts(23, 12)), 200, ACK)
    n.save("01_combine_and_stop.json")


# ---------------------------------------------------------------------------------------
def ledger():
    n = Night("T-LEDGER", "Hold capacity per Dhaka hour, INTERNAL credit (approve vs hold), verdict edge "
                          "cases, confirmed-fraud payee, insufficient-funds boundary, facts null on other types.")
    C1, C2 = cust("C-1"), cust("C-2")
    rs = n.ruleset("R-1", [
        ("CF", 0, leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", False, True),
        ("HOLD-ALL", 1, {"all": [leaf("event.amount", "gte", 100), leaf("account.balance", "gte", 0)]},
         "HOLD", "MULE_ACTIVITY", False, False),
    ])
    n.send(n.start(ts(22, 0), [("A-1", "C-1", 10000), ("A-2", "C-2", 0)], 1, rs), 200, ACK)
    n.send(transfer(n, 2, ts(22, 50), C1, "A-1", 3000, "A-2", rail="INTERNAL"), 200,
           money("HOLD", ["MULE_ACTIVITY"], ["HOLD-ALL"], 7000,
                 facts={"counterparty.confirmed_fraud": False, "account.balance": 10000}),
           note="held INTERNAL transfer does not credit A-2 yet")
    n.send(transfer(n, 3, ts(22, 55), C1, "A-1", 1000, "A-2", rail="INTERNAL"), 200,
           money("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["HOLD-ALL"], 6000,
                 facts={"counterparty.confirmed_fraud": False, "account.balance": 7000}),
           note="capacity 1 for the 22:00 hour already used; approved INTERNAL credits A-2 now")
    n.send(transfer(n, 4, ts(23, 0), C2, "A-2", 500, "X-5"), 200,
           money("HOLD", ["MULE_ACTIVITY"], ["HOLD-ALL"], 500,
                 facts={"counterparty.confirmed_fraud": False, "account.balance": 1000}),
           note="new hour, capacity available again; A-2 had 1000 from the approved INTERNAL")
    n.send(n.ev(5, "ANALYST_VERDICT", ts(23, 1), ref_seq=2, verdict="LEGIT"), 200, ACK)
    n.send(n.ev(6, "ANALYST_VERDICT", ts(23, 2), ref_seq=2, verdict="FRAUD"), 200, ACK)
    n.send(n.ev(7, "ANALYST_VERDICT", ts(23, 3), ref_seq=3, verdict="FRAUD"), 200, ACK)
    n.send(n.ev(8, "ANALYST_VERDICT", ts(23, 4), ref_seq=1, verdict="FRAUD"), 200, ACK)
    n.send(n.ev(9, "ANALYST_VERDICT", ts(23, 5), ref_seq=50, verdict="FRAUD"), 200, ACK)
    n.send(n.ev(10, "BILL_PAY", ts(23, 6), customer=C2, account_id="A-2", amount=4000,
                biller_category="GAS"), 200,
           money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 3500),
           note="A-2 = 500 + 3000 credited by LEGIT on the held INTERNAL seq 2; second verdict did nothing")
    n.send(n.ev(11, "BILL_PAY", ts(23, 7), customer=C2, account_id="A-2", amount=3500,
                biller_category="GAS"), 200,
           money("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["HOLD-ALL"], 0,
                 facts={"counterparty.confirmed_fraud": None, "account.balance": 3500}),
           note="balance equal to amount is enough; confirmed_fraud is null on a bill payment")
    n.send(n.ev(12, "ANALYST_VERDICT", ts(23, 8), ref_seq=4, verdict="FRAUD"), 200, ACK)
    n.send(n.ev(13, "CARD_TXN", ts(23, 9), customer=C2, account_id="A-2", amount=50, card_id="K-2",
                merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="POS"), 200,
           money("APPROVE", ["NONE"], [], 450,
                 facts={"counterparty.confirmed_fraud": None, "account.balance": 500}),
           note="FRAUD on held seq 4 released 500 to A-2")
    n.send(transfer(n, 14, ts(23, 10), C1, "A-1", 10, "A-2", rail="INTERNAL"), 200,
           money("DECLINE", ["MULE_ACTIVITY"], ["CF"], 6000,
                 facts={"counterparty.confirmed_fraud": True, "account.balance": 6000}),
           note="FRAUD verdict on a transfer to A-2 marks A-2 as a fraudster, whatever was decided")
    n.send(n.ev(15, "REMITTANCE_IN", ts(23, 11), customer=C1, account_id="A-1", amount=1,
                source_country="MY"), 200, money("APPROVE", ["NONE"], [], 6001))
    n.send(n.ev(16, "SESSION_END", ts(23, 12)), 200, ACK)
    n.save("02_ledger.json")


# ---------------------------------------------------------------------------------------
def delivery():
    n = Night("T-DELIVERY", "Duplicates, PAYLOAD_MISMATCH, an invalid event that never becomes valid (gap "
                            "timeout), STALE_SEQ for its late copy, an out-of-order wave, every 400 code.")
    C = cust("C-1")
    rs = n.ruleset("R-1", [
        ("FL", 1, leaf("f.failed_logins_30m", "gte", 2), "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ])
    start = n.start(ts(22, 0), [("A-1", "C-1", 10000)], 5, rs)
    n.send(start, 200, ACK)
    n.send(start, 200, ACK, note="duplicate SESSION_START")
    n.send(n.ev(2, "LOGIN", ts(23, 0), customer=C, device_id="D-1", geo="Dhaka", success=False), 200, ACK)
    n.send(n.ev(3, "LOGIN", ts(23, 1), customer=C, geo="Dhaka", success=False), 400, err("MISSING_FIELD"),
           note="invalid: does not take seq 3's turn")
    seq4 = transfer(n, 4, ts(23, 5), C, "A-1", 100, "X-1")
    n.send(seq4, 200, money("APPROVE", ["NONE"], [], 9900, facts={"f.failed_logins_30m": 1}),
           note="waits gap_timeout_ms, gives up seq 3; the lost login is not in history")
    n.send(n.ev(3, "LOGIN", ts(23, 1), customer=C, device_id="D-1", geo="Dhaka", success=False),
           409, err("STALE_SEQ"), note="late copy of a given-up slot")
    n.send(seq4, 200, money("APPROVE", ["NONE"], [], 9900, facts={"f.failed_logins_30m": 1}),
           note="exact duplicate gets the stored answer")
    n.send(dict(seq4, amount=999), 409, err("PAYLOAD_MISMATCH"))
    n.send(dict(seq4, received_at="2026-12-10T23:05:09+06:00"), 200,
           money("APPROVE", ["NONE"], [], 9900),
           note="POLICY: received_at is network metadata, ignored when matching duplicates")
    n.data["waves"].append({"kind": "ooo", "order": [6, 5]})
    n.send(n.ev(5, "LOGIN", ts(23, 6), customer=C, device_id="D-1", geo="Dhaka", success=False), 200, ACK,
           wave="ooo", block=0)
    n.send(transfer(n, 6, ts(23, 7), C, "A-1", 200, "X-1"), 200,
           money("HOLD", ["ACCOUNT_TAKEOVER"], ["FL"], 9700, facts={"f.failed_logins_30m": 2}),
           wave="ooo", block=0, note="seq 6 arrives first, must wait for seq 5")
    n.send(None, 400, err("MALFORMED_JSON"), raw="{not json")
    n.send(None, 400, err("MALFORMED_JSON"), raw="[1, 2]")
    good7 = transfer(n, 7, ts(23, 8), C, "A-1", 50, "X-1")
    bad = lambda **kw: {**good7, **kw}                                                 # noqa: E731
    cp = good7["counterparty"]
    n.send(bad(amount=0), 400, err("INVALID_FIELD"))
    n.send(bad(amount=10.5), 400, err("INVALID_FIELD"))
    n.send(bad(amount=True), 400, err("INVALID_FIELD"), note="a boolean is not an integer")
    n.send(bad(amount=None), 400, err("MISSING_FIELD"), note="null counts as missing")
    n.send(bad(type="WIRE"), 400, err("UNKNOWN_TYPE"))
    n.send(bad(account_id="A-404"), 400, err("UNKNOWN_ACCOUNT"))
    n.send(bad(rail="INTERNAL", counterparty={**cp, "account_id": "A-404"}), 400, err("UNKNOWN_ACCOUNT"))
    n.send(bad(session_id="T-NOPE"), 400, err("UNKNOWN_SESSION"))
    n.send(bad(counterparty={k: v for k, v in cp.items() if k != "first_seen"}), 400, err("MISSING_FIELD"),
           note="first_seen key is required even though it may be null")
    n.send(bad(counterparty={**cp, "first_seen": "10-12-2026"}), 400, err("INVALID_FIELD"))
    n.send(bad(ts="2026-12-10T23:08:00Z"), 400, err("INVALID_FIELD"))
    n.send(bad(customer={**C, "segment": "VIP"}), 400, err("INVALID_FIELD"))
    n.send(bad(rail="SWIFT"), 400, err("INVALID_FIELD"))
    n.send({k: v for k, v in good7.items() if k != "seq"}, 400, err("MISSING_FIELD"))
    n.send(dict(good7, memo=None), 200,
           money("HOLD", ["ACCOUNT_TAKEOVER"], ["FL"], 9650, facts={"f.failed_logins_30m": 2}),
           note="memo null is allowed; none of the invalid copies changed state")
    n.send(n.ev(8, "SESSION_END", ts(23, 9)), 200, ACK)
    n.save("03_delivery.json")


# ---------------------------------------------------------------------------------------
PROBE = ["f.failed_logins_60m", "f.failed_logins_30m", "f.mins_since_fail", "f.mins_since_login",
         "f.mins_since_sim_swap", "f.mins_since_reset", "f.last_reset_method", "f.mins_since_device_change",
         "f.new_device", "counterparty.mins_since_beneficiary_add", "f.out_count_10m", "f.out_count_30m",
         "f.out_sum_15m", "f.out_sum_30m_inc", "f.mins_since_out", "f.card_30m", "f.card_cnt_5m",
         "f.small_card_10m", "f.card_max_30m", "f.card_max_120m", "f.dev_big_60m", "f.dev_people_60m",
         "f.devices_60m", "f.senders_15m", "f.payers_60m", "f.out_new_sum_90m", "f.last_out_memo",
         "f.last_memo", "f.cash_max_45m", "f.agents_90m", "f.cust_amt_60m", "f.tr_max_60m", "txn.hour",
         "txn.geo_is_home", "txn.amount_pct_of_monthly_avg", "account.balance", "counterparty.is_new",
         "counterparty.first_seen_days", "counterparty.confirmed_fraud"]


def features():
    n = Night("T-FEATURES", "A never-matching probe rule reads ~40 facts so every value is echoed; windows "
                            "with both ends included, keys, current-event inclusion, null when not applicable.")
    C1, C2 = cust("C-1"), cust("C-2")
    probe = {"all": [leaf(k, "eq", "__never__") for k in PROBE] + [leaf("undefined.risk_score", "gte", 1)]}
    rs = n.ruleset("R-1", [("PROBE", 1, probe, "HOLD", "ACCOUNT_TAKEOVER", False, False)])
    n.send(n.start(ts(21, 0), [("A-1", "C-1", 50000), ("A-2", "C-2", 5000)], 10, rs), 200, ACK)
    n.send(n.ev(2, "LOGIN", ts(22, 0), customer=C1, device_id="D-1", geo="Dhaka", success=False), 200, ACK)
    n.send(n.ev(3, "LOGIN", ts(22, 10), customer=C1, device_id="D-1", geo="Dhaka", success=True), 200, ACK)
    n.send(n.ev(4, "SIM_SWAP", ts(22, 20), customer=C1), 200, ACK)
    n.send(n.ev(5, "PASSWORD_RESET", ts(22, 25), customer=C1, device_id="D-1", method="CALL_CENTER"), 200, ACK)
    n.send(n.ev(6, "DEVICE_CHANGE", ts(22, 30), customer=C1, old_device_id="D-0", new_device_id="D-1"), 200, ACK)
    n.send(n.ev(7, "BENEFICIARY_ADD", ts(22, 31), customer=C1,
                beneficiary={"account_id": "X-9", "bank": "Other Bank", "name": "Rakib"}), 200, ACK)
    card = dict(customer=C1, account_id="A-1", card_id="K-1",
                merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE")
    n.send(n.ev(8, "CARD_TXN", ts(22, 40), amount=50, **card), 200, money("APPROVE", ["NONE"], [], 49950))
    n.send(n.ev(9, "CARD_TXN", ts(22, 45), amount=80, **card), 200, money("APPROVE", ["NONE"], [], 49870))
    n.send(n.ev(10, "MFS_CASHOUT", ts(22, 50), customer=C1, account_id="A-1", amount=12000, agent_id="AG-1",
                geo="Dhaka", memo="Cash"), 200, money("APPROVE", ["NONE"], [], 37870))
    n.send(transfer(n, 11, ts(22, 55), C2, "A-2", 700, "X-9"), 200, money("APPROVE", ["NONE"], [], 4300))
    n.send(transfer(n, 12, ts(23, 0), C1, "A-1", 1000, "X-9", geo="Rajshahi", memo="rent"), 200,
           money("APPROVE", ["NONE"], [], 36870, facts={
               "f.failed_logins_60m": 1, "f.failed_logins_30m": 0, "f.mins_since_fail": 60,
               "f.mins_since_login": 50, "f.mins_since_sim_swap": 40, "f.mins_since_reset": 35,
               "f.last_reset_method": "CALL_CENTER", "f.mins_since_device_change": 30, "f.new_device": "D-1",
               "counterparty.mins_since_beneficiary_add": 29, "f.out_count_10m": 1, "f.out_count_30m": 3,
               "f.out_sum_15m": 12080, "f.out_sum_30m_inc": 13130, "f.mins_since_out": 10,
               "f.card_30m": None, "f.card_cnt_5m": None, "f.small_card_10m": None, "f.card_max_30m": None,
               "f.card_max_120m": None, "f.dev_big_60m": 0, "f.dev_people_60m": 2, "f.devices_60m": 1,
               "f.senders_15m": 2, "f.payers_60m": 1, "f.out_new_sum_90m": 0, "f.last_out_memo": "Cash",
               "f.last_memo": None, "f.cash_max_45m": 12000, "f.agents_90m": 1, "f.cust_amt_60m": 0,
               "f.tr_max_60m": None, "txn.hour": 23, "txn.geo_is_home": True,
               "txn.amount_pct_of_monthly_avg": 33, "account.balance": 37870, "counterparty.is_new": True,
               "counterparty.first_seen_days": None, "counterparty.confirmed_fraud": False}),
           note="window edges: the 22:00 failed login is inside [22:00, 23:00]; MFS has no device_id")
    n.send(n.ev(13, "CARD_TXN", ts(23, 5), amount=90, **card), 200,
           money("APPROVE", ["NONE"], [], 36780, facts={
               "f.card_30m": 2, "f.card_cnt_5m": 0, "f.small_card_10m": 0, "f.card_max_30m": 80,
               "f.card_max_120m": 90, "txn.amount_pct_of_monthly_avg": 3, "account.balance": 36870,
               "txn.hour": 23, "txn.geo_is_home": None, "counterparty.is_new": None, "f.out_count_10m": 1,
               "f.mins_since_out": 5, "f.dev_people_60m": None, "f.mins_since_sim_swap": 45,
               "f.senders_15m": None, "counterparty.confirmed_fraud": None}),
           note="card features; transfer-only facts and device features are null on a card payment")
    n.send(n.ev(14, "SESSION_END", ts(23, 10)), 200, ACK)
    n.save("04_features.json")


# ---------------------------------------------------------------------------------------
def operators():
    n = Night("T-OPERATORS", "Operator semantics: missing facts, not over a missing leaf, strict types, "
                             "empty all/any, not_in [], contains_any with case / Bangla / NFC / empty string, "
                             "64-bit numbers. All rules APPROVE so matched_rules shows exactly what matched.")
    C = cust("C-1")
    a = lambda rid, prio, when: (rid, prio, when, "APPROVE", "NONE", False, False)    # noqa: E731
    rs = n.ruleset("R-1", [
        a("O01", 1, {"not": leaf("event.memo", "neq", "x")}),
        a("O02", 2, leaf("event.memo", "is_missing")),
        a("O03", 3, leaf("counterparty.is_new", "eq", 1)),
        a("O04", 4, leaf("event.memo", "contains_any", ["ক্যাশ", "CASH"])),
        a("O05", 5, {"all": []}),
        a("O06", 6, {"any": []}),
        a("O07", 7, leaf("event.rail", "not_in", [])),
        a("O08", 8, leaf("event.amount", "lt", 9007199254740993)),
        a("O09", 9, leaf("event.memo", "contains_any", [""])),
        a("O10", 10, leaf("event.amount", "in", ["100"])),
        a("O11", 11, leaf("txn.geo_is_home", "neq", True)),
        a("O12", 12, leaf("event.memo", "contains_any", ["CAFÉ"])),
    ])
    n.send(n.start(ts(22, 0), [("A-1", "C-1", 100000)], 100, rs), 200, ACK)
    n.send(transfer(n, 2, ts(23, 0), C, "A-1", 100, "X-1", geo="Rajshahi"), 200,
           money("APPROVE", ["NONE"], ["O01", "O02", "O05", "O07", "O08"], 99900,
                 facts={"txn.geo_is_home": True, "counterparty.is_new": True}),
           note="memo missing: neq false, not -> true; is_missing true; contains_any false")
    n.send(n.ev(3, "MFS_CASHOUT", ts(23, 1), customer=C, account_id="A-1", amount=100, agent_id="AG-1",
                geo="Dhaka", memo="টাকা ক্যাশ"), 200,
           money("APPROVE", ["NONE"], ["O04", "O05", "O08", "O09", "O11"], 99800,
                 facts={"txn.geo_is_home": False, "counterparty.is_new": None}),
           note="no rail on MFS: not_in [] is false on a missing fact")
    n.send(transfer(n, 4, ts(23, 2), C, "A-1", 100, "X-1", first_seen="2025-01-01", memo="Send CASH Café"),
           200, money("APPROVE", ["NONE"], ["O04", "O05", "O07", "O08", "O09", "O11", "O12"], 99700,
                      facts={"txn.geo_is_home": False, "counterparty.is_new": False}),
           note="case-insensitive + NFC: 'Cafe' + combining accent matches 'CAFÉ'")
    n.send(n.ev(5, "CARD_TXN", ts(23, 3), customer=C, account_id="A-1", amount=100, card_id="K-1",
                merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="POS"), 200,
           money("APPROVE", ["NONE"], ["O01", "O02", "O05", "O08"], 99600,
                 facts={"txn.geo_is_home": None, "counterparty.is_new": None}))
    n.send(n.ev(6, "SESSION_END", ts(23, 4)), 200, ACK)
    n.save("05_operators.json")


def reasons_none():
    n = Night("T-NONE", "Organizer clarification: when several reason codes include NONE, NONE is left out. "
                        "Also: reasons only from rules with the winning decision, NONE first or last.")
    C = cust("C-1")
    amt = lambda v: leaf("event.amount", "gte", v)                                   # noqa: E731
    rs = n.ruleset("R-1", [
        ("H-NONE", 10, amt(100), "HOLD", "NONE", False, False),              # NONE first
        ("H-MULE", 20, amt(100), "HOLD", "MULE_ACTIVITY", False, False),
        ("H-ATO", 30, amt(5000), "HOLD", "ACCOUNT_TAKEOVER", False, False),
        ("H-NONE2", 40, amt(5000), "HOLD", "NONE", False, False),            # NONE last
        ("A-NONE", 50, amt(1), "APPROVE", "NONE", False, False),
    ])
    n.send(n.start(ts(22, 0), [("A-1", "C-1", 100000)], 10, rs), 200, ACK)
    n.send(transfer(n, 2, ts(23, 0), C, "A-1", 50, "X-1"), 200,
           money("APPROVE", ["NONE"], ["A-NONE"], 99950),
           note="only an APPROVE/NONE rule: nothing to report -> [NONE]")
    n.send(transfer(n, 3, ts(23, 1), C, "A-1", 200, "X-1"), 200,
           money("HOLD", ["MULE_ACTIVITY"], ["H-NONE", "H-MULE", "A-NONE"], 99750),
           note="HOLD/NONE then HOLD/MULE: NONE dropped")
    n.send(transfer(n, 4, ts(23, 2), C, "A-1", 6000, "X-1"), 200,
           money("HOLD", ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"], ["H-NONE", "H-MULE", "H-ATO", "H-NONE2", "A-NONE"], 93750),
           note="two fraud reasons in evaluation order, NONE (first and last) dropped")
    n.send(n.ev(5, "SESSION_END", ts(23, 3)), 200, ACK)
    n.save("07_reasons_none.json")


def rush():
    n = Night("T-RUSH", "Rush hour: 30 withdrawals from one account arrive at once in shuffled order; "
                        "only the first 10 by seq fit the balance. Empty ruleset: the default applies.")
    C = cust("C-1")
    rs = n.ruleset("R-1", [])
    n.send(n.start(ts(22, 0), [("A-1", "C-1", 1000)], 5, rs), 200, ACK)
    seqs = list(range(2, 32))
    order = [seqs[(i * 7) % 30] for i in range(30)]          # a fixed shuffle (7 and 30 are coprime)
    n.data["waves"].append({"kind": "ooo", "order": order})
    for seq in seqs:
        ok = seq <= 11
        n.send(n.ev(seq, "MFS_CASHOUT", ts(23, seq), customer=C, account_id="A-1", amount=100,
                    agent_id="AG-1", geo="Dhaka"), 200,
               money("APPROVE", ["NONE"], [], 1000 - 100 * (seq - 1)) if ok
               else money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 0),
               wave="ooo", block=0)
    n.send(n.ev(32, "SESSION_END", ts(23, 40)), 200, ACK)
    n.save("06_rush.json")


if __name__ == "__main__":
    combine_and_stop()
    ledger()
    delivery()
    features()
    operators()
    reasons_none()
    rush()
    print("scenarios written to", OUT)
