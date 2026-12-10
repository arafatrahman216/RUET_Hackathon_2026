"""Night Watch test runner.

    .venv/bin/python -m tests.run_tests                 # offline, in-process, compiled rules injected
    .venv/bin/python -m tests.run_tests --llm           # also run the live LLM compile suite (uses .env keys)
    .venv/bin/python -m tests.run_tests --url https://… # replay against a deployed service (rules compiled by its LLM)
    .venv/bin/python -m tests.run_tests --export        # also write every scenario as a Night-0-style JSON

Writes tests/TEST_RESULTS.md. Each graded field of each response is one check, like the grader:
status/error, decision, reason_codes, matched_rules, actions, balance_after, and every value in facts.
"""
import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DIMS = ["Facts & features", "Rule engine", "Concurrency", "Out-of-order", "Consequences",
        "Ledger", "Idempotency", "Validation", "Isolation"]
MARKS = {"Facts & features": 18, "Rule engine": 14, "Concurrency": 12, "Out-of-order": 12,
         "Consequences": 12, "Ledger": 10, "Idempotency": 9, "Validation": 7, "Isolation": 6}
FIELDS = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


class Check:
    def __init__(self, scenario, seq, typ, dim, field, ok, expected=None, got=None, note="", assumed=False):
        self.__dict__.update(locals())
        del self.__dict__["self"]


def compare(sc_name, st, status, body, ms) -> list[Check]:
    ev = st["event"] or {}
    seq, typ = ev.get("seq", "-"), ev.get("type", "raw")
    mk = lambda dim, field, ok, exp=None, got=None, assumed=False: Check(  # noqa: E731
        sc_name, seq, typ, dim, field, ok, exp, got, st["note"], assumed)
    out = [mk(st["dim"], "status", status == st["status"], st["status"], status)]
    exp = st["body"]
    if not isinstance(body, dict):
        return out + [mk(st["dim"], "body", False, exp, body)]
    if st["status"] != 200:
        out.append(mk(st["dim"], "error", body.get("error") == exp.get("error"), exp.get("error"), body.get("error")))
    else:
        for f in FIELDS:
            if f in exp:
                out.append(mk(st["dim"], f, body.get(f) == exp[f], exp[f], body.get(f), f in st["assume"]))
        if exp.get("decision") == "ACK" and body.get("balance_after") is not None:
            out.append(mk(st["dim"], "balance_after", False, None, body.get("balance_after")))
        if "facts" in exp:
            got = body.get("facts") or {}
            for k, v in exp["facts"].items():
                same = k in got and got[k] == v and type(got[k]) is type(v)
                out.append(mk("Facts & features", f"facts.{k}", same, v, got.get(k, "<absent>")))
            for k in set(got) - set(exp["facts"]):
                out.append(mk("Facts & features", f"facts.{k} (unexpected)", False, "<absent>", got[k]))
    if st["min_ms"] is not None:
        out.append(mk(st["dim"], "latency>=min", ms >= st["min_ms"], f">= {st['min_ms']} ms", f"{ms:.0f} ms"))
    if st["max_ms"] is not None:
        out.append(mk(st["dim"], "latency<=max", ms <= st["max_ms"], f"<= {st['max_ms']} ms", f"{ms:.0f} ms"))
    return out


async def run_scenario(client, sc, latencies) -> tuple[list[Check], float]:
    checks: list[Check] = []
    t0 = time.perf_counter()

    async def send(st, delay=0.0):
        await asyncio.sleep(delay)
        t = time.perf_counter()
        if st["raw"] is not None:
            r = await client.post("/decide", content=st["raw"], headers={"content-type": "application/json"})
        else:
            r = await client.post("/decide", json=st["event"])
        ms = (time.perf_counter() - t) * 1000
        latencies.append(ms)
        try:
            body = r.json()
        except ValueError:
            body = r.text
        return st, r.status_code, body, ms

    for item in sc["steps"]:
        if "sleep_ms" in item:
            await asyncio.sleep(item["sleep_ms"] / 1000)
            continue
        if "group" in item:
            g = item["group"]
            res = await asyncio.gather(*(send(g[i], n * item["stagger_ms"] / 1000)
                                         for n, i in enumerate(item["order"])))
        else:
            res = [await send(item)]
        for st, status, body, ms in res:
            checks += compare(sc["name"], st, status, body, ms)
    return checks, time.perf_counter() - t0


def setup_offline(scenarios):
    os.environ.update(RULE_CACHE_PATH="", GEMINI_API_KEYS="", GROQ_API_KEYS="", OMNIROUTE_BASE_URL="", OMNIROUTE_MODEL="",
                      HARD_CAP="true", BACKGROUND_COMPILE_S="2")
    import httpx
    from app import main
    from app.llm.router import LLMRouter
    from app.rules import compiler
    seed = json.load(open(ROOT / "rule_cache.json", encoding="utf-8"))
    compiler._cache.update(seed)
    for sc in scenarios:
        compiler._cache.update(sc["compiled"])
    main.llm = LLMRouter()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test", timeout=10)


def export(scenarios):
    out = ROOT / "tests" / "nights"
    out.mkdir(exist_ok=True)
    for sc in scenarios:
        dels, waves = [], []
        for item in sc["steps"]:
            items = item.get("group") or ([item] if "event" in item else [])
            if "group" in item:
                waves.append({"kind": "ooo", "order": [item["group"][i]["event"]["seq"] for i in item["order"]]})
            for st in items:
                dels.append({"event": st["event"] if st["raw"] is None else st["raw"],
                             "wave": "ooo" if "group" in item else "seq",
                             **({"block": len(waves) - 1} if "group" in item else {}),
                             "status": st["status"], "body": st["body"], "note": st["note"]})
        name = sc["name"].split()[0]
        json.dump({"night": name, "desc": sc["desc"], "waves": waves, "deliveries": dels},
                  open(out / f"{name}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return out


def pct(a, b):
    return f"{100 * a / b:.1f}%" if b else "n/a"


def report(mode, results, latencies, wall, llm_rows=None) -> str:
    all_checks = [c for _, cs, _ in results for c in cs]
    strict = [c for c in all_checks if not c.assumed]
    assumed = [c for c in all_checks if c.assumed]
    passed = sum(c.ok for c in strict)
    L = [f"# Night Watch: Test Results", "",
         f"- **Run:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} · mode `{mode}` · {wall:.1f} s wall time",
         f"- **Scenarios:** {sum(all(c.ok for c in cs if not c.assumed) for _, cs, _ in results)}/{len(results)} fully passing",
         f"- **Checks (spec-derived):** {passed}/{len(strict)} passed ({pct(passed, len(strict))})",
         f"- **Checks resting on an open assumption** (multi-rule combine policy): {sum(c.ok for c in assumed)}/{len(assumed)} agree with `RULE_COMBINE=severity`",
         "", "Every graded field of every response counts as one check, the same way the grader counts them. "
         "Expected answers were worked out by hand from the spec. They were never taken from the service's own output.", ""]

    L += ["## By scoring dimension", "", "| Dimension | Marks | Checks passed | Pass rate | Indicative marks |", "|---|---:|---:|---:|---:|"]
    tot = 0.0
    for d in DIMS:
        cs = [c for c in strict if c.dim == d]
        ok = sum(c.ok for c in cs)
        m = MARKS[d] * ok / len(cs) if cs else 0
        tot += m if cs else 0
        L.append(f"| {d} | {MARKS[d]} | {ok}/{len(cs)} | {pct(ok, len(cs))} | {m:.1f} |" if cs else f"| {d} | {MARKS[d]} | 0/0 | n/a | – |")
    L += [f"| **Total** | **100** | **{passed}/{len(strict)}** | **{pct(passed, len(strict))}** | **{tot:.1f}** |", "",
          "> The indicative marks only show how the local checks are spread across dimensions. Hidden nights and real LLM compilations will differ.", ""]

    L += ["## By scenario", "", "| Scenario | What it covers | Deliveries | Checks | Result | Time |", "|---|---|---:|---:|:---:|---:|"]
    for sc, cs, secs in results:
        s = [c for c in cs if not c.assumed]
        deliveries = sum(len(i["group"]) if "group" in i else int("event" in i) for i in sc["steps"])
        ok = sum(c.ok for c in s)
        L.append(f"| {sc['name']} | {sc['desc']} | {deliveries} | {ok}/{len(s)} | {'PASS' if ok == len(s) else 'FAIL'} | {secs:.2f} s |")
    L.append("")

    if latencies:
        q = sorted(latencies)
        L += ["## Latency (per `/decide` call)", "",
              "| requests | min | median | p95 | max | grader limit |", "|---:|---:|---:|---:|---:|---:|",
              f"| {len(q)} | {q[0]:.1f} ms | {statistics.median(q):.1f} ms | {q[int(0.95 * (len(q) - 1))]:.1f} ms | {q[-1]:.1f} ms | 8000 ms |",
              "", "The maximum comes from the gap-timeout test, which waits 1500 ms by design.", ""]

    fails = [c for c in strict if not c.ok]
    L += ["## Failures", ""]
    if not fails:
        L += ["None. Every spec-derived check passed.", ""]
    else:
        L += ["| Scenario | seq | type | field | expected | got | note |", "|---|---:|---|---|---|---|---|"]
        for c in fails:
            L.append(f"| {c.scenario} | {c.seq} | {c.typ} | `{c.field}` | `{json.dumps(c.expected, ensure_ascii=False)}` | `{json.dumps(c.got, ensure_ascii=False)}` | {c.note} |")
        L.append("")
    if assumed:
        L += ["## Assumption-dependent checks", "",
              "The documents don't say how several matched non-stop rules combine. These checks expect the service's current policy, where the strictest decision wins (`severity`).", "",
              "| Scenario | seq | field | expected | got | ok |", "|---|---:|---|---|---|:---:|"]
        for c in assumed:
            L.append(f"| {c.scenario} | {c.seq} | `{c.field}` | `{json.dumps(c.expected)}` | `{json.dumps(c.got)}` | {'yes' if c.ok else 'no'} |")
        L.append("")
    if llm_rows is not None:
        L += llm_rows
    return "\n".join(L) + "\n"


async def main_async(args):
    from tests.scenarios import SCENARIOS
    scenarios = SCENARIOS
    if args.export:
        print("exported to", export(scenarios))
    if args.url:
        import httpx
        scenarios = [s for s in scenarios if not s["offline_only"]]
        client = httpx.AsyncClient(base_url=args.url, timeout=10)
        mode = f"remote {args.url} (rules compiled by the service)"
    else:
        client = setup_offline(scenarios)
        mode = "offline in-process (compiled rules injected)"
    if args.only:
        scenarios = [s for s in scenarios if s["name"].split()[0] in args.only.split(",")]

    results, latencies = [], []
    t0 = time.perf_counter()
    async with client:
        for sc in scenarios:
            checks, secs = await run_scenario(client, sc, latencies)
            bad = [c for c in checks if not c.ok and not c.assumed]
            print(f"{'PASS' if not bad else 'FAIL'}  {sc['name']:<34} {sum(c.ok for c in checks)}/{len(checks)} checks  {secs:.2f}s")
            for c in bad[:15]:
                print(f"       seq {c.seq} {c.typ} {c.field}: expected {c.expected!r} got {c.got!r}  ({c.note})")
            results.append((sc, checks, secs))
    wall = time.perf_counter() - t0

    res_rows, res_ok = [], True
    if not args.url:
        from tests.resilience import run_resilience
        res_rows, res_ok = await run_resilience()

    llm_rows = None
    if args.llm:
        from tests.llm_compile_cases import run_llm_suite
        llm_rows = await run_llm_suite()
    md = report(mode, results, latencies, wall, (res_rows + (llm_rows or [])) or None)
    path = ROOT / "tests" / "TEST_RESULTS.md"
    path.write_text(md, encoding="utf-8")
    print(f"\nreport: {path}")
    strict_fail = any(not c.ok for _, cs, _ in results for c in cs if not c.assumed)
    return 1 if strict_fail or not res_ok else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):          # Windows consoles default to cp1252
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--export", action="store_true")
    ap.add_argument("--only", help="comma-separated scenario codes, e.g. O1,F1")
    sys.exit(asyncio.run(main_async(ap.parse_args())))
