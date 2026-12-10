"""Contract fuzz test for POST /decide and GET/HEAD /health. In-process, no network, no LLM.

    python -m tests.fuzz_contract              # local app
    python -m tests.fuzz_contract --url URL    # a deployed service (no LLM calls: rules come from the cache texts)

Every event type is mutated field by field (deleted, null, wrong type, out of range, huge,
unicode ...) plus non-object / broken bodies. Every reply must follow the published format:
  - status is 200, 400, 409 or 422 (never 500 or anything else), body is a JSON object, fast;
  - an error is exactly {"error": CODE} with the status the spec gives that code;
  - 200 on a non-money event is exactly the plain ACK;
  - 200 on a money event has decision/reason_codes/matched_rules/actions/balance_after/explanation
    with the right types (facts, when present, is an object).
"""
import asyncio
import copy
import json
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update(GEMINI_API_KEYS="", GROQ_API_KEYS="", OMNIROUTE_BASE_URL="", OMNIROUTE_MODEL="",
                  RULE_CACHE_PATH="", BACKGROUND_COMPILE_S="0")

import httpx  # noqa: E402

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
ERRORS = {"MALFORMED_JSON": 400, "MISSING_FIELD": 400, "INVALID_FIELD": 400, "UNKNOWN_TYPE": 400,
          "UNKNOWN_SESSION": 400, "UNKNOWN_ACCOUNT": 400, "PAYLOAD_MISMATCH": 409, "STALE_SEQ": 409,
          "COMPILATION_FAILED": 422}
MONEY = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING", "DORMANT_REACTIVATION",
           "NONE", "ACCOUNT_FROZEN", "INSUFFICIENT_FUNDS", "HOLD_CAPACITY_EXCEEDED"}
# Night 0's R-ATO-03 text: in rule_cache.json, so the deployed service never needs an LLM for it
RULE_TEXT = ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their "
             "SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep "
             "checking the rest.")
WEIRD = [None, "", "x", "ক্যাশ́", -1, 0, 1.5, True, False, [], {}, [1, 2], {"a": 1}, 10 ** 30, -10 ** 30,
         "2026-12-10T23:00:00Z", "2026-13-45T25:61:61+06:00", "A-404", "X-1", "NaN", "\x00"]


def cust(cid="C-1"):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900, "last_active_days": 1,
            "avg_monthly_out": 3000, "home_geo": "Rajshahi"}


def ts(m):
    from datetime import datetime, timedelta
    return (datetime(2026, 12, 10, 22, 0) + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def bases(sid, seq, m):
    e = lambda typ, **f: {"session_id": sid, "seq": seq, "type": typ, "ts": ts(m), "received_at": ts(m), **f}  # noqa: E731
    money = dict(customer=cust(), account_id="A-1", amount=100)
    return [
        e("LOGIN", customer=cust(), device_id="D-1", geo="Dhaka", success=False),
        e("SIM_SWAP", customer=cust()),
        e("DEVICE_CHANGE", customer=cust(), old_device_id="D-0", new_device_id="D-1"),
        e("PASSWORD_RESET", customer=cust(), device_id="D-1", method="SMS_OTP"),
        e("BENEFICIARY_ADD", customer=cust(), beneficiary={"account_id": "X-1", "bank": "B", "name": "N"}),
        e("TRANSFER", **money, rail="NPSB", device_id="D-1", geo="Dhaka", memo="hi",
          counterparty={"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}),
        e("TRANSFER", **money, rail="INTERNAL", device_id="D-1", geo="Dhaka",
          counterparty={"account_id": "A-2", "bank": "Byte City Bank", "name": "N", "first_seen": "2025-01-01"}),
        e("MFS_CASHOUT", **money, agent_id="AG-1", geo="Dhaka"),
        e("CARD_TXN", **money, card_id="K-1", merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS"),
        e("BILL_PAY", **money, biller_category="GAS"),
        e("SALARY_CREDIT", **money, source="Acme"),
        e("REMITTANCE_IN", **money, source_country="MY"),
        e("ANALYST_VERDICT", ref_seq=1, verdict="FRAUD"),
        e("RULES_UPDATE", rules={"version": "F", "default": {"decision": "APPROVE", "reason": "NONE"},
                                 "rules": [{"id": "R-1", "priority": 1, "enabled": True, "text": RULE_TEXT}]}),
    ]


def paths(obj, prefix=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield prefix + (k,)
            yield from paths(v, prefix + (k,))


def mutate(ev, path, value, delete=False):
    ev = copy.deepcopy(ev)
    cur = ev
    for k in path[:-1]:
        cur = cur[k]
    if delete:
        del cur[path[-1]]
    else:
        cur[path[-1]] = value
    return ev


def contract(status, body, ev, ms):
    """Return a list of contract violations for one reply."""
    bad = []
    if status not in (200, 400, 409, 422):
        bad.append(f"status {status}")
    if not isinstance(body, dict):
        return bad + [f"body not a JSON object: {str(body)[:80]}"]
    if ms > 8000:
        bad.append(f"took {ms:.0f} ms")
    if status != 200:
        if set(body) != {"error"} or body.get("error") not in ERRORS:
            bad.append(f"error body {body}")
        elif ERRORS[body["error"]] != status:
            bad.append(f"{body['error']} with status {status}")
        return bad
    typ = ev.get("type") if isinstance(ev, dict) else None
    if typ not in MONEY:
        if body != ACK:
            bad.append(f"non-money 200 is not the plain ACK: {body}")
        return bad
    if body.get("decision") not in ("APPROVE", "HOLD", "DECLINE"):
        bad.append(f"decision {body.get('decision')}")
    rc = body.get("reason_codes")
    if not (isinstance(rc, list) and rc and all(r in REASONS for r in rc)):
        bad.append(f"reason_codes {rc}")
    if isinstance(rc, list) and len(rc) > 1 and "NONE" in rc:
        bad.append(f"NONE next to other reasons: {rc}")
    if not (isinstance(body.get("matched_rules"), list) and all(isinstance(x, str) for x in body["matched_rules"])):
        bad.append("matched_rules")
    acts = body.get("actions")
    if not (isinstance(acts, list) and all(a.get("type") == "FREEZE" and isinstance(a.get("account_id"), str)
                                           for a in acts) and len(acts) <= 1):
        bad.append(f"actions {acts}")
    if not (isinstance(body.get("balance_after"), int) and not isinstance(body.get("balance_after"), bool)):
        bad.append(f"balance_after {body.get('balance_after')!r}")
    if not isinstance(body.get("explanation"), str):
        bad.append("explanation")
    if "facts" in body and not isinstance(body["facts"], dict):
        bad.append("facts")
    return bad


async def main(url: str | None) -> int:
    if url:
        client = httpx.AsyncClient(base_url=url, timeout=10)
    else:
        from app import main as app_main
        from app.llm.router import LLMRouter
        from app.rules import compiler
        compiler._cache.update(json.load(open(ROOT / "rule_cache.json", encoding="utf-8")))
        app_main.llm = LLMRouter()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app_main.app), base_url="http://t", timeout=10)
    rng = random.Random(7)
    sid = f"FUZZ-{int(time.time())}"
    violations, n, slow = [], 0, []

    async def send(ev=None, raw=None, label=""):
        nonlocal n
        n += 1
        t = time.perf_counter()
        try:
            if raw is not None:
                r = await client.post("/decide", content=raw, headers={"content-type": "application/json"})
            else:
                r = await client.post("/decide", json=ev)
        except httpx.HTTPError as e:
            ms = (time.perf_counter() - t) * 1000
            violations.append(f"{label}: no answer ({type(e).__name__}) after {ms:.0f} ms")
            return None, None
        ms = (time.perf_counter() - t) * 1000
        slow.append((ms, label))
        try:
            body = r.json()
        except ValueError:
            body = r.text
        if r.headers.get("content-type", "").split(";")[0] != "application/json":
            violations.append(f"{label}: content-type {r.headers.get('content-type')}")
        for v in contract(r.status_code, body, ev, ms):
            violations.append(f"{label}: {v}")
        return r.status_code, body

    async with client:
        h = await client.get("/health")
        hh = await client.head("/health")
        if h.status_code != 200 or h.json() != {"status": "ok"} or hh.status_code != 200:
            violations.append(f"/health GET {h.status_code} {h.text[:60]} HEAD {hh.status_code}")
        start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0), "config": {
            "night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": 3, "gap_timeout_ms": 1,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10 ** 9},
                         {"account_id": "A-2", "customer_id": "C-2", "balance": 0}],
            "rules": {"version": "F0", "default": {"decision": "APPROVE", "reason": "NONE"},
                      "rules": [{"id": "R-1", "priority": 1, "enabled": True, "text": RULE_TEXT}]}}}
        # broken SESSION_STARTs first (each must be a clean 400), then the real one
        for p in list(paths(start)):
            if p[0] in ("session_id",):
                continue
            await send(mutate(start, p, None, delete=True), label=f"SESSION_START del {'.'.join(p)}")
            await send(mutate(start, p, rng.choice(WEIRD)), label=f"SESSION_START weird {'.'.join(p)}")
        await send(start, label="SESSION_START")
        await send(start, label="SESSION_START duplicate")
        for raw in (b"", b"{", b"[1,2]", b"null", b"42", b'"x"', b"\xef\xbb\xbf{}", b"\xff\xfe", b"[" * 5000,
                    b'{"session_id": NaN}', json.dumps({"a": 1}).encode()):
            await send(raw=raw, label=f"raw {raw[:12]!r}")
        seq, minute = 2, 1
        for _round in range(3):
            for base in bases(sid, seq, minute):
                for p in list(paths(base)):
                    for ev in (mutate(base, p, None, delete=True), mutate(base, p, None),
                               mutate(base, p, rng.choice(WEIRD)), mutate(base, p, rng.choice(WEIRD))):
                        if isinstance(ev.get("seq"), int) and not isinstance(ev.get("seq"), bool):
                            ev["seq"] = seq
                        status, _ = await send(ev, label=f"{base['type']} {'.'.join(map(str, p))}")
                        if status == 200 or (status == 422):
                            seq += 1                                   # it took its turn
                            minute += 1
                valid = dict(base, seq=seq, ts=ts(minute), received_at=ts(minute))
                status, body = await send(valid, label=f"{base['type']} valid")
                if status != 200:
                    violations.append(f"{base['type']} valid event got {status} {body}")
                await send(valid, label=f"{base['type']} duplicate")
                seq += 1
                minute += 1
    slow.sort(reverse=True)
    print("slowest:", "; ".join(f"{ms:.0f} ms {lab}" for ms, lab in slow[:5]))
    print(f"{n} requests, {len(violations)} contract violations")
    for v in violations[:40]:
        print("  ", v)
    return 1 if violations else 0


if __name__ == "__main__":
    u = sys.argv[sys.argv.index("--url") + 1] if "--url" in sys.argv else None
    sys.exit(asyncio.run(main(u)))
