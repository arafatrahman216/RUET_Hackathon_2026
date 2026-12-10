"""Offline test of the fallback parser (app/rules/parser.py). No LLM, no network.

    python -m tests.test_parser

Cases: the live LLM suite's texts (tests/llm_compile_cases.py), the Night 0 texts with their
official compiled forms, and extra phrasings written to the desk's conventions (Rule Language §1.7).
A case passes when the parse is semantically equal to the expected rule, or when the parser
declines (None) on a case marked unparseable. A wrong parse is the only real failure: None just
means "leave it to the LLM / placeholder".
"""
import asyncio
import json
import os
import sys
from pathlib import Path

# offline: no keys, no cache file, short background retries (must be set before app.config is imported)
os.environ.update(GEMINI_API_KEYS="", GROQ_API_KEYS="", OMNIROUTE_BASE_URL="", OMNIROUTE_MODEL="", RULE_CACHE_PATH="",
                  HARD_CAP="true", BACKGROUND_COMPILE_S="0.3", BACKGROUND_RETRY_PAUSE_S="0.1")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.rules.parser import parse_rule  # noqa: E402
from tests.helpers import ALL, ANY, NOT, L, R  # noqa: E402
from tests.llm_compile_cases import CASES, same  # noqa: E402

OUT = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"

EXTRA = [
    ("card count 5 m, outcome last",
     "If the same card has made 2 or more card payments in the 5 minutes before this one, then decline it as card "
     "testing and keep checking the rest.",
     R(L("f.card_cnt_5m", "gte", 2), "DECLINE", "CARD_TESTING", False)),
    ("all of these + is none of",
     "Hold it for the analysts as mule activity, and keep checking the rest, when all of these are true: the amount "
     "is at least 10000 Taka; the merchant's country is none of these: \"BD\", \"IN\"; the card was used online.",
     R(ALL(L("event.amount", "gte", 10000), L("event.merchant.country", "not_in", ["BD", "IN"]),
           L("event.entry_mode", "eq", "ONLINE")), "HOLD", "MULE_ACTIVITY", False)),
    ("any one of these",
     "Decline it as an account takeover, freeze the account, and don't check any further rules when any one of these "
     "is true: the customer's latest SIM swap was 30 minutes ago or less, the customer's latest password reset was "
     "15 minutes ago or less, or the customer's latest device change was 10 minutes ago or less.",
     R(ANY(L("f.mins_since_sim_swap", "lte", 30), L("f.mins_since_reset", "lte", 15),
           L("f.mins_since_device_change", "lte", 10)), "DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    ("sum excl, 60 m",
     f"If the total amount of {OUT} from this account in the 60 minutes before this event is more than 80000, "
     "hold it for the analysts as an account takeover and keep checking the rest.",
     R(L("f.out_sum_60m", "gt", 80000), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("count 25 m + amount pct",
     f"If the account has sent 3 or more {OUT} in the 25 minutes before this one and the amount as a percentage of "
     "the customer's average monthly outgoing amount is 200 or more, hold it as an account takeover and keep checking the rest.",
     R(ALL(L("f.out_count_25m", "gte", 3), L("txn.amount_pct_of_monthly_avg", "gte", 200)),
       "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("payers excl vs senders incl",
     "If the number of different sending accounts among earlier transfers to the same payee account in the 60 minutes "
     "before this event is 4 or more, decline it as mule activity and don't check any further rules.",
     R(L("f.payers_60m", "gte", 4), "DECLINE", "MULE_ACTIVITY", True)),
    ("agents incl 90",
     "Hold it for the analysts as mule activity and keep checking the rest when the number of different MFS agents "
     "among MFS cash-outs of the same account in the 90 minutes before this event, this one included, is 3 or more.",
     R(L("f.agents_90m", "gte", 3), "HOLD", "MULE_ACTIVITY", False)),
    ("latest memo contains + confirmed fraud",
     "If the memo of the account's latest earlier transfer contains any of these, ignoring case: \"gift\", \"bonus\", "
     "and the bank's analysts have confirmed the payee as a fraudster, decline it as a social engineering scam, "
     "freeze the account, and don't check any further rules.",
     R(ALL(L("f.last_memo", "contains_any", ["gift", "bonus"]), L("counterparty.confirmed_fraud", "eq", True)),
       "DECLINE", "SOCIAL_ENGINEERING_SCAM", True, True)),
    ("hour + home + balance",
     "If the hour a clock in Dhaka showed is less than 5 and what the customer could still spend from the account is "
     "no more than 1000, approve it with no fraud reason and don't check any further rules.",
     R(ALL(L("txn.hour", "lt", 5), L("account.balance", "lte", 1000)), "APPROVE", "NONE", True)),
    ("not over either-group",
     "If it is not the case that either the memo is missing or null or the payee's name is \"Rakib Traders\", "
     "hold it for the analysts with no fraud reason and keep checking the rest.",
     R(NOT(ANY(L("event.memo", "is_missing"), L("event.counterparty.name", "eq", "Rakib Traders"))),
       "HOLD", "NONE", False)),
    ("days since first paid",
     "If the customer first paid this payee 400 or more days ago, approve it with no fraud reason and keep checking the rest.",
     R(L("counterparty.first_seen_days", "gte", 400), "APPROVE", "NONE", False)),
    ("failed logins 25 m + same device",
     "If the customer has failed to log in 2 or more times in the 25 minutes before this event, or there were 3 or "
     "more failed logins from the same device in the 30 minutes before this event, hold it as an account takeover "
     "and keep checking the rest.",
     R(ANY(L("f.failed_25m", "gte", 2), L("f.dev_fail_30m", "gte", 3)), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("no outcome -> must decline to parse",
     "If the amount is 5000 or more, then it should be looked at.", None),
]


# Held-out batch: written after the parser, to measure how it does on wording it was not tuned on.
HELD_OUT = [
    ("h01 eq name, condition last",
     "Approve it with no fraud reason and don't check any further rules if the payee's name is \"Salary Account\".",
     R(L("event.counterparty.name", "eq", "Salary Account"), "APPROVE", "NONE", True)),
    ("h02 two sentences + rail",
     "When the amount is more than 100000 Taka and it was sent by BEFTN, hold it for the analysts as mule activity. "
     "Keep checking the rest.",
     R(ALL(L("event.amount", "gt", 100000), L("event.rail", "eq", "BEFTN")), "HOLD", "MULE_ACTIVITY", False)),
    ("h03 both-group, outcome split",
     f"Decline it as a dormant reactivation when both the customer was last active more than 365 days before tonight "
     f"and the account has sent 2 or more {OUT} in the 15 minutes before this one. Freeze the account and don't check "
     "any further rules.",
     R(ALL(L("event.customer.last_active_days", "gt", 365), L("f.out_count_15m", "gte", 2)),
       "DECLINE", "DORMANT_REACTIVATION", True, True)),
    ("h04 either-group then and",
     "If either the customer is aged 60 or more or the customer is one of our elderly customers, and the memo contains "
     "any of these, ignoring case: \"OTP\", \"police\", hold it for the analysts as a social engineering scam and keep "
     "checking the rest.",
     R(ALL(ANY(L("event.customer.age_band", "eq", "60+"), L("event.customer.segment", "eq", "ELDERLY")),
           L("event.memo", "contains_any", ["OTP", "police"])), "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("h05 card max 30 + amount",
     "If the largest amount among earlier card payments of the same card in the 30 minutes before this event is less "
     "than 200 and the amount is 5000 or more, decline it as card testing and keep checking the rest.",
     R(ALL(L("f.card_max_30m", "lt", 200), L("event.amount", "gte", 5000)), "DECLINE", "CARD_TESTING", False)),
    ("h06 commas inside one leaf",
     "Hold it for the analysts as mule activity and keep checking the rest when the total amount of earlier transfers "
     "of the same account to payees never paid before, in the 90 minutes before this event, is 100000 or more.",
     R(L("f.out_new_sum_90m", "gte", 100000), "HOLD", "MULE_ACTIVITY", False)),
    ("h07 device failed logins",
     "If the number of earlier failed logins from the same device in the 30 minutes before this event is at least 5, "
     "decline it as an account takeover, freeze the account and don't check any further rules.",
     R(L("f.dev_fail_30m", "gte", 5), "DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    ("h08 reset method + sim",
     "If the method of the customer's latest earlier password reset is \"CALL_CENTER\" and the customer's latest SIM "
     "swap was 120 minutes ago or less, hold it as an account takeover and keep checking the rest.",
     R(ALL(L("f.last_reset_method", "eq", "CALL_CENTER"), L("f.mins_since_sim_swap", "lte", 120)),
       "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h09 list then and",
     "If the merchant category is one of these: \"CRYPTO\", \"GIFT_CARDS\", \"GAMBLING\" and the card was used online, "
     "decline it as card testing and don't check any further rules.",
     R(ALL(L("event.merchant.category", "in", ["CRYPTO", "GIFT_CARDS", "GAMBLING"]), L("event.entry_mode", "eq", "ONLINE")),
       "DECLINE", "CARD_TESTING", True)),
    ("h10 same fact twice, hold without analysts",
     "Hold it with no fraud reason and keep checking the rest if the hour a clock in Dhaka showed is 2 or more and "
     "the hour a clock in Dhaka showed is 4 or less.",
     R(ALL(L("txn.hour", "gte", 2), L("txn.hour", "lte", 4)), "HOLD", "NONE", False)),
    ("h11 different customers on a device",
     "If the number of different customers among earlier logins or transfers from the same device in the 60 minutes "
     "before this event is more than 2, hold it for the analysts as an account takeover and keep checking the rest.",
     R(L("f.dev_people_60m", "gt", 2), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h12 different devices",
     "If the number of different devices among earlier logins of the same customer in the 60 minutes before this "
     "event is 3 or more, hold it for the analysts as an account takeover and keep checking the rest.",
     R(L("f.devices_60m", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h13 last out memo",
     "Decline it as mule activity and don't check any further rules when the memo of the account's latest earlier "
     "transfer or MFS cash-out contains any of these, ignoring case: \"forward\", \"pass on\".",
     R(L("f.last_out_memo", "contains_any", ["forward", "pass on"]), "DECLINE", "MULE_ACTIVITY", True)),
    ("h14 percentage",
     "If the amount as a percentage of the customer's average monthly outgoing amount is more than 500, hold it for "
     "the analysts as an account takeover and keep checking the rest.",
     R(L("txn.amount_pct_of_monthly_avg", "gt", 500), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h15 plain eq number",
     "If the customer's average monthly outgoing amount is 0, approve it with no fraud reason and keep checking the rest.",
     R(L("event.customer.avg_monthly_out", "eq", 0), "APPROVE", "NONE", False)),
    ("h16 beneficiary + new payee",
     "If the payee was added as a beneficiary 10 minutes ago or less and the transfer goes to a payee they have never "
     "paid before, decline it as a social engineering scam and keep checking the rest.",
     R(ALL(L("counterparty.mins_since_beneficiary_add", "lte", 10), L("counterparty.is_new", "eq", True)),
       "DECLINE", "SOCIAL_ENGINEERING_SCAM", False)),
    ("h17 cash-outs per customer 60",
     "If the number of earlier MFS cash-outs of the same customer in the 60 minutes before this event is 4 or more, "
     "hold it for the analysts as mule activity and keep checking the rest.",
     R(L("f.cash_count_60m", "gte", 4), "HOLD", "MULE_ACTIVITY", False)),
    ("h18 largest transfer",
     "If the largest amount among earlier transfers of the same account in the 60 minutes before this event is more "
     "than 50000, hold it as an account takeover and keep checking the rest.",
     R(L("f.tr_max_60m", "gt", 50000), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h19 transfers or logins sum",
     "If the total amount of earlier transfers or logins of the same customer in the 60 minutes before this event is "
     "70000 or more, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(L("f.cust_amt_60m", "gte", 70000), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h20 source country none of",
     "If the source country is none of these: \"MY\", \"SA\", \"AE\", hold it for the analysts with no fraud reason "
     "and keep checking the rest.",
     R(L("event.source_country", "not_in", ["MY", "SA", "AE"]), "HOLD", "NONE", False)),
    ("h21 bills + biller",
     "If the account has made 1 or more bill payments in the 20 minutes before this one and the kind of bill is "
     "\"ELECTRICITY\", approve it with no fraud reason and don't check any further rules.",
     R(ALL(L("f.bills_20m", "gte", 1), L("event.biller_category", "eq", "ELECTRICITY")), "APPROVE", "NONE", True)),
    ("h22 cash-outs 10 + cash max 45",
     "If the number of earlier MFS cash-outs of the same account in the 10 minutes before this event is 2 or more, and "
     "the largest amount among earlier MFS cash-outs of the same account in the 45 minutes before this event is at "
     "least 20000, decline it as mule activity and keep checking the rest.",
     R(ALL(L("f.cashouts_10m", "gte", 2), L("f.cash_max_45m", "gte", 20000)), "DECLINE", "MULE_ACTIVITY", False)),
    ("h23 not home",
     "If it is not the case that the payment was made from the customer's usual city, hold it for the analysts as an "
     "account takeover and keep checking the rest.",
     R(NOT(L("txn.geo_is_home", "eq", True)), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h24 device change + new device",
     "If the customer's latest device change was 30 minutes ago or less and the new device of the customer's latest "
     "device change is \"D-777\", decline it as an account takeover and don't check any further rules.",
     R(ALL(L("f.mins_since_device_change", "lte", 30), L("f.new_device", "eq", "D-777")), "DECLINE", "ACCOUNT_TAKEOVER", True)),
    ("h25 undefined window 45 for outgoing",
     f"If the account has sent 5 or more {OUT} in the 45 minutes before this one, hold it as mule activity and keep "
     "checking the rest.",
     R(L("UNDEFINED", "gte", 5), "HOLD", "MULE_ACTIVITY", False)),
    ("h26 account age lt",
     "If the account was opened less than 30 days ago and the amount is at least 20000 Taka, hold it as an account "
     "takeover and keep checking the rest.",
     R(ALL(L("event.customer.account_age_days", "lt", 30), L("event.amount", "gte", 20000)), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("h27 first paid days lt",
     "If the customer first paid this payee less than 2 days ago, hold it for the analysts as a social engineering "
     "scam and keep checking the rest.",
     R(L("counterparty.first_seen_days", "lt", 2), "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("h28 bank + account list",
     "If the payee's bank is \"Eastern Bank\" and the payee's account is one of these: \"X-771\", \"X-772\", decline it "
     "as mule activity, freeze the account, and don't check any further rules.",
     R(ALL(L("event.counterparty.bank", "eq", "Eastern Bank"), L("event.counterparty.account_id", "in", ["X-771", "X-772"])),
       "DECLINE", "MULE_ACTIVITY", True, True)),
    ("h29 two things, incl. this one",
     "Decline it as mule activity, and keep checking the rest, when two things come together: the number of "
     "different sending accounts among transfers to the same payee account in the 30 minutes before this event, this "
     "one included, is 5 or more, and the amount is 1000 or less.",
     R(ALL(L("f.cp_senders_30m", "gte", 5), L("event.amount", "lte", 1000)), "DECLINE", "MULE_ACTIVITY", False)),
    ("h30 sum incl 30 alone",
     f"If the total amount of {OUT} of the same account in the 30 minutes before this event, this one included, is "
     "more than 60000, decline it as an account takeover and keep checking the rest.",
     R(L("f.out_sum_30m_inc", "gt", 60000), "DECLINE", "ACCOUNT_TAKEOVER", False)),
]


# Second fresh batch (written after tuning on HELD_OUT) plus texts the parser must refuse.
FRESH = [
    ("f01 there have been N failed logins",
     "If there have been 3 or more failed logins by the customer in the 20 minutes before this event, decline it as "
     "an account takeover and keep checking the rest.",
     R(L("f.failed_logins_20m", "gte", 3), "DECLINE", "ACCOUNT_TAKEOVER", False)),
    ("f02 three sentences",
     "Hold it for the analysts as card testing. The rule applies when the same card has made 4 or more card payments "
     "in the 15 minutes before this one. Keep checking the rest.",
     R(L("f.card_txn_15m", "gte", 4), "HOLD", "CARD_TESTING", False)),
    ("f03 comma inside a quoted value",
     "If the payee's name is \"Mirpur, Dhaka Traders\" and the amount is more than 9000, hold it as mule activity and "
     "keep checking the rest.",
     R(ALL(L("event.counterparty.name", "eq", "Mirpur, Dhaka Traders"), L("event.amount", "gt", 9000)),
       "HOLD", "MULE_ACTIVITY", False)),
    ("f04 and + either",
     "If the amount is at least 5000 Taka and either the payee's name is \"A1 Store\" or the customer is one of our "
     "student customers, hold it for the analysts as a social engineering scam and keep checking the rest.",
     R(ALL(L("event.amount", "gte", 5000), ANY(L("event.counterparty.name", "eq", "A1 Store"),
                                               L("event.customer.segment", "eq", "STUDENT"))),
       "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("f05 any-of with semicolons and a both-group",
     "Decline it as an account takeover, and don't check any further rules, when any one of these is true: both the "
     "customer's latest SIM swap was 30 minutes ago or less and the amount is 20000 or more; the customer has failed "
     "to log in 3 or more times in the 30 minutes before this event.",
     R(ANY(ALL(L("f.mins_since_sim_swap", "lte", 30), L("event.amount", "gte", 20000)),
           L("f.failed_logins_30m", "gte", 3)), "DECLINE", "ACCOUNT_TAKEOVER", True)),
    ("f06 list of numbers",
     "If the hour a clock in Dhaka showed is one of these: 0, 1, 2, 3, approve it with no fraud reason and keep "
     "checking the rest.",
     R(L("txn.hour", "in", [0, 1, 2, 3]), "APPROVE", "NONE", False)),
    ("f07 unquoted enum list",
     "If the rail is none of these: NPSB, INTERNAL, hold it for the analysts with no fraud reason and keep checking "
     "the rest.",
     R(L("event.rail", "not_in", ["NPSB", "INTERNAL"]), "HOLD", "NONE", False)),
    ("f08 not over a plain-word enum",
     "If the customer was last active at least 90 days before tonight and it is not the case that the payment was "
     "sent by INTERNAL, decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
     R(ALL(L("event.customer.last_active_days", "gte", 90), NOT(L("event.rail", "eq", "INTERNAL"))),
       "DECLINE", "DORMANT_REACTIVATION", True, True)),
    ("f09 balance with 'just before this event'",
     "If what the customer could still spend from the account just before this event is less than 500 Taka, hold it "
     "as an account takeover and keep checking the rest.",
     R(L("account.balance", "lt", 500), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("f10 card count 10",
     "If the number of earlier card payments of the same card in the 10 minutes before this event is at least 6, "
     "decline it as card testing and keep checking the rest.",
     R(L("f.card_count_10m", "gte", 6), "DECLINE", "CARD_TESTING", False)),
    ("f11 senders incl 60",
     "If the number of different sending accounts among transfers to the same payee account in the 60 minutes before "
     "this event, this one included, is more than 10, decline it as mule activity, freeze the account, and don't "
     "check any further rules.",
     R(L("f.senders_to_cp_60m", "gt", 10), "DECLINE", "MULE_ACTIVITY", True, True)),
    ("f12 neq memo",
     "Approve it with no fraud reason, and keep checking the rest, if the memo is something other than \"test\".",
     R(L("event.memo", "neq", "test"), "APPROVE", "NONE", False)),
    ("f13 home city eq",
     "If the customer's usual city is \"Khulna\" and the amount is 1000 or more, hold it as an account takeover and "
     "keep checking the rest.",
     R(ALL(L("event.customer.home_geo", "eq", "Khulna"), L("event.amount", "gte", 1000)), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("f14 keyword-table wording with 'or' inside",
     "If the customer's usual city or district is \"Khulna\", hold it as an account takeover and keep checking the rest.",
     R(L("event.customer.home_geo", "eq", "Khulna"), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("f15 event type",
     "If the event type is \"TRANSFER\" and the amount is more than 1000, hold it as mule activity and keep checking "
     "the rest.",
     R(ALL(L("event.type", "eq", "TRANSFER"), L("event.amount", "gt", 1000)), "HOLD", "MULE_ACTIVITY", False)),
    ("n01 two decisions -> refuse",
     "Decline it as an account takeover and approve it with no fraud reason if the amount is 5 or more, and keep "
     "checking the rest.", None),
    ("n02 stop flag not said -> refuse",
     "If the amount is 100 or more, hold it as mule activity.", None),
    ("n03 freeze on a HOLD -> refuse",
     "Hold it as mule activity, freeze the account and keep checking the rest if the amount is 5 or more.", None),
]


def night0_cases():
    out = []
    cache = json.load(open(ROOT / "rule_cache.json", encoding="utf-8"))
    for text, compiled in cache.items():
        out.append((f"Night 0: {text[:40]}...", text, compiled))
    return out


async def wiring() -> bool:
    """LLM unavailable: a parseable rule is live at once (via the parser), an unparseable one is a placeholder."""
    from app.llm.router import LLMRouter
    from app.rules import compiler
    llm = LLMRouter()
    good = CASES[1][1]                                   # Night 0 R-ATO-03 text
    rs = {"version": "W", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "R-GOOD", "priority": 1, "enabled": True, "text": good},
        {"id": "R-BAD", "priority": 2, "enabled": True, "text": "Something the parser cannot read at all."}]}
    compiled = await compiler.compile_ruleset(llm, rs)
    by_id = {r.id: r for r in compiled.rules}
    ok_good = (not by_id["R-GOOD"].placeholder and by_id["R-GOOD"].decision == "HOLD"
               and same({"when": by_id["R-GOOD"].when, "then": {"decision": "HOLD", "reason": by_id["R-GOOD"].reason,
                                                                  "freeze": by_id["R-GOOD"].freeze},
                         "stop": by_id["R-GOOD"].stop}, CASES[1][2]))
    ok_bad = by_id["R-BAD"].placeholder and by_id["R-BAD"].when == compiler.NEVER
    await asyncio.sleep(0.6)                             # let the background retries give up
    await llm.aclose()
    print(f"wiring: parseable rule live via parser: {'OK' if ok_good else 'FAIL'}; "
          f"unparseable rule stays a placeholder: {'OK' if ok_bad else 'FAIL'}")
    return ok_good and ok_bad


def main() -> int:
    if "--held-out" in sys.argv:
        cases = HELD_OUT
    elif "--fresh" in sys.argv:
        cases = FRESH
    else:
        cases = [(n, t, e) for n, t, e in CASES] + night0_cases() + EXTRA + HELD_OUT + FRESH
    ok = declined = wrong = 0
    for name, text, expected in cases:
        got = parse_rule(text)
        if expected is None:
            good = got is None
        else:
            good = got is not None and same(got, expected)
        if good:
            ok += 1
            continue
        if got is None:
            declined += 1
            print(f"DECLINED  {name}")
        else:
            wrong += 1
            print(f"WRONG     {name}\n    got      {json.dumps(got, ensure_ascii=False)}"
                  f"\n    expected {json.dumps(expected, ensure_ascii=False)}")
    print(f"\n{ok}/{len(cases)} parsed correctly, {declined} declined (left to LLM/placeholder), {wrong} WRONG")
    wired = asyncio.run(wiring())
    return 1 if wrong or not wired else 0


if __name__ == "__main__":
    sys.exit(main())
