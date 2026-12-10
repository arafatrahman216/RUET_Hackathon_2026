"""Live LLM compile suite: English rule text -> compiled rule, through the service's real
compiler path (LLM router, validation, one retry, real COMPILE_BUDGET_S deadline).

Comparison is semantic: all/any children are order-insensitive, single-child all/any are
unwrapped, nested same-kind groups are flattened, and any fact outside the keyword table counts
as UNDEFINED (it reads as missing either way).
"""
import asyncio
import json
import time

from tests.helpers import ALL, ANY, NOT, L, R

OUT = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"
CASES = [
    ("Night 0 R-2 / R-ATO-02 (outcome first)",
     "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.",
     R(ALL(L("f.mins_since_sim_swap", "lte", 60), L("counterparty.is_new", "eq", True),
           ANY(L("event.amount", "gte", 50000), L("f.out_count_10m", "gte", 1))), "DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    ("Night 0 R-2 / R-ATO-03",
     "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     R(ALL(L("f.failed_logins_45m", "gte", 2), L("f.mins_since_sim_swap", "lte", 60)), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("distinct senders, this one included",
     "Hold it for the analysts as mule activity when the number of different sending accounts among transfers to the same payee account in the 15 minutes before this event, this one included, is 3 or more, and keep checking the rest.",
     R(L("f.senders_15m", "gte", 3), "HOLD", "MULE_ACTIVITY", False)),
    ("plain-word enums",
     "If the customer is one of our elderly customers and the payment was sent by RTGS, decline it as a social engineering scam and don't check any further rules.",
     R(ALL(L("event.customer.segment", "eq", "ELDERLY"), L("event.rail", "eq", "RTGS")), "DECLINE", "SOCIAL_ENGINEERING_SCAM", True)),
    ("contains_any with Bangla",
     "If the memo contains any of these, ignoring case: \"lottery\", \"পুরস্কার\", \"prize\", hold it for the analysts as a social engineering scam and keep checking the rest.",
     R(L("event.memo", "contains_any", ["lottery", "পুরস্কার", "prize"]), "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("not over a both-group",
     "If it is not the case that both the merchant's country is \"BD\" and the card was used at a point of sale, decline it as card testing and keep checking the rest.",
     R(NOT(ALL(L("event.merchant.country", "eq", "BD"), L("event.entry_mode", "eq", "POS"))), "DECLINE", "CARD_TESTING", False)),
    ("gt + none of (one element)",
     "If the amount is more than 20000 and the payee's account is none of these: \"X-100\", hold it as an account takeover and keep checking the rest.",
     R(ALL(L("event.amount", "gt", 20000), L("event.counterparty.account_id", "not_in", ["X-100"])), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("small card payments + freeze",
     "Decline it as card testing, freeze the account, and don't check any further rules when the same card has already made 3 or more card payments of 100 Taka or less in the 10 minutes before this one.",
     R(L("f.small_card_10m", "gte", 3), "DECLINE", "CARD_TESTING", True, True)),
    ("dormant",
     "If the customer was last active 180 or more days before tonight and the transfer goes to a payee they have never paid before, decline it as a dormant reactivation and keep checking the rest.",
     R(ALL(L("event.customer.last_active_days", "gte", 180), L("counterparty.is_new", "eq", True)), "DECLINE", "DORMANT_REACTIVATION", False)),
    ("type trap: the number 1",
     "If whether the payee is new equals the number 1, approve it with no fraud reason and keep checking the rest.",
     R(L("counterparty.is_new", "eq", 1), "APPROVE", "NONE", False)),
    ("type trap: the string",
     "If the amount is equal to the string \"7000\", hold it for the analysts as mule activity and don't check any further rules.",
     R(L("event.amount", "eq", "7000"), "HOLD", "MULE_ACTIVITY", True)),
    ("is missing or null",
     "If the memo is missing or null, hold it for the analysts as a social engineering scam and keep checking the rest.",
     R(L("event.memo", "is_missing"), "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("undefined fact",
     "If the customer's risk score is more than 80, decline it as an account takeover and don't check any further rules.",
     R(L("UNDEFINED", "gt", 80), "DECLINE", "ACCOUNT_TAKEOVER", True)),
    ("undefined window (failed logins 15 m)",
     "If the customer has failed to log in 3 or more times in the 15 minutes before this event, hold it for the analysts as an account takeover and keep checking the rest.",
     R(L("UNDEFINED", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("look-alike: 60 m count vs sum incl.",
     f"Hold it for the analysts as mule activity and keep checking the rest when either the account has sent 4 or more {OUT} in the 60 minutes before this one, or the total amount of {OUT} from this account in the 30 minutes before this event, this one included, is 50000 or more.",
     R(ANY(L("f.out_cnt_60m", "gte", 4), L("f.out_sum_30m_inc", "gte", 50000)), "HOLD", "MULE_ACTIVITY", False)),
    ("empty list / empty group",
     "If the merchant category is one of an empty list of values, which is never true, or all of an empty list of conditions are met, which is always true, approve it with no fraud reason and don't check any further rules.",
     R(ANY(L("event.merchant.category", "in", []), ALL()), "APPROVE", "NONE", True)),
    ("beneficiary minutes + lt",
     "If the payee was added as a beneficiary less than 30 minutes ago and the amount is 25000 Taka or more, decline it as a social engineering scam, freeze the account, and don't check any further rules.",
     R(ALL(L("counterparty.mins_since_beneficiary_add", "lt", 30), L("event.amount", "gte", 25000)), "DECLINE", "SOCIAL_ENGINEERING_SCAM", True, True)),
    ("negative number + neq",
     "If the hour a clock in Dhaka showed is something other than -5 and the age band of the customer is aged 60 or more, approve it with no fraud reason and keep checking the rest.",
     R(ALL(L("txn.hour", "neq", -5), L("event.customer.age_band", "eq", "60+")), "APPROVE", "NONE", False)),
]


def norm(c):
    from app.features import KNOWN_FACTS
    if not isinstance(c, dict):
        return ("bad", json.dumps(c))
    for k in ("all", "any"):
        if k in c:
            kids = []
            for x in c[k]:
                n = norm(x)
                kids += list(n[1]) if n[0] == k else [n]
            if len(kids) == 1:
                return kids[0]
            return (k, tuple(sorted(kids, key=repr)))
    if "not" in c:
        return ("not", norm(c["not"]))
    f = c.get("fact")
    f = f if f in KNOWN_FACTS else "UNDEFINED"
    v = None if c.get("op") == "is_missing" else c.get("value")
    return ("leaf", f, c.get("op"), json.dumps(v, ensure_ascii=False))


def same(a, b) -> bool:
    return (norm(a["when"]) == norm(b["when"]) and a["then"]["decision"] == b["then"]["decision"]
            and a["then"]["reason"] == b["then"]["reason"]
            and bool(a["then"].get("freeze", False)) == bool(b["then"].get("freeze", False))
            and a["stop"] == b["stop"])


async def run_llm_suite() -> list[str]:
    from dotenv import dotenv_values
    from app import config
    from app.llm.router import LLMRouter
    from app.rules import compiler

    env = dotenv_values(".env")
    config.GEMINI_API_KEYS = [k.strip() for k in (env.get("GEMINI_API_KEYS") or "").split(",") if k.strip()]
    config.OMNIROUTE_BASE_URL = env.get("OMNIROUTE_BASE_URL") or ""
    config.OMNIROUTE_MODEL = env.get("OMNIROUTE_MODEL") or ""
    config.OMNIROUTE_API_KEY = env.get("OMNIROUTE_API_KEY") or ""
    router = LLMRouter()
    rows = ["## Live LLM compile suite", "",
            f"Model `{config.GEMINI_MODEL}`, with {len(config.GEMINI_API_KEYS)} Gemini key(s) and OmniRoute "
            f"{'on' if router.omniroute.enabled else 'off'}. Each case runs the service's own compile path, with "
            f"`COMPILE_BUDGET_S={config.COMPILE_BUDGET_S}` and `LLM_ATTEMPT_TIMEOUT_S={config.LLM_ATTEMPT_TIMEOUT_S}`. "
            "The cases run 4 at a time, the way a SESSION_START compiles its rules.", "",
            "| # | Case | Result | Time | Detail |", "|---:|---|:---:|---:|---|"]
    sem = asyncio.Semaphore(4)

    async def one(i, name, text, expected):
        async with sem:
            compiler._cache.pop(text, None)
            t = time.perf_counter()
            try:
                got = await compiler.compile_text(router, text, time.monotonic() + config.COMPILE_BUDGET_S)
                ok, detail = same(got, expected), ""
                if not ok:
                    detail = "got `" + json.dumps(got, ensure_ascii=False) + "`"
            except Exception as e:  # noqa: BLE001
                ok, detail = None, f"{type(e).__name__}: {str(e)[:160]}"
            return i, name, ok, time.perf_counter() - t, detail

    res = await asyncio.gather(*(one(i, *c) for i, c in enumerate(CASES, 1)))
    await router.aclose()
    for i, name, ok, secs, detail in res:
        verdict = "PASS" if ok else ("ERROR" if ok is None else "WRONG")
        print(f"LLM {verdict:<5} {secs:5.2f}s  {name}  {detail[:200]}")
        rows.append(f"| {i} | {name} | {verdict} | {secs:.2f} s | {detail.replace('|', '/')} |")
    n_ok = sum(1 for r in res if r[2])
    times = sorted(r[3] for r in res)
    rows += ["", f"**{n_ok}/{len(res)} compiled correctly.** Compile time: median {times[len(times) // 2]:.2f} s, "
             f"max {times[-1]:.2f} s (limit: 8 s for the whole request).", ""]
    return rows
