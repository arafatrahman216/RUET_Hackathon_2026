"""Compile-resilience tests (offline, fake LLM): HARD_CAP, background recompile + hot swap,
cache load/save robustness. Run by tests/run_tests.py; needs setup_offline() done first."""
import asyncio
import json
import os
import tempfile
import time
import uuid

from tests.helpers import ACK, T, money, rule, ruleset, start, transfer


class FakeLLM:
    """Scripted LLM. delay: seconds per call (ignores the deadline, like a DNS stall does).
    fail_first: how many calls fail before one succeeds."""

    def __init__(self, compiled: dict, delay=0.0, fail_first=0):
        self.compiled, self.delay, self.fail_first, self.calls = compiled, delay, fail_first, 0

    async def generate_json(self, system, user, deadline=None):
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.calls <= self.fail_first:
            raise RuntimeError("simulated provider failure")
        return json.dumps(self.compiled)


AMT = {"when": {"fact": "event.amount", "op": "gte", "value": 1000},
       "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": True}


def _text():
    return f"If the amount is 1000 Taka or more, decline it as mule activity and don't check any further rules. [{uuid.uuid4().hex[:6]}]"


class Settings:
    """Temporarily override app.config values."""

    def __init__(self, **kw):
        from app import config
        self.config, self.kw, self.old = config, kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.config, k)
            setattr(self.config, k, v)

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(self.config, k, v)


async def t_hard_cap_answers_at_deadline():
    from app.rules import compiler
    llm = FakeLLM(AMT, delay=1.5)
    with Settings(HARD_CAP=True, COMPILE_BUDGET_S=0.4):
        t = time.perf_counter()
        rs = await compiler.compile_ruleset(llm, ruleset([rule("R-1", 1, _text())]))
        took = time.perf_counter() - t
        r = rs.rules[0]
        assert took < 0.6, f"returned after {took:.2f}s, budget 0.4s"
        assert r.placeholder and r.when == compiler.NEVER, "should be a never-match placeholder"
        await asyncio.sleep(1.4)
        assert not r.placeholder and r.decision == "DECLINE" and r.stop, "not swapped after the slow call finished"
        assert llm.calls == 1, f"foreground call should be reused, got {llm.calls} calls"
    return f"answered in {took:.2f}s (budget 0.4s, LLM 1.5s); swapped in at ~1.5s with 1 LLM call"


async def t_no_hard_cap_waits():
    from app.rules import compiler
    llm = FakeLLM(AMT, delay=0.8)
    with Settings(HARD_CAP=False, COMPILE_BUDGET_S=0.3):
        t = time.perf_counter()
        rs = await compiler.compile_ruleset(llm, ruleset([rule("R-1", 1, _text())]))
        took = time.perf_counter() - t
        assert took >= 0.75 and not rs.rules[0].placeholder, f"took {took:.2f}s, placeholder={rs.rules[0].placeholder}"
    return f"HARD_CAP=false waited {took:.2f}s for an LLM that ignores its 0.3s deadline"


async def t_background_retries_until_success():
    from app.rules import compiler
    llm = FakeLLM(AMT, delay=0.05, fail_first=4)    # foreground: attempt + retry both fail
    with Settings(HARD_CAP=True, COMPILE_BUDGET_S=1.0, BACKGROUND_RETRY_PAUSE_S=0.05, BACKGROUND_COMPILE_S=10):
        rs = await compiler.compile_ruleset(llm, ruleset([rule("R-1", 1, _text())]))
        r = rs.rules[0]
        assert r.placeholder
        for _ in range(60):
            if not r.placeholder:
                break
            await asyncio.sleep(0.05)
        assert not r.placeholder and r.decision == "DECLINE", "background retries never swapped the rule in"
    return f"4 failures, then success: swapped in after {llm.calls} LLM calls"


async def t_shared_background_task():
    from app.rules import compiler
    text = _text()
    llm = FakeLLM(AMT, delay=0.6)
    with Settings(HARD_CAP=True, COMPILE_BUDGET_S=0.2):
        a = await compiler.compile_ruleset(llm, ruleset([rule("R-1", 1, text)]))
        b = await compiler.compile_ruleset(llm, ruleset([rule("R-9", 1, text)]))   # other night, same text
        await asyncio.sleep(0.8)
        assert not a.rules[0].placeholder and not b.rules[0].placeholder, "both nights must get the rule"
    return f"two nights waiting on the same text: both swapped in ({llm.calls} LLM calls)"


async def t_gives_up_quietly():
    from app.rules import compiler
    llm = FakeLLM(AMT, delay=0.01, fail_first=10 ** 9)
    with Settings(HARD_CAP=True, COMPILE_BUDGET_S=0.2, BACKGROUND_RETRY_PAUSE_S=0.02, BACKGROUND_COMPILE_S=0.3):
        text = _text()
        rs = await compiler.compile_ruleset(llm, ruleset([rule("R-1", 1, text)]))
        await asyncio.sleep(0.6)
        task = compiler._background[text]
        assert task.done() and task.result() is None, "background task should have given up"
        assert rs.rules[0].placeholder, "should stay never-match"
    return f"provider down: gave up after BACKGROUND_COMPILE_S, rule stays never-match, no crash ({llm.calls} calls)"


async def t_end_to_end_swap():
    """Through /decide: ACK in budget, first transfer gets the default, a later one gets the real rule."""
    import httpx
    from app import main
    text = _text()
    old_llm, main.llm = main.llm, FakeLLM(AMT, delay=1.0)
    sid = "T-SWAP-" + uuid.uuid4().hex[:4]
    try:
        with Settings(HARD_CAP=True, COMPILE_BUDGET_S=0.3):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as c:
                t = time.perf_counter()
                r1 = await c.post("/decide", json=start(sid, [("A-1", 10000)], ruleset([rule("R-1", 1, text)])))
                took = time.perf_counter() - t
                assert r1.status_code == 200 and r1.json() == ACK and took < 0.5, f"start: {r1.status_code} in {took:.2f}s"
                r2 = (await c.post("/decide", json=transfer(sid, 2, T(1), "A-1", 2000))).json()
                assert (r2["decision"], r2["matched_rules"]) == ("APPROVE", []), f"before swap: {r2}"
                await asyncio.sleep(1.0)
                r3 = (await c.post("/decide", json=transfer(sid, 3, T(2), "A-1", 2000))).json()
                want = money("DECLINE", ["MULE_ACTIVITY"], ["R-1"], 8000)
                assert all(r3[k] == v for k, v in want.items()), f"after swap: {r3}"
    finally:
        main.llm = old_llm
    return f"SESSION_START ACKed in {took:.2f}s; seq2 → default APPROVE (placeholder), seq3 → DECLINE by R-1 after swap"


async def t_corrupt_cache_is_survivable():
    from app.rules import compiler
    d = tempfile.mkdtemp(prefix="nw-cache-")
    path = os.path.join(d, "rule_cache.json")
    open(path, "w").write('{"trunc')                                  # crash mid-write
    saved = dict(compiler._cache)
    try:
        with Settings(RULE_CACHE_PATH=path):
            compiler._cache.clear()
            compiler._load_cache()                                     # must not raise
            assert compiler._cache == {}, "corrupt file should load as empty"
            good_text = "GOOD"
            json.dump({good_text: AMT, "BAD": {"when": "nonsense"}}, open(path, "w"))
            compiler._load_cache()
            assert good_text in compiler._cache and "BAD" not in compiler._cache, "invalid entries must be skipped"
            compiler._save_cache()
            assert json.load(open(path)) == compiler._cache, "saved file is not valid / complete"
            assert [f for f in os.listdir(d)] == ["rule_cache.json"], f"temp files left: {os.listdir(d)}"
    finally:
        compiler._cache.clear()
        compiler._cache.update(saved)
    return "truncated file → empty cache, no crash; invalid entry skipped; atomic save leaves no temp files"


TESTS = [t_hard_cap_answers_at_deadline, t_no_hard_cap_waits, t_background_retries_until_success,
         t_shared_background_task, t_gives_up_quietly, t_end_to_end_swap, t_corrupt_cache_is_survivable]


async def run_resilience() -> tuple[list[str], bool]:
    rows = ["## Compile resilience (fake LLM)", "",
            "These cases check the hard cap (`HARD_CAP`), the background recompile with hot swap, and the "
            "crash-safe rule cache. The fake LLM ignores its deadline, which is what a DNS stall does.", "",
            "| Test | Result | Time | Detail |", "|---|:---:|---:|---|"]
    all_ok = True
    for t in TESTS:
        t0 = time.perf_counter()
        try:
            detail, ok = await t(), True
        except Exception as e:  # noqa: BLE001
            detail, ok = f"{type(e).__name__}: {e}", False
        all_ok &= ok
        secs = time.perf_counter() - t0
        print(f"{'PASS' if ok else 'FAIL'}  resilience: {t.__name__[2:]:<34} {secs:.2f}s  {detail}")
        rows.append(f"| {t.__name__[2:]} | {'PASS' if ok else 'FAIL'} | {secs:.2f} s | {detail} |")
    return rows + [""], all_ok
