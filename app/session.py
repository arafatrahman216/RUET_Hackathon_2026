"""Per-night state. One Session per session_id; nights share nothing."""
import asyncio
import json
from dataclasses import dataclass, field
from typing import Any


def canonical(ev: dict) -> str:
    """Payload identity for duplicates / PAYLOAD_MISMATCH. Exact JSON (so true != 1),
    key order ignored. received_at is left out: it is network metadata, not the event."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"},
                      sort_keys=True, ensure_ascii=False)


@dataclass
class Account:
    account_id: str
    customer_id: str
    balance: int              # available balance (open holds already subtracted)
    frozen: bool = False


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_to: str | None   # receiving A- account of an INTERNAL transfer
    open: bool = True


@dataclass
class Session:
    session_id: str
    config: dict
    accounts: dict[str, Account]
    ruleset: Any = None                                       # CompiledRuleset
    history: list[dict] = field(default_factory=list)         # processed events, seq order
    processed: dict[int, dict] = field(default_factory=dict)  # seq -> processed event
    responses: dict[int, tuple[int, dict]] = field(default_factory=dict)  # seq -> (status, body)
    payloads: dict[int, str] = field(default_factory=dict)    # seq -> canonical payload
    holds: dict[int, Hold] = field(default_factory=dict)
    holds_per_hour: dict[str, int] = field(default_factory=dict)  # "YYYY-MM-DDTHH" -> final HOLDs
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    next_seq: int = 2                                         # seq 1 is SESSION_START
    given_up: set[int] = field(default_factory=set)           # slots skipped after the gap timeout
    pending: dict[int, dict] = field(default_factory=dict)    # arrived early, waiting for a gap
    compile_tasks: dict[int, asyncio.Task] = field(default_factory=dict)  # RULES_UPDATE seq -> compile
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def create(self, ev: dict) -> Session:
        cfg = ev["config"]
        accounts = {
            a["account_id"]: Account(a["account_id"], a["customer_id"], a["balance"])
            for a in cfg["accounts"]
        }
        s = Session(session_id=ev["session_id"], config=cfg, accounts=accounts)
        self._sessions[s.session_id] = s
        return s
