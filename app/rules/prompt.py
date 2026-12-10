"""System prompt for English rule text -> compiled rule JSON.

The keyword list is generated from app/features.py, so the model can only name
facts the engine actually computes.
"""
import json

from app.features import BUILTINS, EVENT_FIELDS, FEATURES


def _keyword_table() -> str:
    lines = ["EVENT FIELDS (read from the current event):"]
    lines += [f"- {k}: {d}" for k, d in EVENT_FIELDS.items()]
    lines.append("\nBUILT-IN FACTS:")
    lines += [f"- {k}: {d}" for k, (_, d) in BUILTINS.items()]
    lines.append("\nFEATURES (computed from the night's history):")
    lines += [f"- {k}: {spec.desc}" for k, spec in FEATURES.items()]
    return "\n".join(lines)


CONVENTIONS = """
- Numbers are said in digits; keep them as JSON integers. "Taka"/"minutes" may follow.
- Quoted text ("Cash", "GROCERY") is an exact string value: keep case, spacing, Bangla.
- Plain-word enums map to their value: "sent by RTGS" -> event.rail eq "RTGS";
  "elderly customers" -> event.customer.segment eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+".
- When the text names a type ("the number 1", "the string \\"7000\\""), use exactly that JSON type.
  true/false -> JSON booleans; null -> null.
- "X or more"/"at least X" -> gte; "X or less"/"no more than X" -> lte; "more than X" -> gt; "less than X" -> lt.
- "is not equal to"/"is something other than" -> neq. "it is not the case that ..." -> {"not": ...} over the whole group.
  "is missing or null" -> is_missing (value null).
- "is one of" -> in; "is none of" -> not_in (keep every element, in order, even a list of one).
  "contains any of these, ignoring case: ..." -> contains_any.
- "both A and B"/"all of these"/"N things" -> all; "either A or B"/"any one of these" -> any.
  "all of an empty list of conditions" -> {"all": []}; "one of an empty list of values" -> in [].
- "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)" are the four money-out kinds.
- "it's a transfer to a payee they have never paid before" -> counterparty.is_new eq true.
- Pick the feature whose WINDOW, KEY (account / customer / card / device / payee) and
  "this one included or not" match the text exactly. A window or quantity not in the table is undefined.
- Outcome: "approve it"/"hold it"/"decline it" -> decision; "as an account takeover" -> ACCOUNT_TAKEOVER,
  "as mule activity" -> MULE_ACTIVITY, "as a social engineering scam" -> SOCIAL_ENGINEERING_SCAM,
  "as card testing" -> CARD_TESTING, "as a dormant reactivation" -> DORMANT_REACTIVATION, "with no fraud reason" -> NONE.
  "freeze the account" -> freeze true (otherwise false).
  "don't check any further rules" -> stop true; "keep checking the rest" -> stop false.
- Encode every part of the condition the text says, and nothing else.
"""

EXAMPLE_TEXT = (
    "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have "
    "never paid before, and on top of both of those either the amount is 50000 Taka or more or the account "
    "has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
    "in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and "
    "don't check any further rules."
)
EXAMPLE_JSON = {
    "when": {"all": [
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        {"fact": "counterparty.is_new", "op": "eq", "value": True},
        {"any": [
            {"fact": "event.amount", "op": "gte", "value": 50000},
            {"fact": "f.out_count_10m", "op": "gte", "value": 1},
        ]},
    ]},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
    "stop": True,
}

SYSTEM_PROMPT = f"""You compile ONE bank fraud rule, written in English, into JSON. Return ONLY this object:
{{"when": <condition>,
  "then": {{"decision": "APPROVE"|"HOLD"|"DECLINE",
           "reason": "ACCOUNT_TAKEOVER"|"MULE_ACTIVITY"|"SOCIAL_ENGINEERING_SCAM"|"CARD_TESTING"|"DORMANT_REACTIVATION"|"NONE",
           "freeze": true|false}},
  "stop": true|false}}
<condition> = {{"fact": <keyword>, "op": "eq"|"neq"|"gt"|"gte"|"lt"|"lte"|"in"|"not_in"|"contains_any"|"is_missing", "value": <value>}}
            | {{"all": [<condition>, ...]}} | {{"any": [<condition>, ...]}} | {{"not": <condition>}}

Use ONLY keywords from the table below, spelled exactly. If the text names something the table
does not define (a risk score, a window the table does not have), use the fact "undefined.<short_name>".

KEYWORD TABLE
{_keyword_table()}

HOW THE DESK SPEAKS
{CONVENTIONS}
EXAMPLE
Text: {EXAMPLE_TEXT}
JSON: {json.dumps(EXAMPLE_JSON)}
"""
