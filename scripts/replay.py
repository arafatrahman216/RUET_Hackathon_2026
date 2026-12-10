"""Replay a night file (Night 0 format) against the service and diff every graded field.

    python scripts/replay.py Problem_md/examples/Night_Watch_Night_0.json [--url http://localhost:8000]

Deliveries are sent in file order; consecutive deliveries of an "ooo" wave block are sent
concurrently in the wave's `order`, with a small stagger (the grader uses <= 100 ms).
Use a fresh session_id per run (restart the server, or edit the file) since state persists.

Optional delivery fields (used by tests/scenarios, ignored in the official files):
  "raw":          send this string as the body instead of "event" (for MALFORMED_JSON)
  "absent_facts": fact names that must NOT appear in the response's facts
  "note":         free text shown on failure
"""
import argparse
import asyncio
import json
import sys

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "error")


def check(d: dict, status: int, got) -> list[str]:
    exp = d["body"]
    problems = [f"status: expected {d['status']} got {status}"] if status != d["status"] else []
    if not isinstance(got, dict):
        return problems + [f"body is not a JSON object: {got!r}"]
    for k in GRADED:
        if k in exp and exp[k] != got.get(k):
            problems.append(f"{k}: expected {exp[k]!r} got {got.get(k)!r}")
    got_facts = got.get("facts") or {}
    for fk, fv in (exp.get("facts") or {}).items():
        if fk not in got_facts or got_facts[fk] != fv or type(got_facts[fk]) is not type(fv):
            problems.append(f"facts.{fk}: expected {fv!r} got {got_facts.get(fk, '<absent>')!r}")
    for fk in d.get("absent_facts", []):
        if fk in got_facts:
            problems.append(f"facts.{fk} should be absent, got {got_facts[fk]!r}")
    return problems


async def replay(night: dict, client: httpx.AsyncClient, verbose: bool = True) -> int:
    """Send every delivery of `night` through `client`; return the number of mismatches."""
    waves = [w for w in night.get("waves", []) if w.get("kind") == "ooo"]
    deliveries = night["deliveries"]

    async def send(d, delay=0.0):
        await asyncio.sleep(delay)
        if "raw" in d:
            r = await client.post("/decide", content=d["raw"].encode(),
                                  headers={"content-type": "application/json"})
        else:
            r = await client.post("/decide", json=d["event"])
        try:
            body = r.json()
        except ValueError:
            body = r.text
        return d, r.status_code, body

    failures = 0
    i = 0
    while i < len(deliveries):
        d = deliveries[i]
        if d.get("wave") == "ooo":
            block = []
            while i < len(deliveries) and deliveries[i].get("wave") == "ooo" \
                    and deliveries[i].get("block") == d.get("block"):
                block.append(deliveries[i])
                i += 1
            b = d.get("block", 0)
            by_seq = {x["event"]["seq"]: x for x in block}
            seqs = waves[b]["order"] if b < len(waves) else list(by_seq)
            results = await asyncio.gather(*(send(by_seq[s], 0.05 * n) for n, s in enumerate(seqs)))
        else:
            results = [await send(d)]
            i += 1
        for dd, status, body in results:
            problems = check(dd, status, body)
            ev = dd.get("event") or {}
            label = f"seq {str(ev.get('seq', '-')):>3} {str(ev.get('type', 'raw body')):<16}"
            if verbose or problems:
                print(f"  {label} {'OK' if not problems else 'FAIL'}"
                      + (f"   ({dd['note']})" if problems and dd.get("note") else ""))
            for p in problems:
                print(f"        {p}")
            failures += bool(problems)
    print(f"  {len(deliveries) - failures}/{len(deliveries)} deliveries match")
    return failures


async def main(path: str, url: str) -> int:
    night = json.load(open(path, encoding="utf-8"))
    async with httpx.AsyncClient(base_url=url, timeout=10) as c:
        return 1 if await replay(night, c) else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("night")
    ap.add_argument("--url", default="http://localhost:8000")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.night, a.url)))
