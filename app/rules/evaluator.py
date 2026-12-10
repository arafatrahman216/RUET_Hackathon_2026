"""Condition evaluation (Rule Language §1.3, §1.4).

Every leaf except is_missing is False on a missing/null/wrong-type fact.
"""
import unicodedata

MISSING = object()


def _is_num(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _same_type(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if _is_num(a) or _is_num(b):
        return _is_num(a) and _is_num(b)
    return type(a) is type(b)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact, op: str, value) -> bool:
    if op == "is_missing":
        return fact is MISSING or fact is None
    if fact is MISSING or fact is None:
        return False
    if op in ("eq", "neq"):
        if not _same_type(fact, value):
            return False
        return (fact == value) if op == "eq" else (fact != value)
    if op in ("gt", "gte", "lt", "lte"):
        if not (_is_num(fact) and _is_num(value)):
            return False
        return {"gt": fact > value, "gte": fact >= value,
                "lt": fact < value, "lte": fact <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_same_type(fact, v) and fact == v for v in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        f = _norm(fact)
        return any(isinstance(v, str) and _norm(v) in f for v in value)
    return False


def evaluate(cond: dict, get_fact) -> bool:
    """get_fact(keyword) -> value or MISSING."""
    if "all" in cond:
        return all(evaluate(c, get_fact) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, get_fact) for c in cond["any"])
    if "not" in cond:
        return not evaluate(cond["not"], get_fact)
    return eval_leaf(get_fact(cond["fact"]), cond["op"], cond.get("value"))


def facts_read(cond: dict) -> list[str]:
    """Keywords a condition reads, in first-seen order (for the response `facts`)."""
    out: list[str] = []

    def walk(c):
        for k in ("all", "any"):
            if k in c:
                for x in c[k]:
                    walk(x)
                return
        if "not" in c:
            walk(c["not"])
        elif c.get("fact") and c["fact"] not in out:
            out.append(c["fact"])

    walk(cond)
    return out
