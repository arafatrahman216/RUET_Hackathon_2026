"""Facts: event.*, built-in facts, f.* features (Rule Language §1.5, §1.6, §2).

Single source of truth: FEATURES and BUILTINS below drive both the engine and the
LLM prompt (app/rules/prompt.py), so the compiler can only name what we compute.

History = every valid, non-duplicate event already processed tonight, in seq order,
whatever decision it got. Windows are [t - W, t] on `ts`, both ends included.
"""
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from app.constants import MONEY_OUT
from app.rules.evaluator import MISSING

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
OUT_PHRASE = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"

KEYS = {   # feature key -> path on the event
    "account": "account_id",
    "customer": "customer.id",
    "card": "card_id",
    "device": "device_id",
    "payee": "counterparty.account_id",
}


def parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def event_field(ev: dict, path: str):
    cur = ev
    for part in path.split("."):
        if not isinstance(cur, dict) or cur.get(part) is None:
            return MISSING
        cur = cur[part]
    return cur


def _canon(v) -> str:
    """Distinct-value identity where values of different types differ."""
    return json.dumps(v, sort_keys=True)


# --- filters ---------------------------------------------------------------------
def failed(e): return e.get("success") is False
def succeeded(e): return e.get("success") is True
def small(e): return isinstance(e.get("amount"), int) and e["amount"] <= 100
def big(e): return isinstance(e.get("amount"), int) and e["amount"] >= 10000
def new_payee(e): return event_field(e, "counterparty.first_seen") is MISSING


@dataclass(frozen=True)
class Feature:
    kind: str                     # count | distinct | sum | max | mins_since | last
    types: tuple[str, ...]
    key: str                      # KEYS entry
    desc: str                     # meaning, as in the keyword table (fed to the LLM)
    window: int | None = None     # minutes; None for mins_since / last
    current: bool = False         # does the current event count if it qualifies
    filter: Callable | None = None
    field: str | None = None      # distinct / last: which field


FEATURES: dict[str, Feature] = {}


def _f(name, **kw):
    FEATURES[name] = Feature(**kw)


for n in (10, 15, 20, 25, 30):
    _f(f"f.out_count_{n}m", kind="count", types=OUT, key="account", window=n,
       desc=f"number of earlier {OUT_PHRASE} of the same account in the {n} minutes before this event; current not counted")
_f("f.out_cnt_60m", kind="count", types=OUT, key="account", window=60,
   desc=f"number of earlier {OUT_PHRASE} of the same account in the 60 minutes before this event; current not counted")
for n in (20, 30, 45, 60):
    _f(f"f.failed_logins_{n}m", kind="count", types=("LOGIN",), key="customer", window=n, filter=failed,
       desc=f"number of earlier failed logins of the same customer in the {n} minutes before this event")
_f("f.failed_25m", kind="count", types=("LOGIN",), key="customer", window=25, filter=failed,
   desc="number of earlier failed logins of the same customer in the 25 minutes before this event")
_f("f.bills_20m", kind="count", types=("BILL_PAY",), key="account", window=20,
   desc="number of earlier bill payments of the same account in the 20 minutes before this event")
_f("f.card_cnt_5m", kind="count", types=("CARD_TXN",), key="card", window=5,
   desc="number of earlier card payments of the same card in the 5 minutes before this event")
_f("f.card_count_10m", kind="count", types=("CARD_TXN",), key="card", window=10,
   desc="number of earlier card payments of the same card in the 10 minutes before this event")
_f("f.card_txn_15m", kind="count", types=("CARD_TXN",), key="card", window=15,
   desc="number of earlier card payments of the same card in the 15 minutes before this event")
_f("f.card_30m", kind="count", types=("CARD_TXN",), key="card", window=30,
   desc="number of earlier card payments of the same card in the 30 minutes before this event")
_f("f.small_card_10m", kind="count", types=("CARD_TXN",), key="card", window=10, filter=small,
   desc="number of earlier card payments of 100 Taka or less of the same card in the 10 minutes before this event")
_f("f.cashouts_10m", kind="count", types=("MFS_CASHOUT",), key="account", window=10,
   desc="number of earlier MFS cash-outs of the same account in the 10 minutes before this event")
_f("f.cash_count_60m", kind="count", types=("MFS_CASHOUT",), key="customer", window=60,
   desc="number of earlier MFS cash-outs of the same customer in the 60 minutes before this event")
_f("f.dev_big_60m", kind="count", types=("TRANSFER", "MFS_CASHOUT"), key="device", window=60, filter=big,
   desc="number of earlier transfers or MFS cash-outs of at least 10000 Taka from the same device in the 60 minutes before this event")
_f("f.dev_fail_30m", kind="count", types=("LOGIN",), key="device", window=30, filter=failed,
   desc="number of earlier failed logins from the same device in the 30 minutes before this event")

_f("f.agents_90m", kind="distinct", field="agent_id", types=("MFS_CASHOUT",), key="account", window=90, current=True,
   desc="number of different MFS agents among MFS cash-outs of the same account in the 90 minutes before this event, this one included")
_f("f.cp_senders_30m", kind="distinct", field="account_id", types=("TRANSFER",), key="payee", window=30, current=True,
   desc="number of different sending accounts among transfers to the same payee account in the 30 minutes before this event, this one included")
_f("f.senders_15m", kind="distinct", field="account_id", types=("TRANSFER",), key="payee", window=15, current=True,
   desc="number of different sending accounts among transfers to the same payee account in the 15 minutes before this event, this one included")
_f("f.senders_to_cp_60m", kind="distinct", field="account_id", types=("TRANSFER",), key="payee", window=60, current=True,
   desc="number of different sending accounts among transfers to the same payee account in the 60 minutes before this event, this one included")
_f("f.payers_60m", kind="distinct", field="account_id", types=("TRANSFER",), key="payee", window=60,
   desc="number of different sending accounts among earlier transfers to the same payee account in the 60 minutes before this event; current not counted")
_f("f.dev_people_60m", kind="distinct", field="customer.id", types=("LOGIN", "TRANSFER"), key="device", window=60,
   desc="number of different customers among earlier logins or transfers from the same device in the 60 minutes before this event")
_f("f.devices_60m", kind="distinct", field="device_id", types=("LOGIN",), key="customer", window=60,
   desc="number of different devices among earlier logins of the same customer in the 60 minutes before this event")

for n in (15, 30, 60, 90):
    _f(f"f.out_sum_{n}m", kind="sum", types=OUT, key="account", window=n,
       desc=f"total amount of earlier {OUT_PHRASE} of the same account in the {n} minutes before this event; current not counted")
_f("f.out_sum_30m_inc", kind="sum", types=OUT, key="account", window=30, current=True,
   desc=f"total amount of {OUT_PHRASE} of the same account in the 30 minutes before this event, this one included")
_f("f.out_new_sum_90m", kind="sum", types=("TRANSFER",), key="account", window=90, filter=new_payee,
   desc="total amount of earlier transfers of the same account to payees never paid before, in the 90 minutes before this event")
_f("f.cust_amt_60m", kind="sum", types=("TRANSFER", "LOGIN"), key="customer", window=60,
   desc="total amount of earlier transfers or logins of the same customer in the 60 minutes before this event (events without an amount skipped)")

_f("f.card_max_30m", kind="max", types=("CARD_TXN",), key="card", window=30,
   desc="largest amount among earlier card payments of the same card in the 30 minutes before this event; current not counted")
_f("f.card_max_120m", kind="max", types=("CARD_TXN",), key="card", window=120, current=True,
   desc="largest amount among card payments of the same card in the 120 minutes before this event, this one included")
_f("f.cash_max_45m", kind="max", types=("MFS_CASHOUT",), key="account", window=45,
   desc="largest amount among earlier MFS cash-outs of the same account in the 45 minutes before this event")
_f("f.tr_max_60m", kind="max", types=("TRANSFER",), key="account", window=60,
   desc="largest amount among earlier transfers of the same account in the 60 minutes before this event")

_f("f.mins_since_sim_swap", kind="mins_since", types=("SIM_SWAP",), key="customer",
   desc="whole minutes since the customer's latest earlier SIM swap")
_f("f.mins_since_device_change", kind="mins_since", types=("DEVICE_CHANGE",), key="customer",
   desc="whole minutes since the customer's latest earlier device change")
_f("f.mins_since_reset", kind="mins_since", types=("PASSWORD_RESET",), key="customer",
   desc="whole minutes since the customer's latest earlier password reset")
_f("f.mins_since_fail", kind="mins_since", types=("LOGIN",), key="customer", filter=failed,
   desc="whole minutes since the customer's latest earlier failed login")
_f("f.mins_since_login", kind="mins_since", types=("LOGIN",), key="customer", filter=succeeded,
   desc="whole minutes since the customer's latest earlier successful login")
_f("f.mins_since_out", kind="mins_since", types=OUT, key="account",
   desc=f"whole minutes since the account's latest earlier {OUT_PHRASE}")

_f("f.last_memo", kind="last", field="memo", types=("TRANSFER",), key="account",
   desc="the memo of the account's latest earlier transfer")
_f("f.last_out_memo", kind="last", field="memo", types=("TRANSFER", "MFS_CASHOUT"), key="account",
   desc="the memo of the account's latest earlier transfer or MFS cash-out")
_f("f.last_reset_method", kind="last", field="method", types=("PASSWORD_RESET",), key="customer",
   desc="the method of the customer's latest earlier password reset")
_f("f.new_device", kind="last", field="new_device_id", types=("DEVICE_CHANGE",), key="customer",
   desc="the new device of the customer's latest earlier device change")


def compute_feature(spec: Feature, ev: dict, history: list[dict], t: datetime):
    key_path = KEYS[spec.key]
    cur_key = event_field(ev, key_path)
    if cur_key is MISSING:
        return MISSING

    def qualifies(e):
        return (e["type"] in spec.types and (spec.filter is None or spec.filter(e))
                and event_field(e, key_path) == cur_key)

    if spec.kind in ("mins_since", "last"):
        for p in reversed(history):
            if qualifies(p):
                if spec.kind == "mins_since":
                    return int((t - parse_ts(p["ts"])).total_seconds() // 60)
                return event_field(p, spec.field)
        return MISSING

    lo = t - timedelta(minutes=spec.window)
    rows = [p for p in history if qualifies(p) and lo <= parse_ts(p["ts"]) <= t]
    if spec.current and qualifies(ev):
        rows.append(ev)
    if spec.kind == "count":
        return len(rows)
    if spec.kind == "distinct":
        vals = {_canon(v) for v in (event_field(p, spec.field) for p in rows) if v is not MISSING}
        return len(vals)
    amounts = [p["amount"] for p in rows if isinstance(p.get("amount"), int)]
    if spec.kind == "sum":
        return sum(amounts)
    return max(amounts) if amounts else MISSING          # max


# --- built-in facts ------------------------------------------------------------------
def _money_out(c): return c.ev["type"] in MONEY_OUT
def _transfer(c): return c.ev["type"] == "TRANSFER"


def b_balance(c):
    return c.s.accounts[c.ev["account_id"]].balance if _money_out(c) else MISSING


def b_hour(c):
    return c.t.hour if _money_out(c) else MISSING


def b_geo_home(c):
    if not _money_out(c) or c.ev.get("geo") is None:
        return MISSING
    return c.ev["geo"] == event_field(c.ev, "customer.home_geo")


def b_pct(c):
    if not _money_out(c):
        return MISSING
    return c.ev["amount"] * 100 // max(1, c.ev["customer"]["avg_monthly_out"])


def b_is_new(c):
    return c.ev["counterparty"].get("first_seen") is None if _transfer(c) else MISSING


def b_first_seen_days(c):
    if not _transfer(c) or c.ev["counterparty"].get("first_seen") is None:
        return MISSING
    return (c.t.date() - date.fromisoformat(c.ev["counterparty"]["first_seen"])).days


def b_confirmed_fraud(c):
    return c.ev["counterparty"]["account_id"] in c.s.confirmed_fraud_payees if _transfer(c) else MISSING


def b_mins_since_benef(c):
    if not _transfer(c):
        return MISSING
    cust, payee = event_field(c.ev, "customer.id"), c.ev["counterparty"]["account_id"]
    for p in reversed(c.s.history):
        if (p["type"] == "BENEFICIARY_ADD" and event_field(p, "customer.id") == cust
                and event_field(p, "beneficiary.account_id") == payee):
            return int((c.t - parse_ts(p["ts"])).total_seconds() // 60)
    return MISSING


BUILTINS: dict[str, tuple[Callable, str]] = {
    "account.balance": (b_balance, "what the customer could still spend from the account just before this event (money-out only)"),
    "txn.hour": (b_hour, "hour 0-23 on a Dhaka clock when the event happened (money-out only)"),
    "txn.geo_is_home": (b_geo_home, "whether the event's place equals the customer's usual city/district (money-out events with a geo)"),
    "txn.amount_pct_of_monthly_avg": (b_pct, "floor(amount x 100 / max(1, customer's average monthly outgoing amount)) (money-out only)"),
    "counterparty.is_new": (b_is_new, "whether this is a transfer to a payee this customer has never paid before (transfers only)"),
    "counterparty.first_seen_days": (b_first_seen_days, "how many days ago (Dhaka calendar) the customer first paid this payee (transfers only)"),
    "counterparty.confirmed_fraud": (b_confirmed_fraud, "whether the bank's analysts have confirmed this payee as a fraudster (transfers only)"),
    "counterparty.mins_since_beneficiary_add": (b_mins_since_benef, "full minutes since this customer last added this payee as a beneficiary (transfers only)"),
}

EVENT_FIELDS: dict[str, str] = {
    "event.type": "event type", "event.amount": "amount in whole Taka",
    "event.account_id": "the customer's own account", "event.customer.id": "the customer",
    "event.customer.segment": "STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL",
    "event.customer.age_band": "18-25|26-35|36-45|46-59|60+",
    "event.customer.account_age_days": "days since the account was opened",
    "event.customer.last_active_days": "days since the customer was last active before tonight",
    "event.customer.avg_monthly_out": "customer's average monthly outgoing amount",
    "event.customer.home_geo": "customer's usual city or district",
    "event.geo": "where this event was made", "event.device_id": "the device used",
    "event.rail": "NPSB|BEFTN|RTGS|INTERNAL", "event.memo": "free text the customer wrote",
    "event.counterparty.account_id": "payee's account", "event.counterparty.bank": "payee's bank",
    "event.counterparty.name": "payee's name",
    "event.counterparty.first_seen": "date the customer first paid this payee, or null",
    "event.agent_id": "MFS agent", "event.card_id": "card used", "event.merchant.id": "merchant",
    "event.merchant.category": "what the merchant sells", "event.merchant.country": "merchant's country",
    "event.entry_mode": "ONLINE|POS", "event.biller_category": "kind of bill",
    "event.source": "who paid the salary", "event.source_country": "where the remittance came from",
    "event.success": "whether the login worked", "event.old_device_id": "device before the change",
    "event.new_device_id": "device after the change", "event.method": "how the password was reset",
    "event.beneficiary.account_id": "account saved as payee", "event.beneficiary.bank": "saved payee's bank",
    "event.beneficiary.name": "saved payee's name", "event.ref_seq": "seq the verdict is about",
    "event.verdict": "FRAUD|LEGIT",
}

KNOWN_FACTS = set(FEATURES) | set(BUILTINS) | set(EVENT_FIELDS)


class FactContext:
    """Resolves keywords for one event; values are cached so `facts` echoes what rules saw."""

    def __init__(self, session, ev: dict):
        self.s = session
        self.ev = ev
        self.t = parse_ts(ev["ts"])
        self._cache: dict[str, object] = {}

    def get(self, keyword: str):
        if keyword not in self._cache:
            self._cache[keyword] = self._compute(keyword)
        return self._cache[keyword]

    def _compute(self, k: str):
        if k.startswith("event."):
            return event_field(self.ev, k[len("event."):])
        if k in FEATURES:
            return compute_feature(FEATURES[k], self.ev, self.s.history, self.t)
        if k in BUILTINS:
            return BUILTINS[k][0](self)
        return MISSING                                   # anything undefined is missing

    def as_json(self, keywords: list[str]) -> dict:
        """`facts`: every keyword read by an enabled live rule; no event.*; null if missing;
        names outside the keyword table are left out (not graded)."""
        return {k: (None if (v := self.get(k)) is MISSING else v)
                for k in keywords if k in FEATURES or k in BUILTINS}
