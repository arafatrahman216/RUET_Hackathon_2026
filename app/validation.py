"""Request validation (Problem Statement §7, §8.4). Declarative: one spec per event type.

A 400 changes no state, is not stored and does not take its seq's turn.
Each invalid grader event has exactly one problem, so check order rarely matters:
MALFORMED_JSON -> envelope (MISSING / INVALID) -> UNKNOWN_TYPE -> UNKNOWN_SESSION
-> type fields (MISSING / INVALID) -> UNKNOWN_ACCOUNT.
"""
import re
from datetime import date, datetime

from app.constants import AGE_BANDS, ENTRY_MODES, EVENT_TYPES, MONEY_EVENTS, RAILS, SEGMENTS, VERDICTS


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code


def bad(code: str) -> ApiError:
    return ApiError(400, code)


# --- leaf validators: return True if the (non-null) value is valid -----------------
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _ts(v):
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        datetime.fromisoformat(v)
        return True
    except ValueError:
        return False


def _date(v):
    if not isinstance(v, str) or not DATE_RE.match(v):
        return False
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


STR = lambda v: isinstance(v, str)                       # noqa: E731
POS_INT = lambda v: _int(v) and v > 0                    # noqa: E731
NONNEG_INT = lambda v: _int(v) and v >= 0                # noqa: E731
BOOL = lambda v: isinstance(v, bool)                     # noqa: E731
TS = _ts
DICT = lambda v: isinstance(v, dict)                     # noqa: E731


def enum(values):
    return lambda v: isinstance(v, str) and v in values


# Field spec: name -> validator | nested spec dict.
# OPTIONAL(x): may be absent or null.  NULLABLE(x): key required, value may be null.
class OPTIONAL:
    def __init__(self, inner):
        self.inner = inner


class NULLABLE:
    def __init__(self, inner):
        self.inner = inner


CUSTOMER = {
    "id": STR, "segment": enum(SEGMENTS), "age_band": enum(AGE_BANDS),
    "account_age_days": NONNEG_INT, "last_active_days": NONNEG_INT,
    "avg_monthly_out": NONNEG_INT, "home_geo": STR,
}
COUNTERPARTY = {"account_id": STR, "bank": STR, "name": STR, "first_seen": NULLABLE(_date)}
MERCHANT = {"id": STR, "category": STR, "country": STR}
BENEFICIARY = {"account_id": STR, "bank": STR, "name": STR}
MONEY = {"customer": CUSTOMER, "account_id": STR, "amount": POS_INT}
ACCOUNT_ROW = {"account_id": STR, "customer_id": STR, "balance": NONNEG_INT}
RULESET = DICT    # "Rulesets from the grader are always well-formed" — only presence is checked
CONFIG = {
    "night_start": TS, "night_end": TS, "hold_capacity_per_hour": NONNEG_INT,
    "gap_timeout_ms": NONNEG_INT, "accounts": [ACCOUNT_ROW], "rules": RULESET,
}

ENVELOPE = {"session_id": STR, "seq": POS_INT, "type": STR, "ts": TS, "received_at": TS}

TYPE_FIELDS = {
    "SESSION_START": {"config": CONFIG},
    "SESSION_END": {},
    "RULES_UPDATE": {"rules": RULESET},
    "LOGIN": {"customer": CUSTOMER, "device_id": STR, "geo": STR, "success": BOOL},
    "SIM_SWAP": {"customer": CUSTOMER},
    "DEVICE_CHANGE": {"customer": CUSTOMER, "old_device_id": STR, "new_device_id": STR},
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": STR, "method": STR},
    "BENEFICIARY_ADD": {"customer": CUSTOMER, "beneficiary": BENEFICIARY},
    "TRANSFER": {**MONEY, "rail": enum(RAILS), "device_id": STR, "geo": STR,
                 "counterparty": COUNTERPARTY, "memo": OPTIONAL(STR)},
    "MFS_CASHOUT": {**MONEY, "agent_id": STR, "geo": STR, "memo": OPTIONAL(STR)},
    "CARD_TXN": {**MONEY, "card_id": STR, "merchant": MERCHANT, "entry_mode": enum(ENTRY_MODES)},
    "BILL_PAY": {**MONEY, "biller_category": STR},
    "SALARY_CREDIT": {**MONEY, "source": STR},
    "REMITTANCE_IN": {**MONEY, "source_country": STR},
    "ANALYST_VERDICT": {"ref_seq": POS_INT, "verdict": enum(VERDICTS)},
}


def _check(obj: dict, spec: dict) -> None:
    for name, rule in spec.items():
        present = name in obj and obj[name] is not None
        if isinstance(rule, OPTIONAL):
            if present:
                _check_value(obj[name], rule.inner)
            continue
        if isinstance(rule, NULLABLE):
            if name not in obj:
                raise bad("MISSING_FIELD")
            if obj[name] is not None:
                _check_value(obj[name], rule.inner)
            continue
        if not present:
            raise bad("MISSING_FIELD")
        _check_value(obj[name], rule)


def _check_value(v, rule) -> None:
    if isinstance(rule, dict):
        if not isinstance(v, dict):
            raise bad("INVALID_FIELD")
        _check(v, rule)
    elif isinstance(rule, list):                       # list of objects with spec rule[0]
        if not isinstance(v, list):
            raise bad("INVALID_FIELD")
        for item in v:
            _check_value(item, rule[0])
    elif not rule(v):
        raise bad("INVALID_FIELD")


def validate_envelope(ev) -> None:
    if not isinstance(ev, dict):
        raise bad("MALFORMED_JSON")
    _check(ev, ENVELOPE)
    if ev["type"] not in EVENT_TYPES:
        raise bad("UNKNOWN_TYPE")


def validate_event(ev: dict, session=None) -> None:
    """Type fields, then UNKNOWN_ACCOUNT (needs the session; None for SESSION_START)."""
    _check(ev, TYPE_FIELDS[ev["type"]])
    if session is None or ev["type"] not in MONEY_EVENTS:
        return
    if ev["account_id"] not in session.accounts:
        raise bad("UNKNOWN_ACCOUNT")
    if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" \
            and ev["counterparty"]["account_id"] not in session.accounts:
        raise bad("UNKNOWN_ACCOUNT")
