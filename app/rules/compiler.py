"""Ruleset compiler: English text -> compiled rules.

Chain per rule text:  cache (memory + rule_cache.json)  ->  LLM (Gemini pool, OmniRoute fallback)
                      -> validate -> one retry with the error fed back.

422 COMPILATION_FAILED is never the expected answer (Problem Statement §5.1), so a rule
that cannot be compiled inside the time budget becomes a never-match PLACEHOLDER and the
ruleset is still ACKed. The compile keeps going in the background; when it succeeds the
placeholder is filled in place, so every later event of the night gets the real rule.
With config.HARD_CAP the ruleset is answered at the deadline no matter what the LLM is doing.
"""
import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass

from app import config
from app.constants import DECISIONS, FRAUD_REASONS
from app.features import KNOWN_FACTS
from app.llm.router import LLMRouter
from app.rules.evaluator import facts_read
from app.rules.parser import parse_rule
from app.rules.prompt import SYSTEM_PROMPT

log = logging.getLogger("compiler")

OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
NEVER = {"any": []}                                   # empty any is always false


class CompilationFailed(Exception):
    pass


@dataclass
class CompiledRule:
    id: str
    priority: int
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool
    placeholder: bool = True         # never-match until compiled (see _apply)


@dataclass
class CompiledRuleset:
    version: str
    default: dict
    rules: list[CompiledRule]        # enabled only, sorted by (priority, id codepoints)

    def facts_read(self) -> list[str]:
        out: list[str] = []
        for r in self.rules:
            for f in facts_read(r.when):
                if f not in out:
                    out.append(f)
        return out


# --- persistent cache: same text always means the same rule; hand-fixable on disk ---
_cache: dict[str, dict] = {}


def _load_cache() -> None:
    """A missing, truncated or hand-broken cache file must never stop the service from starting."""
    path = config.RULE_CACHE_PATH
    if not (path and os.path.exists(path)):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("cache is not a JSON object")
    except Exception as e:  # noqa: BLE001
        log.error("rule cache %s unreadable (%s); starting with an empty cache", path, e)
        return
    good = {t: c for t, c in data.items() if isinstance(t, str) and not validate_compiled(c)}
    _cache.update(good)
    log.info("loaded %d cached rule compilations (%d invalid skipped)", len(good), len(data) - len(good))


def _save_cache() -> None:
    """Atomic: write a temp file next to the cache, then rename over it. A crash mid-write
    leaves the old file intact. A failed write is logged, never raised."""
    path = config.RULE_CACHE_PATH
    if not path:
        return
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(_cache, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        log.error("could not save rule cache: %s", e)
        try:
            os.remove(tmp)
        except OSError:
            pass



# --- validation of the model's output -------------------------------------------------
def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _check_condition(c, errors: list[str], depth=0) -> None:
    if not isinstance(c, dict) or depth > 8:
        errors.append(f"not a condition: {c!r}")
        return
    for k in ("all", "any"):
        if k in c:
            if not isinstance(c[k], list):
                errors.append(f"{k} must be a list")
                return
            for x in c[k]:
                _check_condition(x, errors, depth + 1)
            return
    if "not" in c:
        _check_condition(c["not"], errors, depth + 1)
        return
    fact, op, value = c.get("fact"), c.get("op"), c.get("value")
    if not isinstance(fact, str) or op not in OPS:
        errors.append(f"bad leaf {c!r}")
        return
    if fact not in KNOWN_FACTS and not fact.startswith("undefined."):
        errors.append(f"'{fact}' is not a keyword of the table (use the exact keyword or undefined.<name>)")
    if op in ("gt", "gte", "lt", "lte") and not _is_int(value):
        errors.append(f"{op} needs an integer value, got {value!r}")
    if op in ("in", "not_in") and not isinstance(value, list):
        errors.append(f"{op} needs a list value")
    if op == "contains_any" and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
        errors.append("contains_any needs a list of strings")


def validate_compiled(obj) -> list[str]:
    errors: list[str] = []
    if not isinstance(obj, dict):
        return ["output is not a JSON object"]
    _check_condition(obj.get("when"), errors)
    then = obj.get("then")
    if not isinstance(then, dict) or then.get("decision") not in DECISIONS or then.get("reason") not in FRAUD_REASONS:
        errors.append("then must have a valid decision and reason")
    elif not isinstance(then.get("freeze", False), bool):
        errors.append("freeze must be a boolean")
    if not isinstance(obj.get("stop"), bool):
        errors.append("stop must be a boolean")
    return errors


def parse_by_hand(text: str) -> dict | None:
    """Optional deterministic parser. Return a compiled rule, or None to use the LLM."""
    return None   # TODO (optional): cover common phrasings to save LLM time and add determinism


async def compile_text(llm: LLMRouter, text: str, deadline: float) -> dict:
    if text in _cache:
        return _cache[text]
    obj = parse_by_hand(text)
    if obj is None:
        user = text
        for attempt in (1, 2):
            raw = await llm.generate_json(SYSTEM_PROMPT, user, deadline)
            try:
                obj = json.loads(raw)
                errors = validate_compiled(obj)
            except json.JSONDecodeError as e:
                obj, errors = None, [f"invalid JSON: {e}"]
            if not errors:
                break
            log.warning("compile attempt %d invalid: %s", attempt, errors)
            user = f"{text}\n\nYour previous answer was invalid: {'; '.join(errors)}. Return the corrected JSON."
        else:
            raise CompilationFailed("; ".join(errors))
    _cache[text] = obj
    _save_cache()
    return obj


PLACEHOLDER = {"when": NEVER, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False}


async def _try_compile(llm: LLMRouter, text: str, deadline: float) -> dict | None:
    """Compiled rule, or None on any failure. Never raises."""
    try:
        return await compile_text(llm, text, deadline)
    except Exception as e:  # noqa: BLE001
        log.warning("compile failed (%s): %.80s", e, text)
        return None


def _apply(rule: "CompiledRule", c: dict) -> None:
    """Fill a rule in place. No await in here, so an event never sees a half-swapped rule."""
    rule.when = c["when"]
    rule.decision = c["then"]["decision"]
    rule.reason = c["then"]["reason"]
    rule.freeze = bool(c["then"].get("freeze", False))
    rule.stop = c["stop"]
    rule.placeholder = False


# --- background recompile: one task per text, shared by every placeholder waiting on it ---
_background: dict[str, asyncio.Task] = {}


async def _recompile(llm: LLMRouter, text: str, first: asyncio.Task | None) -> dict | None:
    """Wait for the still-running foreground attempt, then retry until BACKGROUND_COMPILE_S."""
    if first is not None:
        c = await first
        if c is not None:
            return c
    give_up = time.monotonic() + config.BACKGROUND_COMPILE_S
    attempt = 0
    while time.monotonic() < give_up:
        attempt += 1
        c = await _try_compile(llm, text, min(give_up, time.monotonic() + config.LLM_TOTAL_BUDGET_S))
        if c is not None:
            log.info("background compile succeeded after %d attempt(s): %.80s", attempt, text)
            return c
        # back off: 1x, 2x, 4x ... the base pause, capped, so a provider outage or a rate limit is not hammered
        pause = min(config.BACKGROUND_RETRY_MAX_PAUSE_S, config.BACKGROUND_RETRY_PAUSE_S * 2 ** (attempt - 1))
        await asyncio.sleep(max(0.0, min(pause, give_up - time.monotonic())))
    log.error("background compile gave up after %.0f s; rule keeps its fallback (parser result or never-match): %.80s",
              config.BACKGROUND_COMPILE_S, text)
    return None


def _compile_later(llm: LLMRouter, rule: "CompiledRule", text: str, first: asyncio.Task | None) -> None:
    task = _background.get(text)
    if task is None or (task.done() and (task.cancelled() or task.result() is None)):  # none, or gave up
        task = asyncio.create_task(_recompile(llm, text, first))
        _background[text] = task

    def done(t: asyncio.Task) -> None:
        if t.cancelled() or t.result() is None:
            return
        _apply(rule, t.result())
        log.info("rule %s swapped in from background compile", rule.id)

    task.add_done_callback(done)        # also runs (soon) if the task is already done


async def compile_ruleset(llm: LLMRouter, ruleset: dict, deadline: float | None = None) -> CompiledRuleset:
    deadline = deadline or (time.monotonic() + config.COMPILE_BUDGET_S)
    enabled = [r for r in ruleset["rules"] if r["enabled"]]          # disabled: skipped completely
    tasks = [asyncio.ensure_future(_try_compile(llm, r["text"], deadline)) for r in enabled]
    if tasks:
        if config.HARD_CAP:      # answer at the deadline; unfinished tasks are NOT cancelled
            await asyncio.wait(tasks, timeout=max(0.0, deadline - time.monotonic()))
        else:
            await asyncio.wait(tasks)
    rules = []
    for r, t in zip(enabled, tasks):
        c = t.result() if t.done() else None
        rule = CompiledRule(id=r["id"], priority=r["priority"], when=NEVER, decision="APPROVE",
                            reason="NONE", freeze=False, stop=False)
        if c is not None:
            _apply(rule, c)
        else:
            # Last fallback: the deterministic parser fills the rule now (only if it parses confidently
            # and validates). The background LLM compile still runs and replaces it when it lands.
            parsed = parse_rule(r["text"])
            if parsed is not None and not validate_compiled(parsed):
                _apply(rule, parsed)
                log.warning("rule %s compiled by the fallback parser; LLM keeps trying in the background", r["id"])
            else:
                log.error("rule %s not compiled in time: never-match until the background compile lands", r["id"])
            _compile_later(llm, rule, r["text"], None if t.done() else t)
        rules.append(rule)
    rules.sort(key=lambda r: (r.priority, r.id))   # Python str order == codepoint order
    return CompiledRuleset(ruleset.get("version", ""), ruleset["default"], rules)


_load_cache()
