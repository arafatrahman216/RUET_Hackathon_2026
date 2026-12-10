"""Edge-case nights. Each scenario: name, desc, compiled (rule text -> compiled rule, injected
into the compiler cache so the offline run does not depend on the LLM), steps.

Expected answers were derived by hand from the spec. Where the docs leave a point open, the
field is listed in `assume` and reported separately.
"""
import json
import random
from pathlib import Path

from tests.helpers import (ACK, ALL, ANY, NOT, L, R, T, bill, card, cashout, end, freeze, group,
                           login, money, remit, rule, rules_update, ruleset, salary, sim_swap,
                           sleep, start, step, transfer, verdict)

ROOT = Path(__file__).resolve().parent.parent

OUT = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"
TXT = {
    "amt5000_dec_ses_stop": "If the amount is 5000 Taka or more, decline it as a social engineering scam and don't check any further rules.",
    "amt1000_hold_mule_cont": "If the amount is 1000 Taka or more, hold it for the analysts as mule activity and keep checking the rest.",
    "out10_dec_ato_freeze": f"If the account has already sent 1 or more {OUT} in the 10 minutes before this one, decline it as an account takeover, freeze the account, and don't check any further rules.",
    "hour_approve_cont": "If the hour a clock in Dhaka showed when this happened is 0 or more, approve it with no fraud reason and keep checking the rest.",
    "amt_huge_dec": "If the amount is more than 1000000 Taka, decline it as mule activity and don't check any further rules.",
    "confirmed_fraud": "If the bank's analysts have confirmed this payee as a fraudster (true), decline it as mule activity, freeze the account, and don't check any further rules.",
    "amt1000_hold_ses_stop": "If the amount is 1000 Taka or more, hold it for the analysts as a social engineering scam and don't check any further rules.",
    "out10_ge2_ato": f"If the account has already sent 2 or more {OUT} in the 10 minutes before this one, decline it as an account takeover and don't check any further rules.",
    "out10_ge2_ct": f"Decline it as card testing and don't check any further rules when this account has already made 2 or more {OUT} in the 10 minutes before this one.",
    "old_hold": "If the amount is 1000 Taka or more, hold it for the analysts as mule activity and don't check any further rules.",
    "new_decline": "Decline it as mule activity when the amount is at least 1000 Taka, and don't check any further rules.",
    "geo_home_hold": "If the payment was made from the customer's usual city or district (true), hold it for the analysts as a social engineering scam and keep checking the rest.",
}
COMPILED = {
    TXT["amt5000_dec_ses_stop"]: R(L("event.amount", "gte", 5000), "DECLINE", "SOCIAL_ENGINEERING_SCAM", True),
    TXT["amt1000_hold_mule_cont"]: R(L("event.amount", "gte", 1000), "HOLD", "MULE_ACTIVITY", False),
    TXT["out10_dec_ato_freeze"]: R(L("f.out_count_10m", "gte", 1), "DECLINE", "ACCOUNT_TAKEOVER", True, True),
    TXT["hour_approve_cont"]: R(L("txn.hour", "gte", 0), "APPROVE", "NONE", False),
    TXT["amt_huge_dec"]: R(L("event.amount", "gt", 1000000), "DECLINE", "MULE_ACTIVITY", True),
    TXT["confirmed_fraud"]: R(L("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", True, True),
    TXT["amt1000_hold_ses_stop"]: R(L("event.amount", "gte", 1000), "HOLD", "SOCIAL_ENGINEERING_SCAM", True),
    TXT["out10_ge2_ato"]: R(L("f.out_count_10m", "gte", 2), "DECLINE", "ACCOUNT_TAKEOVER", True),
    TXT["out10_ge2_ct"]: R(L("f.out_count_10m", "gte", 2), "DECLINE", "CARD_TESTING", True),
    TXT["old_hold"]: R(L("event.amount", "gte", 1000), "HOLD", "MULE_ACTIVITY", True),
    TXT["new_decline"]: R(L("event.amount", "gte", 1000), "DECLINE", "MULE_ACTIVITY", True),
    TXT["geo_home_hold"]: R(L("txn.geo_is_home", "eq", True), "HOLD", "SOCIAL_ENGINEERING_SCAM", False),
}

SCENARIOS: list[dict] = []


def scenario(name, desc, steps, offline_only=False, compiled=None):
    SCENARIOS.append({"name": name, "desc": desc, "steps": steps, "offline_only": offline_only,
                      "compiled": {**COMPILED, **(compiled or {})}})


# =====================================================================================
# 0. Night 0 (official practice night) — must match field for field
# =====================================================================================
def _night0():
    night = json.load(open(ROOT / "problem_set" / "Night_Watch_Night_0.json", encoding="utf-8"))
    waves = [w for w in night["waves"] if w["kind"] == "ooo"]
    steps, i, ds = [], 0, night["deliveries"]
    while i < len(ds):
        d = ds[i]
        mk = lambda d: step(d["event"], d["status"], d["body"],  # noqa: E731
                            "Out-of-order" if d["wave"] == "ooo" else "Rule engine")
        if d["wave"] == "ooo":
            block = [x for x in ds[i:] if x["wave"] == "ooo" and x.get("block") == d.get("block")]
            seqs = [x["event"]["seq"] for x in block]
            order = [seqs.index(s) for s in waves[d.get("block", 0)]["order"]]
            steps.append(group([mk(x) for x in block], order))
            i += len(block)
        else:
            steps.append(mk(d))
            i += 1
    return steps


scenario("N0 Night 0 baseline", "Official P-03 night: OOO wave, RULES_UPDATE, HOLD by R-ATO-03.", _night0())

# =====================================================================================
# 1. Ledger: credits, funds, exact balance, INTERNAL credit, money-in, non-money ACK
# =====================================================================================
S = "T-LEDGER"
scenario("L1 Ledger basics", "Credits, insufficient funds, exact-balance debit, INTERNAL credits receiver.", [
    step(start(S, [("A-1", 10000), ("A-2", 500)], ruleset([])), 200, ACK, "Ledger"),
    step(salary(S, 2, T(1), "A-1", 5000), 200, money("APPROVE", ["NONE"], [], 15000), "Ledger", "money in: no rules"),
    step(bill(S, 3, T(2), "A-1", 3000), 200, money("APPROVE", ["NONE"], [], 12000, facts={}), "Ledger", "empty ruleset -> default; facts {}"),
    step(transfer(S, 4, T(3), "A-2", 600), 200, money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 500), "Ledger", "600 > 500"),
    step(transfer(S, 5, T(4), "A-2", 500), 200, money("APPROVE", ["NONE"], [], 0, facts={}), "Ledger", "balance == amount is allowed"),
    step(transfer(S, 6, T(5), "A-1", 2000, cp="A-2", rail="INTERNAL"), 200, money("APPROVE", ["NONE"], [], 10000, facts={}), "Ledger", "INTERNAL approve"),
    step(cashout(S, 7, T(6), "A-2", 2000), 200, money("APPROVE", ["NONE"], [], 0, facts={}), "Ledger", "proves A-2 got the INTERNAL credit"),
    step(remit(S, 8, T(7), "A-2", 100), 200, money("APPROVE", ["NONE"], [], 100), "Ledger"),
    step(card(S, 9, T(8), "A-2", 101), 200, money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 100), "Ledger"),
    step(login(S, 10, T(9), "A-1", "D-1", True), 200, ACK, "Ledger", "non-money -> plain ACK"),
    step(end(S, 11, T(10)), 200, ACK, "Ledger"),
])

# =====================================================================================
# 2. Rule engine: priority, id tie-break, stop, disabled rule, default HOLD
# =====================================================================================
S = "T-ENGINE"
rs2 = ruleset([
    rule("R-B", 10, TXT["amt1000_hold_mule_cont"]),
    rule("R-A", 10, TXT["amt5000_dec_ses_stop"]),
    rule("R-C", 5, TXT["out10_dec_ato_freeze"], enabled=False),
    rule("R-D", 20, TXT["hour_approve_cont"]),
])
# Combination policy CONFIRMED by the organizers (strictest wins; reasons only from rules with the
# winning decision), so these checks are graded strictly now.
SEV = ()
scenario("E1 Rule engine order", "Tie broken by id (R-A before R-B), stop, disabled rule ignored (and its facts), default HOLD after RULES_UPDATE.", [
    step(start(S, [("A-1", 100000)], rs2), 200, ACK, "Rule engine"),
    step(transfer(S, 2, T(60), "A-1", 6000), 200,
         money("DECLINE", ["SOCIAL_ENGINEERING_SCAM"], ["R-A"], 100000, facts={"txn.hour": 22}),
         "Rule engine", "R-A (id < R-B) matches with stop; disabled R-C would freeze; R-C's f.out_count_10m not in facts"),
    step(transfer(S, 3, T(61), "A-1", 2000), 200,
         money("HOLD", ["MULE_ACTIVITY"], ["R-B", "R-D"], 98000, facts={"txn.hour": 22}),
         "Rule engine", "two non-stop matches: HOLD (R-B) + APPROVE (R-D); reasons only from the HOLD rule"),
    step(transfer(S, 4, T(62), "A-1", 500), 200,
         money("APPROVE", ["NONE"], ["R-D"], 97500, facts={"txn.hour": 22}),
         "Rule engine", "only R-D"),
    step(rules_update(S, 5, T(63), ruleset([rule("R-E", 1, TXT["amt_huge_dec"])],
                                           default=("HOLD", "DORMANT_REACTIVATION"))), 200, ACK, "Rule engine"),
    step(transfer(S, 6, T(64), "A-1", 100), 200,
         money("HOLD", ["DORMANT_REACTIVATION"], [], 97400, facts={}),
         "Rule engine", "no match -> default HOLD reserves money"),
    step(end(S, 7, T(65)), 200, ACK, "Rule engine"),
])

# =====================================================================================
# 3. Rule-language traps: missing facts, strict types, contains_any, empty lists, NFC
# =====================================================================================
S = "T-TRAPS"
MEMO = "Invest BONUS now café"          # decomposed é
traps = [  # (id, condition, matches?)
    ("T01", L("event.merchant.country", "neq", "BD"), False),        # missing -> false even for neq
    ("T02", NOT(L("event.merchant.country", "eq", "BD")), True),     # not flips it
    ("T03", L("event.merchant.country", "not_in", ["BD"]), False),
    ("T04", L("event.merchant.country", "is_missing"), True),
    ("T05", L("counterparty.is_new", "eq", 1), False),               # bool is not a number
    ("T06", L("counterparty.is_new", "eq", True), True),
    ("T07", L("event.amount", "eq", "7000"), False),                 # string vs int
    ("T08", L("event.memo", "contains_any", ["invest"]), True),      # case-insensitive
    ("T09", L("event.memo", "contains_any", [""]), True),            # "" matches any present string
    ("T10", L("event.memo", "contains_any", []), False),
    ("T11", L("event.amount", "in", []), False),
    ("T12", L("event.amount", "not_in", []), True),
    ("T13", ALL(), True),
    ("T14", ANY(), False),
    ("T15", L("event.amount", "gte", 7000), True),
    ("T16", L("event.amount", "gt", 7000), False),
    ("T17", L("event.amount", "lte", 7000), True),
    ("T18", L("event.amount", "lt", 7000), False),
    ("T19", L("f.risk_score", "gt", 0), False),                       # not in the table -> missing
    ("T20", NOT(L("f.risk_score", "gt", 0)), True),
    ("T21", L("event.amount", "in", ["7000", 7000]), True),
    ("T22", L("event.customer.age_band", "eq", "60+"), False),
    ("T23", L("event.memo", "contains_any", ["CAFÉ"]), True),     # NFC + lower on both sides
    ("T24", L("event.memo", "eq", "invest bonus now café"), False),  # eq is exact
    ("T25", L("f.mins_since_sim_swap", "is_missing"), True),
    ("T26", L("event.counterparty.first_seen", "is_missing"), True),  # null
    ("T27", L("event.memo", "neq", "x"), True),
    ("T28", L("event.success", "eq", False), False),                  # LOGIN field, missing on TRANSFER
    ("T29", NOT(L("event.success", "eq", True)), True),
    ("T30", L("txn.amount_pct_of_monthly_avg", "gte", 24), False),    # 7000*100//30000 = 23
    ("T31", L("txn.amount_pct_of_monthly_avg", "eq", 23), True),
    ("T32", ALL(L("event.amount", "gte", 1), ANY(L("event.rail", "eq", "RTGS"), L("event.rail", "eq", "NPSB"))), True),
]
trap_compiled = {f"TRAP {tid}": R(c, "APPROVE", "NONE", False) for tid, c, _ in traps}
trap_rules = ruleset([rule(tid, 10, f"TRAP {tid}") for tid, _, _ in traps])
trap_matched = [tid for tid, _, m in traps if m]
rs3b = ruleset([rule("R-X", 1, TXT["out10_dec_ato_freeze"], enabled=False),
                rule("R-Y", 2, TXT["geo_home_hold"])])
scenario("R1 Rule-language traps", "32 single-leaf/nested conditions on one TRANSFER: missing facts, strict types, empty lists, NFC, undefined facts.", [
    step(start(S, [("A-1", 100000)], trap_rules), 200, ACK, "Rule engine"),
    step(transfer(S, 2, T(60), "A-1", 7000, memo=MEMO), 200,
         {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": trap_matched, "actions": [],
          "balance_after": 93000,
          "facts": {"counterparty.is_new": True, "f.mins_since_sim_swap": None,
                    "txn.amount_pct_of_monthly_avg": 23}},
         "Rule engine", "matched_rules lists exactly the true conditions in id order"),
    step(rules_update(S, 3, T(61), rs3b), 200, ACK, "Rule engine"),
    step(transfer(S, 4, T(62), "A-1", 1000), 200,
         money("APPROVE", ["NONE"], [], 92000, facts={"txn.geo_is_home": False}),
         "Facts & features", "disabled R-X's feature not echoed; Dhaka != Rajshahi"),
    step(card(S, 5, T(63), "A-1", 500), 200,
         money("APPROVE", ["NONE"], [], 91500, facts={"txn.geo_is_home": None}),
         "Facts & features", "CARD_TXN has no geo -> geo_is_home missing -> null"),
    step(transfer(S, 6, T(64), "A-1", 500, geo="Rajshahi"), 200,
         money("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-Y"], 91000, facts={"txn.geo_is_home": True}),
         "Rule engine", "home geo -> R-Y matches"),
    step(end(S, 7, T(65)), 200, ACK, "Rule engine"),
], offline_only=True, compiled=trap_compiled)

# =====================================================================================
# 4. Features: windows (both ends included), keys, current-included vs not, latest-value
# =====================================================================================
S = "T-FEAT"
PROBE = ["f.out_count_10m", "f.out_cnt_60m", "f.out_sum_15m", "f.out_sum_30m_inc", "f.tr_max_60m",
         "f.cash_max_45m", "f.cashouts_10m", "f.cash_count_60m", "f.out_new_sum_90m", "f.mins_since_out",
         "f.agents_90m", "f.senders_15m", "f.payers_60m", "f.dev_people_60m", "f.dev_big_60m",
         "f.dev_fail_30m", "f.failed_logins_30m", "f.failed_logins_45m", "f.devices_60m",
         "f.mins_since_sim_swap", "f.mins_since_fail", "f.mins_since_login", "f.mins_since_reset",
         "f.last_memo", "f.last_out_memo", "f.cust_amt_60m", "account.balance", "txn.hour",
         "txn.geo_is_home", "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
         "counterparty.first_seen_days", "counterparty.confirmed_fraud",
         "counterparty.mins_since_beneficiary_add", "f.card_max_120m", "f.small_card_10m"]
probe_rule = R(ALL(L("event.amount", "lt", 0), *[L(k, "is_missing") for k in PROBE]), "DECLINE", "NONE", True)
CM = "Cash নগদ"   # Bangla in memo
facts9 = {  # seq 9: 22:10:00, A-1 / C-1 / D-1 -> X-1 (new payee), 3000, geo Dhaka
    "f.out_count_10m": 2,          # seq6 @22:00 (boundary, included) + seq7 @22:05
    "f.out_cnt_60m": 2, "f.out_sum_15m": 3000, "f.out_sum_30m_inc": 6000, "f.tr_max_60m": 1000,
    "f.cash_max_45m": 2000, "f.cashouts_10m": 1, "f.cash_count_60m": 1, "f.out_new_sum_90m": 1000,
    "f.mins_since_out": 5, "f.agents_90m": 1,
    "f.senders_15m": 2,            # A-1 (seq6), A-2 (seq8), current A-1
    "f.payers_60m": 2,
    "f.dev_people_60m": 2,         # D-1: C-1 logins/transfer + C-2 transfer
    "f.dev_big_60m": 0,
    "f.dev_fail_30m": 0,           # D-1 failed login @21:30 is outside [21:40, 22:10]
    "f.failed_logins_30m": 1,      # D-2 failure @21:40 sits exactly on the boundary
    "f.failed_logins_45m": 2, "f.devices_60m": 2, "f.mins_since_sim_swap": 25,
    "f.mins_since_fail": 30, "f.mins_since_login": 20, "f.mins_since_reset": None,
    "f.last_memo": None,           # latest earlier TRANSFER (seq6) has no memo
    "f.last_out_memo": CM,         # latest earlier TRANSFER/CASHOUT is seq7
    "f.cust_amt_60m": 1000,        # logins carry no amount: skipped
    "account.balance": 997000, "txn.hour": 22, "txn.geo_is_home": False,
    "txn.amount_pct_of_monthly_avg": 10, "counterparty.is_new": True,
    "counterparty.first_seen_days": None, "counterparty.confirmed_fraud": False,
    "counterparty.mins_since_beneficiary_add": None, "f.card_max_120m": None, "f.small_card_10m": None,  # no card_id on a TRANSFER -> key missing
}
facts10 = {  # seq 10: 22:10:01, A-1 / D-3 -> X-9 (first_seen 2026-12-01), 100, geo Rajshahi
    "f.out_count_10m": 2,          # seq6 @22:00:00 now OUTSIDE [22:00:01, 22:10:01]
    "f.out_cnt_60m": 3, "f.out_sum_15m": 6000, "f.out_sum_30m_inc": 6100, "f.tr_max_60m": 3000,
    "f.cash_max_45m": 2000, "f.cashouts_10m": 1, "f.cash_count_60m": 1, "f.out_new_sum_90m": 4000,
    "f.mins_since_out": 0, "f.agents_90m": 1, "f.senders_15m": 1, "f.payers_60m": 0,
    "f.dev_people_60m": 0, "f.dev_big_60m": 0, "f.dev_fail_30m": 0,
    "f.failed_logins_30m": 0,      # @21:40:00 now outside [21:40:01, 22:10:01]
    "f.failed_logins_45m": 2, "f.devices_60m": 2, "f.mins_since_sim_swap": 25,
    "f.mins_since_fail": 30, "f.mins_since_login": 20, "f.mins_since_reset": None,
    "f.last_memo": None,           # seq9's memo is null
    "f.last_out_memo": None,       # latest is seq9 (null memo) -> missing, no fallback to seq7
    "f.cust_amt_60m": 4000, "account.balance": 994000, "txn.hour": 22, "txn.geo_is_home": True,
    "txn.amount_pct_of_monthly_avg": 0, "counterparty.is_new": False,
    "counterparty.first_seen_days": 9, "counterparty.confirmed_fraud": False,
    "counterparty.mins_since_beneficiary_add": None, "f.card_max_120m": None, "f.small_card_10m": None,  # no card_id on a TRANSFER -> key missing
}
scenario("F1 Feature windows & keys", "36 facts on two probe events, 1 s apart, straddling window edges.", [
    step(start(S, [("A-1", 1000000), ("A-2", 50000)], ruleset([rule("P", 1, "PROBE")])), 200, ACK, "Facts & features"),
    step(login(S, 2, T(30), "A-1", "D-1", False), 200, ACK, "Facts & features"),
    step(login(S, 3, T(40), "A-1", "D-2", False), 200, ACK, "Facts & features"),
    step(sim_swap(S, 4, T(45), "A-1"), 200, ACK, "Facts & features"),
    step(login(S, 5, T(50), "A-1", "D-1", True), 200, ACK, "Facts & features"),
    step(transfer(S, 6, T(60), "A-1", 1000), 200, money("APPROVE", ["NONE"], [], 999000), "Facts & features"),
    step(cashout(S, 7, T(65), "A-1", 2000, geo="Rajshahi", memo=CM), 200, money("APPROVE", ["NONE"], [], 997000), "Facts & features"),
    step(transfer(S, 8, T(68), "A-2", 500, first_seen="2026-11-30"), 200, money("APPROVE", ["NONE"], [], 49500), "Facts & features"),
    step(transfer(S, 9, T(70), "A-1", 3000, memo=None), 200, money("APPROVE", ["NONE"], [], 994000, facts=facts9), "Facts & features"),
    step(transfer(S, 10, T(70, 1), "A-1", 100, cp="X-9", first_seen="2026-12-01", device="D-3", geo="Rajshahi"), 200,
         money("APPROVE", ["NONE"], [], 993900, facts=facts10), "Facts & features"),
    step(end(S, 11, T(71)), 200, ACK, "Facts & features"),
], offline_only=True, compiled={"PROBE": probe_rule})

# =====================================================================================
# 5. Holds, capacity, verdicts, confirmed fraud, freeze
# =====================================================================================
S = "T-HOLDS"
rs5 = ruleset([rule("R-FRAUD", 1, TXT["confirmed_fraud"]), rule("R-HOLD", 10, TXT["amt1000_hold_ses_stop"])])
F = lambda v: {"counterparty.confirmed_fraud": v}  # noqa: E731
scenario("H1 Holds, verdicts & freeze", "Capacity per Dhaka hour, FRAUD release, LEGIT INTERNAL capture, confirmed payee, freeze, money-in to frozen.", [
    step(start(S, [("A-1", 100000), ("A-2", 10000), ("A-3", 20000)], rs5, cap=2), 200, ACK, "Consequences"),
    step(transfer(S, 2, T(5), "A-1", 5000, cp="X-7"), 200, money("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-HOLD"], 95000, facts=F(False)), "Ledger", "hold 1/2 in hour 21"),
    step(transfer(S, 3, T(10), "A-1", 2000, cp="A-2", rail="INTERNAL"), 200, money("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-HOLD"], 93000, facts=F(False)), "Ledger", "hold 2/2; A-2 not credited yet"),
    step(transfer(S, 4, T(15), "A-1", 3000, cp="X-8"), 200, money("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-HOLD"], 90000, facts=F(False)), "Consequences", "capacity used up -> APPROVE, matched_rules kept"),
    step(verdict(S, 5, T(20), 2, "FRAUD"), 200, ACK, "Ledger", "release 5000 to A-1; X-7 confirmed"),
    step(verdict(S, 6, T(21), 3, "LEGIT"), 200, ACK, "Ledger", "capture + credit A-2 with 2000"),
    step(verdict(S, 7, T(22), 4, "LEGIT"), 200, ACK, "Ledger", "seq4 was not a HOLD: no effect"),
    step(verdict(S, 8, T(23), 2, "FRAUD"), 200, ACK, "Ledger", "repeat: no effect"),
    step(cashout(S, 9, T(25), "A-2", 12000), 200, money("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-HOLD"], 0, facts=F(None)), "Ledger", "A-2 = 10000 + 2000 exactly; capacity not returned by verdicts; confirmed_fraud missing on cash-out"),
    step(transfer(S, 10, T(30), "A-1", 500, cp="X-7"), 200, money("DECLINE", ["MULE_ACTIVITY"], ["R-FRAUD"], 95000, freeze("A-1"), facts=F(True)), "Consequences", "payee confirmed -> DECLINE + FREEZE"),
    step(bill(S, 11, T(31), "A-1", 100), 200, money("DECLINE", ["ACCOUNT_FROZEN"], [], 95000), "Ledger"),
    step(salary(S, 12, T(32), "A-1", 1000), 200, money("APPROVE", ["NONE"], [], 96000), "Ledger", "money in still credited to frozen account"),
    step(transfer(S, 13, T(33), "A-1", 50, cp="X-13"), 200, money("DECLINE", ["ACCOUNT_FROZEN"], [], 96000), "Ledger"),
    step(verdict(S, 14, T(34), 99, "FRAUD"), 200, ACK, "Ledger", "ref in the future: no effect"),
    step(transfer(S, 15, T(61), "A-3", 1500, cp="X-5"), 200, money("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-HOLD"], 18500, facts=F(False)), "Consequences", "new Dhaka hour 22: capacity fresh"),
    step(verdict(S, 16, T(62), 13, "FRAUD"), 200, ACK, "Consequences", "FRAUD on a declined transfer still confirms X-13"),
    step(transfer(S, 17, T(63), "A-3", 100, cp="X-13"), 200, money("DECLINE", ["MULE_ACTIVITY"], ["R-FRAUD"], 18500, freeze("A-3"), facts=F(True)), "Consequences"),
    step(end(S, 18, T(64)), 200, ACK, "Ledger"),
])

# =====================================================================================
# 6. Out-of-order, gap timeout, stale, duplicates, payload mismatch, invalid keeps seq
# =====================================================================================
S = "T-OOO"
rs6 = ruleset([rule("R-1", 1, TXT["out10_ge2_ato"])])
OC = lambda n: {"f.out_count_10m": n}  # noqa: E731
b3 = bill(S, 3, T(2), "A-1", 100)
b3_changed = dict(b3, amount=999)
b3_dup = dict(b3, received_at=T(2, 30))
b7 = bill(S, 7, T(7), "A-1", 100)
scenario("O1 Out-of-order & idempotency", "Reverse-order wave, 2-slot gap given up after 1500 ms, stale late copies, duplicates after a rule change.", [
    step(start(S, [("A-1", 10000)], rs6), 200, ACK, "Out-of-order"),
    group([
        step(bill(S, 2, T(1), "A-1", 100), 200, money("APPROVE", ["NONE"], [], 9900, facts=OC(0)), "Out-of-order"),
        step(b3, 200, money("APPROVE", ["NONE"], [], 9800, facts=OC(1)), "Out-of-order"),
        step(bill(S, 4, T(3), "A-1", 100), 200, money("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-1"], 9800, facts=OC(2)), "Out-of-order"),
    ], order=[2, 1, 0]),
    step(b3_dup, 200, money("APPROVE", ["NONE"], [], 9800, facts=OC(1)), "Idempotency", "duplicate (different received_at) -> first answer"),
    step(b3_changed, 409, {"error": "PAYLOAD_MISMATCH"}, "Idempotency"),
    step(b7, 200, money("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-1"], 9800, facts=OC(3)), "Out-of-order",
         "seq5, seq6 never arrive: answered after the 1500 ms gap", min_ms=1400, max_ms=7500),
    step(bill(S, 5, T(5), "A-1", 100), 409, {"error": "STALE_SEQ"}, "Out-of-order", "late copy of a given-up slot"),
    step(bill(S, 6, T(6), "A-1", 100), 409, {"error": "STALE_SEQ"}, "Out-of-order"),
    step(b7, 200, money("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-1"], 9800, facts=OC(3)), "Idempotency"),
    step(bill(S, 8, T(8), "A-1", 0), 400, {"error": "INVALID_FIELD"}, "Validation", "invalid: does not take seq 8's turn"),
    step(rules_update(S, 8, T(8), ruleset([])), 200, ACK, "Out-of-order"),
    step(bill(S, 4, T(3), "A-1", 100), 200, money("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-1"], 9800, facts=OC(2)), "Idempotency", "duplicate after the rules changed: still the first answer"),
    step(bill(S, 9, T(9), "A-1", 100), 200, money("APPROVE", ["NONE"], [], 9700, facts={}), "Out-of-order", "new ruleset applies"),
    step(end(S, 10, T(10)), 200, ACK, "Out-of-order"),
])

S = "T-RUOOO"
scenario("O2 RULES_UPDATE out of order", "RULES_UPDATE (seq 3) arrives before the TRANSFER (seq 2) it follows; seq 2 must use the old rules.", [
    step(start(S, [("A-1", 10000)], ruleset([rule("R-OLD", 1, TXT["old_hold"])])), 200, ACK, "Out-of-order"),
    group([
        step(transfer(S, 2, T(1), "A-1", 2000), 200, money("HOLD", ["MULE_ACTIVITY"], ["R-OLD"], 8000, facts={}), "Out-of-order"),
        step(rules_update(S, 3, T(2), ruleset([rule("R-NEW", 1, TXT["new_decline"])])), 200, ACK, "Out-of-order"),
    ], order=[1, 0]),
    step(transfer(S, 4, T(3), "A-1", 1000), 200, money("DECLINE", ["MULE_ACTIVITY"], ["R-NEW"], 8000, facts={}), "Rule engine"),
    step(transfer(S, 2, T(1), "A-1", 2000), 200, money("HOLD", ["MULE_ACTIVITY"], ["R-OLD"], 8000, facts={}), "Idempotency"),
    step(end(S, 5, T(4)), 200, ACK, "Out-of-order"),
])

# =====================================================================================
# 7. Validation
# =====================================================================================
S = "T-VAL"
base_start = start(S, [("A-1", 1000)], ruleset([]))
good = transfer(S, 2, T(1), "A-1", 100)


def mut(f):
    e = json.loads(json.dumps(good))
    f(e)
    return e


def drop(path):
    def f(e):
        *head, last = path.split(".")
        o = e
        for h in head:
            o = o[h]
        del o[last]
    return f


def setv(path, v):
    def f(e):
        *head, last = path.split(".")
        o = e
        for h in head:
            o = o[h]
        o[last] = v
    return f


V = "Validation"
bad_cases = [
    ("missing rail", mut(drop("rail")), "MISSING_FIELD"),
    ("amount null", mut(setv("amount", None)), "MISSING_FIELD"),
    ("received_at missing", mut(drop("received_at")), "MISSING_FIELD"),
    ("counterparty.first_seen key absent", mut(drop("counterparty.first_seen")), "MISSING_FIELD"),
    ("customer.home_geo missing", mut(drop("customer.home_geo")), "MISSING_FIELD"),
    ("amount 0", mut(setv("amount", 0)), "INVALID_FIELD"),
    ("amount -5", mut(setv("amount", -5)), "INVALID_FIELD"),
    ("amount 10.5", mut(setv("amount", 10.5)), "INVALID_FIELD"),
    ("amount \"100\"", mut(setv("amount", "100")), "INVALID_FIELD"),
    ("amount true", mut(setv("amount", True)), "INVALID_FIELD"),
    ("rail SWIFT", mut(setv("rail", "SWIFT")), "INVALID_FIELD"),
    ("ts without offset", mut(setv("ts", "2026-12-10 21:01:00")), "INVALID_FIELD"),
    ("ts impossible date", mut(setv("ts", "2026-02-30T21:01:00+06:00")), "INVALID_FIELD"),
    ("seq 0", mut(setv("seq", 0)), "INVALID_FIELD"),
    ("seq \"2\"", mut(setv("seq", "2")), "INVALID_FIELD"),
    ("segment ALIEN", mut(setv("customer.segment", "ALIEN")), "INVALID_FIELD"),
    ("first_seen 2026-13-45", mut(setv("counterparty.first_seen", "2026-13-45")), "INVALID_FIELD"),
    ("type PAYPAL", mut(setv("type", "PAYPAL")), "UNKNOWN_TYPE"),
    ("unknown account", mut(setv("account_id", "A-999")), "UNKNOWN_ACCOUNT"),
    ("INTERNAL to unknown A-", mut(lambda e: (e.update(rail="INTERNAL"), e["counterparty"].update(account_id="A-999"))), "UNKNOWN_ACCOUNT"),
    ("unknown session", mut(setv("session_id", "T-NOPE")), "UNKNOWN_SESSION"),
]
val_steps = [
    group([step(base_start, 200, ACK, "Idempotency"), step(base_start, 200, ACK, "Idempotency")], stagger_ms=0),
    step(dict(base_start, config={**base_start["config"], "hold_capacity_per_hour": 9}), 409, {"error": "PAYLOAD_MISMATCH"}, "Idempotency", "SESSION_START replay with other config"),
    step(None, 400, {"error": "MALFORMED_JSON"}, V, "not JSON", raw="{bad json"),
    step(None, 400, {"error": "MALFORMED_JSON"}, V, "JSON array", raw="[1, 2]"),
    step(None, 400, {"error": "MALFORMED_JSON"}, V, "JSON string", raw="\"hello\""),
    *[step(e, 400, {"error": code}, V, name) for name, e, code in bad_cases],
    step(verdict(S, 2, T(1), 1, "MAYBE"), 400, {"error": "INVALID_FIELD"}, V, "verdict enum"),
    step(dict(login(S, 2, T(1), "A-1", "D-1", True), success="yes"), 400, {"error": "INVALID_FIELD"}, V, "success not bool"),
    step(dict(good, foo={"bar": 1}), 200, money("APPROVE", ["NONE"], [], 900, facts={}), V, "unknown extra field ignored; seq 2 still free after 26 rejects"),
    step(transfer(S, 3, T(2), "A-1", 100, memo=None), 200, money("APPROVE", ["NONE"], [], 800, facts={}), V, "memo null allowed"),
    step(transfer(S, 4, T(3), "A-1", 100, cp="X-anything", memo="hi"), 200, money("APPROVE", ["NONE"], [], 700, facts={}), V, "external payee is not checked"),
    step(end(S, 5, T(4)), 200, ACK, V),
]
scenario("V1 Validation", "Every 400 code, 400s keep the seq free, SESSION_START duplicates.", val_steps)

# =====================================================================================
# 8. Concurrency: 30-request burst on one account
# =====================================================================================
S = "T-BURST"
rng = random.Random(7)
burst = [step(bill(S, k, T(60, k), "A-1", 100), 200,
              money("APPROVE", ["NONE"], [], 1000 - 100 * (k - 1), facts={}) if k <= 11
              else money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 0), "Concurrency")
         for k in range(2, 32)]
order = list(range(len(burst)))
rng.shuffle(order)
scenario("C1 30-request burst", "30 BILL_PAY of 100 on a 1000 balance, shuffled, no stagger: exactly 10 approved, never overdrawn.", [
    step(start(S, [("A-1", 1000)], ruleset([])), 200, ACK, "Concurrency"),
    group(burst, order=order, stagger_ms=0),
    step(end(S, 32, T(61)), 200, ACK, "Concurrency"),
])

# =====================================================================================
# 9. Isolation: two nights with the same account / customer ids, interleaved
# =====================================================================================
S1, S2 = "T-ISO-1", "T-ISO-2"
iso = [
    step(bill(S1, 2, T(1), "A-1", 100), 200, money("APPROVE", ["NONE"], [], 400, facts=OC(0)), "Isolation"),
    step(bill(S1, 3, T(2), "A-1", 100), 200, money("APPROVE", ["NONE"], [], 300, facts=OC(1)), "Isolation"),
    step(bill(S1, 4, T(3), "A-1", 100), 200, money("DECLINE", ["CARD_TESTING"], ["R-1"], 300, facts=OC(2)), "Isolation"),
] + [step(bill(S2, k, T(k - 1), "A-1", 100), 200, money("APPROVE", ["NONE"], [], 10000 - 100 * (k - 1), facts={}), "Isolation")
     for k in range(2, 7)]
order = list(range(len(iso)))
random.Random(3).shuffle(order)
scenario("I1 Isolation", "Two concurrent nights share account/customer ids; features and balances must not leak.", [
    step(start(S1, [("A-1", 500)], ruleset([rule("R-1", 1, TXT["out10_ge2_ct"])])), 200, ACK, "Isolation"),
    step(start(S2, [("A-1", 10000)], ruleset([])), 200, ACK, "Isolation"),
    group(iso, order=order, stagger_ms=5),
])

# =====================================================================================
# 10. Compile failure: text no LLM can compile offline -> still ACK, fast; rule never matches
# =====================================================================================
S = "T-NOCOMP"
scenario("X1 Uncompilable rule", "Offline: no LLM, uncached text. The service must still ACK in time (422 is never the expected answer).", [
    step(start(S, [("A-1", 1000)], ruleset([rule("R-?", 1, "If the moon is full, decline it as mule activity and don't check any further rules.")])),
         200, ACK, "Rule engine", "teammate design: rule becomes never-match", max_ms=7500),
    step(transfer(S, 2, T(1), "A-1", 100), 200, money("APPROVE", ["NONE"], [], 900), "Rule engine"),
], offline_only=True)
