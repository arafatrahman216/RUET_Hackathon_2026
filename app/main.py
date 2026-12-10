"""Night Watch service: GET /health, POST /decide.

Run with ONE worker (state lives in memory):
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1

Flow of POST /decide:
  parse (MALFORMED_JSON) -> validate (400s) -> per-night lock ->
  duplicate? replay stored answer | stale? 409 | else queue by seq ->
  process every event that is next in seq order -> wait (max gap_timeout_ms) for gaps.
"""
import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import config, pipeline
from app.constants import ACK
from app.llm.router import LLMRouter
from app.rules.compiler import CompiledRuleset, compile_ruleset
from app.session import Session, SessionStore, canonical
from app.validation import ApiError, validate_envelope, validate_event

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nightwatch")

store = SessionStore()
llm: LLMRouter


@asynccontextmanager
async def lifespan(_: FastAPI):
    global llm
    llm = LLMRouter()
    yield
    await llm.aclose()


app = FastAPI(lifespan=lifespan)

COMPILE_FAILED = (422, {"error": "COMPILATION_FAILED"})


def err(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code})


@app.api_route("/health", methods=["GET", "HEAD"])   # HEAD: uptime monitors ping with it
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    try:
        ev = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError, RecursionError):   # RecursionError: absurdly deep nesting
        return err(400, "MALFORMED_JSON")
    try:
        validate_envelope(ev)
        if ev["type"] == "SESSION_START":
            validate_event(ev)
            status, body = await session_start(ev)
        else:
            session = store.get(ev["session_id"])
            if session is None:
                raise ApiError(400, "UNKNOWN_SESSION")
            validate_event(ev, session)
            status, body = await ordered(session, ev)
    except ApiError as e:
        return err(e.status, e.code)
    except Exception:  # noqa: BLE001 — last line of defence: always answer JSON, never an HTML 500 page
        log.exception("unexpected error on %s", str(ev)[:200])
        return err(500, "INTERNAL_ERROR")
    return JSONResponse(status_code=status, content=body)


# --- SESSION_START ---------------------------------------------------------------------
async def session_start(ev: dict) -> tuple[int, dict]:
    s = store.get(ev["session_id"])
    if s is not None:                                  # duplicate: wait for the first one, replay it
        async with s.cond:
            return replay(s, ev)
    s = store.create(ev)
    async with s.cond:                                 # taken before any await: duplicates queue behind
        rules = ev["config"]["rules"]
        try:
            s.ruleset = await compile_ruleset(llm, rules)
            result = (200, dict(ACK))
        except Exception as e:  # noqa: BLE001 — night still exists, no rules: default applies
            log.exception("SESSION_START compile crashed: %s", e)
            default = rules.get("default")
            if not (isinstance(default, dict) and default.get("decision") in ("APPROVE", "HOLD", "DECLINE")
                    and isinstance(default.get("reason"), str)):
                default = {"decision": "APPROVE", "reason": "NONE"}
            s.ruleset = CompiledRuleset(str(rules.get("version", "")), default, [])
            result = COMPILE_FAILED
        record(s, ev, result)
        return result


# --- ordering, duplicates, gaps -----------------------------------------------------------
def record(s: Session, ev: dict, result: tuple[int, dict]) -> None:
    seq = ev["seq"]
    s.payloads[seq] = canonical(ev)
    s.responses[seq] = result
    s.processed[seq] = ev
    s.history.append(ev)                               # after processing: features see earlier events only


def replay(s: Session, ev: dict) -> tuple[int, dict]:
    if s.payloads.get(ev["seq"]) != canonical(ev):
        raise ApiError(409, "PAYLOAD_MISMATCH")
    return s.responses[ev["seq"]]


async def ordered(s: Session, ev: dict) -> tuple[int, dict]:
    seq = ev["seq"]
    gap_s = s.config["gap_timeout_ms"] / 1000
    loop = asyncio.get_running_loop()
    async with s.cond:
        if seq in s.responses:
            return replay(s, ev)
        if seq in s.given_up or seq < s.next_seq:
            raise ApiError(409, "STALE_SEQ")
        if seq in s.pending:
            if canonical(s.pending[seq]) != canonical(ev):
                raise ApiError(409, "PAYLOAD_MISMATCH")
        else:
            s.pending[seq] = ev
            if ev["type"] == "RULES_UPDATE":           # start compiling now, not when its turn comes
                s.compile_tasks[seq] = asyncio.create_task(
                    compile_ruleset(llm, ev["rules"], time.monotonic() + config.COMPILE_BUDGET_S))
        await drain(s)

        deadline = loop.time() + gap_s
        while seq not in s.responses:
            remaining = deadline - loop.time()
            if remaining <= 0:
                # Gap timeout: give up every missing slot before the earliest waiting event.
                lowest = min(s.pending)
                while s.next_seq < lowest:
                    log.info("%s: giving up seq %d", s.session_id, s.next_seq)
                    s.given_up.add(s.next_seq)
                    s.next_seq += 1
                await drain(s)
                deadline = loop.time() + gap_s
                continue
            try:
                await asyncio.wait_for(s.cond.wait(), remaining)
            except TimeoutError:
                pass
        return s.responses[seq]


async def drain(s: Session) -> None:
    """Process every pending event that is next in seq order. Caller holds s.cond."""
    progressed = False
    while s.next_seq in s.pending:
        ev = s.pending.pop(s.next_seq)
        try:
            result = await handle(s, ev)
        except Exception:  # noqa: BLE001 — a bug on one event must not stall the night on its seq
            log.exception("%s seq %s crashed", s.session_id, ev.get("seq"))
            result = (500, {"error": "INTERNAL_ERROR"})
        record(s, ev, result)
        s.next_seq += 1
        progressed = True
    if progressed:
        s.cond.notify_all()


async def handle(s: Session, ev: dict) -> tuple[int, dict]:
    t = ev["type"]
    if t == "RULES_UPDATE":
        try:
            s.ruleset = await s.compile_tasks.pop(ev["seq"])
        except Exception as e:  # noqa: BLE001 — previous ruleset stays in force
            log.exception("RULES_UPDATE compile crashed: %s", e)
            return COMPILE_FAILED
        return 200, dict(ACK)
    if t == "SESSION_END":
        return 200, dict(ACK)
    return 200, pipeline.process(s, ev)
