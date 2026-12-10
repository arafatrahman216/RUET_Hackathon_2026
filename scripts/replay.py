"""Replay a night file (Night 0 format) against the service and diff every graded field.

    python scripts/replay.py Problem_md/examples/Night_Watch_Night_0.json [--url http://localhost:8000]

Deliveries are sent in file order; consecutive deliveries of an "ooo" wave block are sent
concurrently in the wave's `order`, with a small stagger (the grader uses <= 100 ms).
Use a fresh session_id per run (restart the server, or edit the file) since state persists.
"""
import argparse
import asyncio
import json
import sys

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts", "error")


def diff(expected: dict, got: dict) -> list[str]:
    out = []
    for k in GRADED:
        if k == "facts":
            for fk, fv in (expected.get("facts") or {}).items():
                if (got.get("facts") or {}).get(fk) != fv:
                    out.append(f"facts.{fk}: expected {fv!r} got {(got.get('facts') or {}).get(fk)!r}")
        elif k in expected and expected.get(k) != got.get(k):
            out.append(f"{k}: expected {expected.get(k)!r} got {got.get(k)!r}")
    return out


async def main(path: str, url: str) -> int:
    night = json.load(open(path, encoding="utf-8"))
    waves = [w for w in night.get("waves", []) if w.get("kind") == "ooo"]
    deliveries = night["deliveries"]
    failures = 0
    async with httpx.AsyncClient(base_url=url, timeout=10) as c:
        async def send(d, delay=0.0):
            await asyncio.sleep(delay)
            r = await c.post("/decide", json=d["event"])
            return d, r

        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block = [x for x in deliveries[i:] if x.get("wave") == "ooo" and x.get("block") == d.get("block")]
                order = waves[d.get("block", 0)]["order"] if d.get("block", 0) < len(waves) else None
                by_seq = {x["event"]["seq"]: x for x in block}
                seqs = order or list(by_seq)
                results = await asyncio.gather(*(send(by_seq[s], 0.05 * n) for n, s in enumerate(seqs)))
                i += len(block)
            else:
                results = [await send(d)]
                i += 1
            for dd, r in results:
                got = r.json()
                problems = ([f"status: expected {dd['status']} got {r.status_code}"]
                            if r.status_code != dd["status"] else []) + diff(dd["body"], got)
                seq, typ = dd["event"].get("seq"), dd["event"].get("type")
                print(f"seq {seq:>3} {typ:<16} {'OK' if not problems else 'FAIL'}")
                for p in problems:
                    print(f"      {p}")
                failures += bool(problems)
    print(f"\n{len(deliveries) - failures}/{len(deliveries)} deliveries match")
    return 1 if failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("night")
    ap.add_argument("--url", default="http://localhost:8000")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.night, a.url)))
