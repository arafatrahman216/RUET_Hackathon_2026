"""Ruleset compiler: English text -> compiled rules.

Chain per rule text:  cache (memory + rule_cache.json)  ->  LLM (Gemini pool, OmniRoute fallback)
                      -> validate -> one retry with the error fed back -> never-match fallback.

422 COMPILATION_FAILED is never the expected answer (Problem Statement §5.1), so a rule
that cannot be compiled inside the time budget becomes a rule that never matches and the
ruleset is still ACKed. The rest of the ruleset stays exact.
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
    path = config.RULE_CACHE_PATH
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            _cache.update(json.load(fh))
        log.info("loaded %d cached rule compilations", len(_cache))


def _save_cache() -> None:
    if config.RULE_CACHE_PATH:
        with open(config.RULE_CACHE_PATH, "w", encoding="utf-8") as fh:
            json.dump(_cache, fh, ensure_ascii=False, indent=1)


_load_cache()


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


async def _compile_or_never(llm: LLMRouter, rule: dict, deadline: float) -> dict:
    try:
        return await compile_text(llm, rule["text"], deadline)
    except Exception as e:  # noqa: BLE001
        log.error("rule %s could not be compiled, it will never match: %s", rule["id"], e)
        return {"when": NEVER, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False}


async def compile_ruleset(llm: LLMRouter, ruleset: dict, deadline: float | None = None) -> CompiledRuleset:
    deadline = deadline or (time.monotonic() + config.COMPILE_BUDGET_S)
    enabled = [r for r in ruleset["rules"] if r["enabled"]]          # disabled: skipped completely
    compiled = await asyncio.gather(*(_compile_or_never(llm, r, deadline) for r in enabled))
    rules = [
        CompiledRule(
            id=r["id"], priority=r["priority"], when=c["when"],
            decision=c["then"]["decision"], reason=c["then"]["reason"],
            freeze=bool(c["then"].get("freeze", False)), stop=c["stop"],
        )
        for r, c in zip(enabled, compiled)
    ]
    rules.sort(key=lambda r: (r.priority, r.id))   # Python str order == codepoint order
    return CompiledRuleset(ruleset.get("version", ""), ruleset["default"], rules)
