"""Deterministic English -> compiled-rule parser: the LAST fallback when the LLM cannot compile.

The desk's wording is free but follows fixed conventions (Rule Language §1.7): a closed set of
outcome words, digits for numbers, quoted open-text values, explicit grouping words ("both",
"either", "all of these", "N things", "it is not the case that"), fixed comparison phrases, and
facts named by their meaning. This parser leans on exactly those conventions.

parse_rule(text) returns {"when", "then", "stop"} or None. It returns None whenever it is not
confident (an unparsed piece, a leftover number, no outcome), so a wrong guess is rare.
"""
import re
import unicodedata

# --- outcome (closed vocabulary) -----------------------------------------------------------
DECISION_RE = re.compile(r"\b(approve|hold|decline) it\b(?: for (?:the )?analysts)?")
REASON_RE = re.compile(r"\bas (an account takeover|mule activity|a social engineering scam|card testing|"
                       r"a dormant reactivation)\b|\bwith no fraud reason\b")
REASONS = {"an account takeover": "ACCOUNT_TAKEOVER", "mule activity": "MULE_ACTIVITY",
           "a social engineering scam": "SOCIAL_ENGINEERING_SCAM", "card testing": "CARD_TESTING",
           "a dormant reactivation": "DORMANT_REACTIVATION"}
FREEZE_RE = re.compile(r"\bfreeze the account\b")
STOP_RE = re.compile(r"\b(?:once that matches,? )?(?:do not|don't) check any (?:further|more) rules\b")
CONTINUE_RE = re.compile(r"\bkeep checking the rest\b")

ENUMS = {
    "segment": {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"},
    "rail": {"NPSB", "BEFTN", "RTGS", "INTERNAL"},
    "entry": {"ONLINE", "POS"},
    "verdict": {"FRAUD", "LEGIT"},
}
SEGMENT_WORDS = {"student": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS", "elderly": "ELDERLY",
                 "expat family": "EXPAT_FAMILY", "expat-family": "EXPAT_FAMILY", "expat": "EXPAT_FAMILY",
                 "general": "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}


class NotConfident(Exception):
    pass


# --- masking: quoted values, parentheses, lists, multi-word phrases that contain and/or ----------
class Masked:
    def __init__(self):
        self.values: dict[str, object] = {}
        self.n = 0

    def put(self, prefix: str, value) -> str:
        key = f"⟦{prefix.lower()}{self.n}⟧"
        self.n += 1
        self.values[key] = value
        return key


TOKEN = r"⟦[a-z]\d+⟧"
PROTECT = [  # phrases whose inner and/or/commas must not split the condition
    (r"\bor more\b", "or_more"), (r"\bor less\b", "or_less"), (r"\bmissing or null\b", "missing_or_null"),
    (r"\btransfers? or mfs cash[- ]outs?\b", "transfers_or_cashouts"),
    (r"\btransfers? or logins?\b", "transfers_or_logins"), (r"\blogins? or transfers?\b", "logins_or_transfers"),
    (r"\bcard payments? or bill payments?\b", "cardpay_or_billpay"),
    (r",? (?:this one|this event|the current one) (?:included|counted|counting)\b,?", " this_one_included "),
    (r",? (?:counting|including) this (?:one|event)\b,?", " this_one_included "),
    (r",? which is (?:never|always) true\b,?", " "),
    (r"\bboth of those\b", "both_of_those"), (r"\bboth ends\b", "both_ends"),
    # "X or Y" wording taken from the keyword table itself
    (r"\bcity or district\b", "city_or_district"), (r"\bonline or pos\b", "online_or_pos"),
    (r"\bfraud or legit\b", "fraud_or_legit"), (r"\btrue or false\b", "true_or_false"),
]


LIST_MARK = r"(?i:(contains any of these,? ignoring case|is none of(?: these)?|is one of(?: these)?):?)"
LIST_ITEM = (r"(?:(?i:the number) -?\d+|(?i:the string) ⟦q\d+⟧|⟦q\d+⟧|\d{2}\+|\d{2}-\d{2}|-?\d+"
             r"|[A-Z][A-Z0-9_]*|(?i:true|false))")
LIST_RE = re.compile(LIST_MARK + r"\s*(" + LIST_ITEM + r"(?:(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+)"
                     + LIST_ITEM + r")*)(?![\w⟦])")


def _list_item(it: str, m: "Masked"):
    it = it.strip()
    if re.fullmatch(r"(?i:the number) (-?\d+)", it):
        return int(it.split()[-1])
    if re.fullmatch(r"(?i:the string) ⟦q\d+⟧", it):
        return m.values[it.split()[-1]]
    if it in m.values:
        return m.values[it]
    if re.fullmatch(r"-?\d+", it):
        return int(it)
    if it.lower() in ("true", "false"):
        return it.lower() == "true"
    return it                                      # enum value / age band, exact


def _collapse_lists(s: str, m: "Masked") -> str:
    """'is none of these: "BD", "IN"' -> 'is none of these ⟦l3⟧' so list commas never split a condition."""
    def rep(x):
        items = re.split(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+", x.group(2).strip())
        marker = x.group(1).lower()
        marker = ("contains any of these ignoring case" if marker.startswith("contains")
                  else "is none of these" if "none" in marker else "is one of these")
        return f"{marker} " + m.put("L", [_list_item(i, m) for i in items if i]) + " "
    return LIST_RE.sub(rep, s)


def _prepare(text: str) -> tuple[str, Masked]:
    m = Masked()
    s = unicodedata.normalize("NFC", text)
    s = s.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    s = re.sub(r'"([^"]*)"', lambda x: " " + m.put("Q", x.group(1)) + " ", s)        # quoted, exact
    s = _collapse_lists(s, m)                                                          # value lists -> one token
    s = re.sub(r"\(([^()]*)\)", lambda x: " " + m.put("P", x.group(1).lower()) + " ", s)
    s = s.lower()
    for pat, rep in PROTECT:
        s = re.sub(pat, rep, s)
    s = re.sub(r"\s+", " ", s).strip()
    return s, m


# --- outcome --------------------------------------------------------------------------------
def _outcome(s: str) -> tuple[dict, bool, str]:
    dec = DECISION_RE.findall(s)
    if len(dec) != 1:
        raise NotConfident(f"decision words found {len(dec)} times")
    reasons = REASON_RE.findall(s)
    reason_hits = REASON_RE.finditer(s)
    rs = [REASONS[r] if r else "NONE" for r in reasons]
    if len(rs) != 1:
        raise NotConfident(f"reason found {len(rs)} times")
    stop = bool(STOP_RE.search(s))
    cont = bool(CONTINUE_RE.search(s))
    if stop == cont:
        raise NotConfident("stop flag not said exactly once")
    then = {"decision": dec[0].upper(), "reason": rs[0], "freeze": bool(FREEZE_RE.search(s))}
    if then["freeze"] and then["decision"] != "DECLINE":
        raise NotConfident("freeze on a non-DECLINE rule")
    for rx in (DECISION_RE, STOP_RE, CONTINUE_RE, FREEZE_RE, ONCE_RE):
        s = rx.sub(" ", s)
    for hit in reason_hits:
        s = s.replace(hit.group(0), " ", 1)
    return then, stop, s


GLUE = {"if", "when", "and", "then", "also", "whenever", ",", ".", ":", ";", "-"}
ONCE_RE = re.compile(r"\bonce (?:that|it|this) (?:rule )?matches\b")


def _strip_glue(s: str) -> str:
    toks = re.findall(r"⟦[a-z]\d+⟧|[^\s,.;:]+|[,.;:]", s)
    while toks and toks[0] in GLUE:
        toks.pop(0)
    while toks and toks[-1] in GLUE:
        toks.pop()
    out = " ".join(toks)
    return re.sub(r"\s+([,.;:])", r"\1", out).strip()


# --- condition tree -------------------------------------------------------------------------
GROUP_ALL_RE = re.compile(r"^(?:(?:two|three|four|five|six|\d+) things(?: come together| are true| hold| happen)?"
                          r"|all of (?:these|the following)(?: (?:things|conditions))?(?: are (?:true|met))?"
                          r"|all (?:these|the following) (?:things|conditions)(?: are (?:true|met))?)\s*:\s*(.*)$")
GROUP_ANY_RE = re.compile(r"^(?:any one of (?:these|the following)(?: (?:things|conditions))?"
                          r"|at least one of (?:these|the following)(?: (?:things|conditions))?"
                          r"|any of (?:these|the following) (?:things|conditions))\s*(?:is true\s*)?:\s*(.*)$")
NOT_RE = re.compile(r"^it is not the case that\s+(.*)$")


def _pairs(s: str, pattern: str) -> list[tuple[str, str]]:
    """Split s on a regex; return [(part, separator after it)], dropping empty parts."""
    bits = re.split(f"({pattern})", s)
    out = []
    for i in range(0, len(bits), 2):
        part = bits[i].strip(" ,.")
        sep = bits[i + 1] if i + 1 < len(bits) else ""
        if part:
            out.append((part, sep))
        elif out and sep:
            out[-1] = (out[-1][0], sep)
    return out


def _split_top(s: str, word: str) -> list[tuple[str, str]]:
    """Separators of one connective ('and' or 'or'): ', and ', ' and ', '; ', ', ' (lists)."""
    other = "or" if word == "and" else "and"
    return _pairs(s, rf",\s*{word}\s+|\s+{word}\s+|;\s*(?:{word}\s+)?|,\s*(?!{other}\b)")


GROUP_START = r"(?:on top of both_of_those\s*,?\s*)?(?:either|both|it is not the case that)\b"


def _split_and(s: str) -> list[tuple[str, str]]:
    """Split an and-list, keeping a trailing 'either ...' / 'both ...' group in one piece."""
    out, rest = [], s
    while True:
        m = re.search(r",\s*and\s+|\s+and\s+|,\s+(?=(?:either|both|it is not the case)\b)|,\s+(?!or\b)", rest)
        if not m or re.match(GROUP_START, rest.strip()):
            out.append((rest, ""))     # the last piece, or a group that swallows the rest
            break
        out.append((rest[:m.start()], m.group(0)))
        rest = rest[m.end():]
    return [(p.strip(" ,."), sep) for p, sep in out if p.strip(" ,.")]


def _split_or(s: str) -> list[tuple[str, str]]:
    return _pairs(s, r",\s*or\s+|\s+or\s+|,\s+(?!and\b)")


def _parse_items(pairs: list[tuple[str, str]], depth: int) -> list[dict]:
    """Parse list items. A piece that does not parse on its own is re-joined with the next one,
    but only across a plain comma (a leaf may contain commas; never across 'and'/'or')."""
    out, i = [], 0
    while i < len(pairs):
        chunk, j = pairs[i][0], i
        while True:
            try:   # a re-joined chunk is one leaf: never split it again at the same commas
                out.append(_parse_cond(chunk, depth + 1) if j == i else _parse_leaf(_strip_glue(chunk)))
                break
            except NotConfident:
                if j + 1 < len(pairs) and pairs[j][1].strip() == ",":
                    j += 1
                    chunk = f"{chunk}, {pairs[j][0]}"
                else:
                    raise
        i = j + 1
    return out


def _parse_cond(s: str, depth: int = 0) -> dict:
    if depth > 8:
        raise NotConfident("nesting too deep")
    s = _strip_glue(s)
    s = re.sub(r"^on top of both_of_those\s*,?\s*", "", s)
    s = _strip_glue(s)
    if not s:
        raise NotConfident("empty condition")
    if s.startswith("all of an empty list of conditions"):
        return {"all": []}
    if s.startswith("any of an empty list of conditions") or s.startswith("one of an empty list of conditions"):
        return {"any": []}
    m = NOT_RE.match(s)
    if m:
        return {"not": _parse_cond(m.group(1), depth + 1)}
    m = GROUP_ALL_RE.match(s)
    if m:
        return {"all": _parse_items(_split_top(m.group(1), "and"), depth)}
    m = GROUP_ANY_RE.match(s)
    if m:
        return {"any": _parse_items(_split_top(m.group(1), "or"), depth)}
    if s.startswith("either "):
        body = s[len("either "):]
        tail = re.split(r",\s*and\s+", body, maxsplit=1)          # "either A or B, and C"
        if len(tail) == 2 and re.search(r"\bor\b", tail[0]):
            return {"all": [_parse_cond("either " + tail[0], depth + 1), _parse_cond(tail[1], depth + 1)]}
        return {"any": _parse_items(_split_or(body), depth)}
    if s.startswith("both "):
        body = s[len("both "):]
        tail = re.split(r",\s*or\s+", body, maxsplit=1)           # "both A and B, or C"
        if len(tail) == 2 and re.search(r"\band\b", tail[0]):
            return {"any": [_parse_cond("both " + tail[0], depth + 1), _parse_cond(tail[1], depth + 1)]}
        return {"all": _parse_items(_split_and(body), depth)}
    # top level: an and-list (that may end in a nested group), else an or-list, else one leaf
    parts = _split_and(s)
    if len(parts) > 1:
        items = _parse_items(parts, depth)
        return items[0] if len(items) == 1 else {"all": items}
    parts = _split_or(s)
    if len(parts) > 1:
        items = _parse_items(parts, depth)
        return items[0] if len(items) == 1 else {"any": items}
    return _parse_leaf(s)


# --- leaves -----------------------------------------------------------------------------------
NUM = r"-?\d+"
OUT_KINDS = ("transfer", "cash-out", "card payment", "bill payment")


def _is_out_phrase(s: str, m: Masked) -> bool:
    if re.search(r"\boutgoing payments?\b", s):
        return True
    for k, v in m.values.items():
        if k in s and isinstance(v, str) and all(w in v for w in ("transfer", "cash", "card", "bill")):
            return True
    return False


def _window(s: str) -> int | None:
    w = re.search(r"\b(?:in )?the (?:last |past )?(\d+) minutes? (?:before|leading up to|up to)\b", s)
    return int(w.group(1)) if w else None


def _value_token(tok: str, m: Masked):
    tok = tok.strip(" ,.")
    if tok in m.values:
        v = m.values[tok]
        if isinstance(v, list):
            return v
        return v
    if re.fullmatch(NUM, tok):
        return int(tok)
    if tok in ("true", "false"):
        return tok == "true"
    if tok == "null":
        return None
    raise NotConfident(f"value not understood: {tok!r}")


def _list_values(s: str, m: Masked) -> list:
    s = s.strip(" .")
    if re.fullmatch(TOKEN, s) and isinstance(m.values.get(s), list):
        return list(m.values[s])
    items = [x for x in re.split(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+", s.strip(" .")) if x]
    vals = []
    for it in items:
        it = it.strip()
        if re.fullmatch(TOKEN, it) or re.fullmatch(NUM, it) or it in ("true", "false"):
            vals.append(_value_token(it, m))
        elif re.fullmatch(r"the number (-?\d+)", it):
            vals.append(int(it.split()[-1]))
        elif re.fullmatch(r"the string " + TOKEN, it):
            vals.append(m.values[it.split()[-1]])
        elif it.upper().replace(" ", "_") in set().union(*ENUMS.values()) | AGE_BANDS:
            vals.append(it.upper().replace(" ", "_"))
        else:
            raise NotConfident(f"list item not understood: {it!r}")
    return vals


def _typed_value(s: str, m: Masked):
    s = s.strip(" ,.")
    t = re.fullmatch(r"(?:the )?number (" + NUM + r")", s)
    if t:
        return int(t.group(1))
    t = re.fullmatch(r"(?:the )?string (" + TOKEN + r")", s)
    if t:
        return str(m.values[t.group(1)])
    t = re.fullmatch(r"(?:the )?(?:boolean )?(true|false)", s)
    if t:
        return t.group(1) == "true"
    if s == "null":
        return None
    if re.fullmatch(TOKEN, s):
        return m.values[s]
    t = re.fullmatch(r"(" + NUM + r")(?: taka| minutes?| days?| times?)?", s)
    if t:
        return int(t.group(1))
    up = s.upper().replace(" ", "_")
    if up in set().union(*ENUMS.values()) | AGE_BANDS:
        return up
    raise NotConfident(f"value not understood: {s!r}")


def _operator(s: str, m: Masked) -> tuple[str, object, str]:
    """Find the comparison in a leaf. Returns (op, value, the leaf text without it)."""
    pats = [
        (r"\bis missing_or_null\b", "is_missing", None),
        (r"\bis (?:one of|among) an empty list of values\b", "in", "EMPTY"),
        (r"\bis none of an empty list of values\b", "not_in", "EMPTY"),
        (r"\bcontains any of an empty list of values\b", "contains_any", "EMPTY"),
        (r"\bcontains any of these,? ignoring case:?\s*(.+)$", "contains_any", "LIST"),
        (r"\bis none of(?: these)?:?\s*(.+)$", "not_in", "LIST"),
        (r"\bis one of(?: these)?:?\s*(.+)$", "in", "LIST"),
        (r"\b(?:is not equal to|is something other than|does not equal|is different from)\s+(.+)$", "neq", "VAL"),
        (rf"\b(?:is |are |was |were |of )?(?:at least|no fewer than)\s+({NUM})\b", "gte", "NUM"),
        (rf"\b(?:is |are |was |were |of )?(?:no more than|at most)\s+({NUM})\b", "lte", "NUM"),
        (rf"\b({NUM})(?: taka| minutes?| days?| times?)?(?: ago)?(?: [a-z\-]+)?(?: [a-z\-]+)? or_more\b", "gte", "NUM"),
        (rf"\b({NUM})(?: taka| minutes?| days?| times?)?(?: ago)?(?: [a-z\-]+)?(?: [a-z\-]+)? or_less\b", "lte", "NUM"),
        (rf"\b(?:is |are |was |were )?(?:more|greater|higher) than\s+({NUM})\b", "gt", "NUM"),
        (rf"\b(?:is |are |was |were )?(?:less|fewer|lower) than\s+({NUM})\b", "lt", "NUM"),
        (r"\b(?:is equal to|equals|is exactly|is set to)\s+(.+)$", "eq", "VAL"),
    ]
    for pat, op, kind in pats:
        mm = re.search(pat, s)
        if not mm:
            continue
        rest = (s[:mm.start()] + " " + s[mm.end():]).strip()
        if kind is None:
            return op, None, rest
        if kind == "EMPTY":
            return op, [], rest
        if kind == "LIST":
            return op, _list_values(mm.group(1), m), s[:mm.start()].strip()
        if kind == "NUM":
            return op, int(mm.group(1)), rest
        return op, _typed_value(mm.group(1), m), s[:mm.start()].strip()
    mm = re.search(r"\b(?:is|was|are)\s+(" + TOKEN + r"|the number " + NUM + r"|the string " + TOKEN
                   + r"|true|false|null|" + NUM + r"(?: taka| minutes?| days?)?)\s*$", s)
    if mm:
        return "eq", _typed_value(mm.group(1), m), s[:mm.start()].strip()
    raise NotConfident(f"no comparison found in {s!r}")


def _remove_numbers(s: str, *nums) -> str:
    for n in nums:
        s = re.sub(rf"(?<![\d-]){n}(?!\d)", " ", s, count=1)
    return s


FILLER = {"is", "are", "was", "were", "the", "a", "an", "of", "in", "taka", "minutes", "minute", "days", "day",
          "this", "event", "one", "before", "ago", "times", "or_more", "or_less", "and", "or", "it", "that"}


def _parse_leaf(s: str) -> dict:
    m = _CURRENT_MASK
    s = s.strip(" ,.")
    s = re.sub(r"\bon top of both_of_those\b", "", s).strip()

    # enum facts said in plain words (checked before "is one of", which they may contain)
    seg = re.search(r"\b(?:is )?(?:one of )?(?:our |the )?(student|salaried|business|elderly|expat[ -]family|expat|general)"
                    r" customers?\b", s)
    if seg and "segment" not in s:
        return _leaf("event.customer.segment", "eq", SEGMENT_WORDS[seg.group(1)], s, seg)
    band = re.search(r"\baged (\d+) or_more\b|\baged (\d{2})\s*(?:-|to)\s*(\d{2})\b|\bage band (?:is )?(?:of )?(\d{2}\+|\d{2}-\d{2})", s)
    if band:
        if band.group(1):
            if band.group(1) != "60":
                raise NotConfident("age band not understood")
            return _leaf("event.customer.age_band", "eq", "60+", s, band)
        if band.group(2):
            return _leaf("event.customer.age_band", "eq", f"{band.group(2)}-{band.group(3)}", s, band)
        return _leaf("event.customer.age_band", "eq", band.group(4), s, band)
    rail = re.search(r"\bsent (?:by|over|via|through|on) (npsb|beftn|rtgs|internal)\b", s)
    if rail:
        return _leaf("event.rail", "eq", rail.group(1).upper(), s, rail)
    if re.search(r"\bat a point of sale\b|\bused at (?:a )?pos\b", s) and not re.search(r"\b(?:is|equals)\b.*" + TOKEN, s):
        return _leaf("event.entry_mode", "eq", "POS", s, None)
    if re.search(r"\b(?:used|made|paid) online\b", s):
        return _leaf("event.entry_mode", "eq", "ONLINE", s, None)
    if re.search(r"\bnever paid before\b|\bpayee is new\b|\bnew payee\b", s) and not re.search(
            r"\b(?:equals?|is equal to|is not|something other|is (?:true|false))\b|or_more|or_less|total|sum", s):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if re.search(r"\bconfirmed\b.*\bfraud(?:ster)?\b|\bfraudster\b.*\bconfirmed\b", s) and not re.search(
            r"\b(?:equals?|is equal to|something other|is (?:true|false))\b", s):
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}
    if re.search(r"\b(?:made|sent|happened|done) (?:from|in|at) (?:the customer's|their|his|her) (?:usual|home)\b", s):
        return {"fact": "txn.geo_is_home", "op": "eq", "value": True}

    op, value, rest = _operator(s, m)
    fact, used = _fact(rest, m)
    subject = [w for w in re.findall(r"[a-z]+", rest) if w not in FILLER]
    if fact.startswith("undefined.") and not subject:
        raise NotConfident(f"no subject in {s!r}")
    leftover = _remove_numbers(rest, *used)
    if re.search(r"(?<![\w⟦])-?\d+(?![\w⟧])", leftover):
        raise NotConfident(f"unused number in {s!r}")
    return {"fact": fact, "op": op, "value": value}


def _leaf(fact, op, value, s, match):
    rest = s if match is None else (s[:match.start()] + s[match.end():])
    if re.search(r"(?<![\w⟦])-?\d+(?![\w⟧])", _remove_numbers(rest)):
        raise NotConfident(f"unused number in {s!r}")
    return {"fact": fact, "op": op, "value": value}


def _fact(s: str, m: Masked) -> tuple[str, list[int]]:
    """Map the leaf's wording (comparison removed) to one keyword. Returns (keyword, numbers used)."""
    w = _window(s)
    used = [w] if w is not None else []
    incl = "this_one_included" in s
    out = _is_out_phrase(s, m)
    has = lambda *ws: any(re.search(rf"\b{x}", s) for x in ws)                       # noqa: E731

    def windowed(table, key=None):
        k = (w, incl) if key is None else key
        if k not in table:
            return _undefined(s), used
        return table[k], used

    # most specific first ----------------------------------------------------------------
    if has("risk", "score", "credit", "fraud score"):
        return _undefined(s), used
    if has("beneficiar"):
        return "counterparty.mins_since_beneficiary_add", used
    if has("sim"):
        return "f.mins_since_sim_swap", used
    if has("password", "reset"):
        if has("method", "how"):
            return "f.last_reset_method", used
        return "f.mins_since_reset", used
    if has("device change", "changed (?:their |the |his |her )?device", "moved .*device", "switched device") \
            or (has("new device") and has("latest", "last", "most recent", "change")):
        if has("new device") and not has("minutes? ago", "minutes? since", "since"):
            return "f.new_device", used
        return "f.mins_since_device_change", used
    if has("fail") and has("log"):
        if has("same device", "this device", "the device", "from the device", "on the device"):
            return windowed({(30, False): "f.dev_fail_30m"}) if w else (_undefined(s), used)
        if w is None and has("minutes? ago", "minutes? since", "since", "last failed", "latest failed"):
            return "f.mins_since_fail", used
        if w == 25 and not incl:
            return "f.failed_25m", used
        return windowed({(n, False): f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)})
    if has("logged in successfully", "successful(?:ly)? log", "last logged in", "log(?:ged)? in success"):
        return "f.mins_since_login", used
    if has("different devices", "distinct devices", "different device"):
        return windowed({(60, False): "f.devices_60m"})
    if has("different customers", "distinct customers", "different people", "different persons"):
        return windowed({(60, False): "f.dev_people_60m"})
    if has("device") and re.search(r"\b10000\b", s) and has("transfer", "cash"):
        used.append(10000)
        return windowed({(60, False): "f.dev_big_60m"})
    if has("different (?:sending )?accounts", "distinct (?:sending )?accounts", "different senders",
           "distinct senders", "different payers", "accounts (?:have )?sent"):
        return windowed({(15, True): "f.senders_15m", (30, True): "f.cp_senders_30m",
                         (60, True): "f.senders_to_cp_60m", (60, False): "f.payers_60m"})
    if has("different (?:mfs )?agents", "distinct (?:mfs )?agents"):
        return windowed({(90, True): "f.agents_90m"})
    if has("card payment", "card transaction", "payments? (?:made )?(?:with|on|by) the (?:same )?card") and not out:
        if has("largest", "biggest", "highest", "maximum"):
            return windowed({(30, False): "f.card_max_30m", (120, True): "f.card_max_120m"})
        if re.search(r"\b100 taka or_less\b|\bof 100 taka\b|\b100 or_less\b", s):
            used.append(100)
            return windowed({(10, False): "f.small_card_10m"})
        return windowed({(5, False): "f.card_cnt_5m", (10, False): "f.card_count_10m",
                         (15, False): "f.card_txn_15m", (30, False): "f.card_30m"})
    if has("cash[- ]?outs?") and not out and not has("transfers_or_cashouts"):
        if has("largest", "biggest", "highest", "maximum"):
            return windowed({(45, False): "f.cash_max_45m"})
        return windowed({(10, False): "f.cashouts_10m", (60, False): "f.cash_count_60m"})
    if has("bill payment") and not out:
        return windowed({(20, False): "f.bills_20m"})
    if has("transfers_or_logins", "logins_or_transfers"):
        return windowed({(60, False): "f.cust_amt_60m"})
    if out:
        if has("total", "sum", "amount", "worth", "value"):
            return windowed({(15, False): "f.out_sum_15m", (30, False): "f.out_sum_30m", (60, False): "f.out_sum_60m",
                             (90, False): "f.out_sum_90m", (30, True): "f.out_sum_30m_inc"})
        if w is None and has("minutes? (?:ago|since)", "since", "last", "latest"):
            return "f.mins_since_out", used
        return windowed({(n, False): f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)} | {(60, False): "f.out_cnt_60m"})
    if has("transfer") and has("never paid before", "new payees?", "payees? (?:they|the customer|this customer) (?:has|have) never paid") \
            and has("total", "sum", "amount"):
        return windowed({(90, False): "f.out_new_sum_90m"})
    if has("largest", "biggest", "highest", "maximum") and has("transfer"):
        return windowed({(60, False): "f.tr_max_60m"})
    if has("memo") and has("latest", "last", "previous", "most recent", "earlier"):
        return ("f.last_out_memo" if has("cash", "transfers_or_cashouts") or "transfers_or_cashouts" in s
                else "f.last_memo"), used
    if w is not None:
        return _undefined(s), used             # a windowed quantity the table does not have

    # built-in facts ---------------------------------------------------------------------
    if has("could still spend", "available balance", "balance"):
        return "account.balance", used
    if has("percent", "per cent", "percentage", "%"):
        return "txn.amount_pct_of_monthly_avg", used
    if has("hour"):
        return "txn.hour", used
    if has("payee is new", "payee new", "whether the payee", "new payee", "never paid"):
        return "counterparty.is_new", used
    if has("first paid") and has("days? ago", "how many days", "days"):
        return "counterparty.first_seen_days", used
    if has("fraudster", "confirmed"):
        return "counterparty.confirmed_fraud", used
    if has("usual (?:city|district|place|location)", "home (?:city|district|location)") and has("whether", "is the", "made"):
        if has("customer's usual", "customer's home", "their usual", "home_geo"):
            pass
        return "txn.geo_is_home", used

    # event fields -------------------------------------------------------------------------
    table = [
        (("account was opened", "account age", "since the account was opened", "account has been open"),
         "event.customer.account_age_days"),
        (("last active",), "event.customer.last_active_days"),
        (("average monthly", "monthly average"), "event.customer.avg_monthly_out"),
        (("usual city", "usual district", "home city", "home district", "home location", "usual place"),
         "event.customer.home_geo"),
        (("segment",), "event.customer.segment"),
        (("age band", "age group"), "event.customer.age_band"),
        (("merchant's country", "merchant country", "country of the merchant"), "event.merchant.country"),
        (("merchant's category", "merchant category", "merchant sells", "kind of merchant", "category of the merchant"),
         "event.merchant.category"),
        (("merchant",), "event.merchant.id"),
        (("entry mode", "how the card was used"), "event.entry_mode"),
        (("bill category", "biller category", "kind of bill", "type of bill", "biller"), "event.biller_category"),
        (("payee's account", "payee account", "receiving account", "counterparty account"), "event.counterparty.account_id"),
        (("payee's bank", "payee bank"), "event.counterparty.bank"),
        (("payee's name", "payee name", "name of the payee", "payee is named"), "event.counterparty.name"),
        (("first paid", "first seen"), "event.counterparty.first_seen"),
        (("beneficiary's account", "saved payee's account"), "event.beneficiary.account_id"),
        (("agent",), "event.agent_id"),
        (("card",), "event.card_id"),
        (("old device", "previous device"), "event.old_device_id"),
        (("new device",), "event.new_device_id"),
        (("device",), "event.device_id"),
        (("rail",), "event.rail"),
        (("memo", "note", "message"), "event.memo"),
        (("source country", "country the remittance", "remittance came from", "sent from abroad"), "event.source_country"),
        (("paid the salary", "salary source", "employer", "source"), "event.source"),
        (("login worked", "login succeeded", "login was successful", "success"), "event.success"),
        (("reset method", "method"), "event.method"),
        (("verdict",), "event.verdict"),
        (("event type", "type of event", "kind of event"), "event.type"),
        (("customer's id", "customer id", "customer identifier"), "event.customer.id"),
        (("account id", "account's id", "own account"), "event.account_id"),
        (("place", "city", "district", "location", "geo", "where"), "event.geo"),
        (("amount", "taka", "sum", "value"), "event.amount"),
    ]
    for words, fact in table:
        if has(*words):
            return fact, used
    return _undefined(s), used


def _undefined(s: str) -> str:
    words = re.findall(r"[a-z]+", s)[:4]
    return "undefined." + ("_".join(words) or "fact")


# The leaf parser needs the masked values; set per parse (parsing is synchronous, no awaits).
_CURRENT_MASK = Masked()


def _count(c: dict, key: str) -> int:
    if not isinstance(c, dict):
        return 0
    n = 1 if key in c else 0
    for k in ("all", "any"):
        n += sum(_count(x, key) for x in c.get(k, []))
    if "not" in c:
        n += _count(c["not"], key)
    return n


def _leaves(c: dict) -> list[dict]:
    if "fact" in c:
        return [c]
    out = []
    for k in ("all", "any"):
        for x in c.get(k, []):
            out += _leaves(x)
    if "not" in c:
        out += _leaves(c["not"])
    return out


def _sanity(cond_text: str, when: dict) -> None:
    """Cheap cross-checks against the text: a silently dropped 'not' or number is worse than None."""
    if cond_text.count("not the case that") != _count(when, "not"):
        raise NotConfident("'it is not the case that' count does not match the tree")
    if "either " in cond_text and _count(when, "any") == 0:
        raise NotConfident("'either' said but no any-group built")
    if re.search(r"\bboth (?!of\b|ends\b)", cond_text) and _count(when, "all") == 0:
        raise NotConfident("'both' said but no all-group built")
    for leaf in _leaves(when):
        if not leaf["fact"].startswith("undefined.") and leaf["op"] in ("gt", "gte", "lt", "lte") \
                and not isinstance(leaf["value"], int):
            raise NotConfident("numeric comparison without an integer")


def parse_rule(text: str) -> dict | None:
    """Compiled rule {"when", "then", "stop"} for a desk-style rule text, or None if not confident."""
    global _CURRENT_MASK
    try:
        s, m = _prepare(text)
        _CURRENT_MASK = m
        then, stop, cond = _outcome(s)
        when = _parse_cond(cond)
        _sanity(cond, when)
        return {"when": when, "then": then, "stop": stop}
    except (NotConfident, KeyError, ValueError, IndexError):
        return None
