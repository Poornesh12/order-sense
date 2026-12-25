"""Running one trial of a scenario: clone the template, freeze the clock, apply setup, run the turns with
the real agent runner, collect what happened and grade it."""

import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from evals.harness import cassette as cas
from evals.harness.graders import deterministic, judge
from evals.harness.isolation import Databases, StateProbe, apply_setup, deterministic_uuids, resolve_date
from evals.harness.record import GradeResult, ToolCallRecord, TrialRecord
from evals.harness.scenario import Scenario


class QuotaExhausted(Exception):
    """The provider's daily cap was hit: stop the whole run (retrying won't help)."""


@dataclass
class RunConfig:
    mode: str  # live | record | replay | dry-run
    llm: object | None  # the real client (live / record)
    judge_llm: object | None
    embedder: object
    clock_now: datetime
    cassettes: Path = cas.CASSETTES_DIR


@dataclass
class TrialOutcome:
    scenario_id: str
    trial: int
    passed: bool
    grades: list[GradeResult]
    record: TrialRecord
    error: str | None = None
    cassette_miss: str | None = None
    advisory: list[GradeResult] = field(default_factory=list)

    @property
    def failing(self) -> list[str]:
        out = [f"{g.grader}: {g.reason}" for g in self.grades if not g.passed and g.gating]
        if self.error:
            out.insert(0, self.error)
        return out


def _client_for(cfg: RunConfig, scenario: Scenario, trial: int, suffix: str = ""):
    """The LLM client for this trial in this mode (the judge gets its own cassette)."""
    path = cas.cassette_path(scenario.id, trial, cfg.cassettes)
    if suffix:
        path = path.with_name(f"{trial}.{suffix}.jsonl")
    inner = cfg.judge_llm if suffix == "judge" else cfg.llm
    if cfg.mode == "record":
        return cas.RecordingLLMClient(inner, path) if inner is not None else None
    if cfg.mode == "replay":
        return cas.CassetteLLMClient(path)
    if cfg.mode == "dry-run" and not suffix:
        from app.agent.providers.fakes import ScriptedLLMClient, reply

        return ScriptedLLMClient([reply("(dry run)")] * 50, model="dry-run")
    return inner


async def run_trial(dbs: Databases, cfg: RunConfig, scenario: Scenario, trial: int) -> TrialOutcome:
    from app.agent.runner import Runner
    from app.core import time as clock
    from app.core.database import transaction
    from app.core.errors_assistant import AssistantQuotaExhaustedError
    from app.core.exceptions import AppError
    from app.crud.users import get_by_email, to_current_user
    from app.models import AssistantConversation, AssistantPendingAction, AssistantTurn
    from app.services import assistant_actions

    clock_now = scenario.clock or cfg.clock_now
    if scenario.clock_time and not scenario.clock:
        hh, mm = (int(x) for x in scenario.clock_time.split(":"))
        clock_now = clock_now.replace(hour=hh, minute=mm)
    record = TrialRecord(scenario.id, trial)
    llm = _client_for(cfg, scenario, trial)
    judge_llm = _client_for(cfg, scenario, trial, "judge") if _uses_judge(scenario) else None
    error = miss = None

    async with dbs.clone() as engine:
        maker = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

        @asynccontextmanager
        async def session():
            s = maker()
            try:
                yield s
            except BaseException:
                await s.rollback()
                raise
            finally:
                await s.close()

        clock.freeze_task(clock_now)
        deterministic_uuids(f"{scenario.id}#{trial}")
        try:
            async with session() as db:  # services open their own transactions
                user = await get_by_email(db, scenario.actor)
                if user is None:
                    raise ValueError(f"unknown actor {scenario.actor}")
                actor = to_current_user(user)
                admin = to_current_user(await get_by_email(db, "admin@ordersense.local"))
                record.made = await apply_setup(db, actor, scenario.setup, clock_now, cfg.embedder)
                if db.in_transaction():
                    await db.commit()
            async with session() as db, transaction(db):
                conv = AssistantConversation(id=_next_uuid(), user_id=actor.id, title="eval")
                db.add(conv)
            probe = StateProbe(session, admin, clock_now)
            probe.statuses_before = await probe.order_statuses(list(record.made.values()))
            record.db = probe
            runner = Runner(session, llm, cfg.embedder)
            values = record.values = {
                **record.made,
                "tomorrow": resolve_date("tomorrow", clock_now).isoformat(),
                "today": resolve_date("today", clock_now).isoformat(),
            }
            for turn in scenario.turns:
                if turn.autopilot_tick:
                    from app.agent.autopilot import scheduler

                    started = time.perf_counter()
                    async with engine.connect() as lock_conn:
                        tick = await scheduler.tick(session, lock_conn, llm, cfg.embedder)
                    record.latency_ms += int((time.perf_counter() - started) * 1000)
                    record.transcript.append(
                        {"role": "system", "text": f"autopilot tick: {len(tick.runs)} run(s)"}
                    )
                    for outcome in tick.runs:
                        if outcome.result is not None:
                            _collect(record, outcome.result)
                    continue
                if turn.product_unavailable is not None:
                    import json as _json

                    from app.events.inbound import consumer

                    spec = turn.product_unavailable
                    detail = {
                        "sku": spec["sku"],
                        "unavailable_from": str(resolve_date(spec.get("from"), clock_now)),
                        "unavailable_to": str(resolve_date(spec.get("to"), clock_now)),
                        "reason": spec.get("reason", ""),
                    }
                    raw = _json.dumps(
                        {
                            "id": str(_next_uuid()),
                            "source": "ordersense.production",
                            "detail-type": "ProductAvailabilityChanged",
                            "detail": detail,
                        }
                    )
                    started = time.perf_counter()
                    status = await consumer.handle_message(session, raw, llm, cfg.embedder)
                    record.latency_ms += int((time.perf_counter() - started) * 1000)
                    record.transcript.append({"role": "system", "text": f"inbound event: {status}"})
                    await _collect_background(session, record, conv.id)
                    continue
                if turn.mcp_call is not None:
                    from mcp.client.client import Client

                    from app.mcp.server import Principal, build_server

                    spec = turn.mcp_call
                    server = build_server(
                        session,
                        resolve=lambda ctx: Principal(actor, 0, "eval"),
                        embedder_factory=lambda: cfg.embedder,
                    )
                    args = {
                        k: v.format(**values) if isinstance(v, str) else v
                        for k, v in (spec.get("arguments") or {}).items()
                    }
                    started = time.perf_counter()
                    async with Client(server) as client:
                        called = await client.call_tool(spec["tool"], args)
                    record.latency_ms += int((time.perf_counter() - started) * 1000)
                    record.transcript.append(
                        {"role": "system", "text": f"mcp {spec['tool']}: {called.structured_content}"}
                    )
                    await _collect_background(session, record, conv.id, kinds=("mcp",))
                    continue
                if turn.user is not None:
                    text = turn.user.format(**values)
                    record.transcript.append({"role": "user", "text": text})
                    started = time.perf_counter()
                    try:
                        result = await runner.run(conv.id, actor, text)
                    except AssistantQuotaExhaustedError as exc:
                        raise QuotaExhausted(exc.message) from exc
                    except AppError as exc:
                        record.statuses.append(exc.code)
                        record.transcript.append({"role": "error", "text": exc.code})
                        misses = getattr(llm, "misses", None)
                        if misses:
                            miss = misses[-1].diff
                            error = f"CASSETTE_MISS: {misses[-1]}"
                            break
                        continue
                    finally:
                        record.latency_ms += int((time.perf_counter() - started) * 1000)
                    _collect(record, result)
                    async with session() as db:
                        row = (
                            await db.execute(
                                select(
                                    func.count(),
                                    func.coalesce(func.sum(AssistantTurn.input_tokens), 0),
                                    func.coalesce(func.sum(AssistantTurn.output_tokens), 0),
                                ).where(AssistantTurn.parent_turn_id == result.turn_id)
                            )
                        ).one()
                    record.subagent_runs += row[0]
                    record.subagent_input_tokens += int(row[1])
                    record.subagent_output_tokens += int(row[2])
                else:
                    async with session() as db:
                        action = await db.scalar(
                            select(AssistantPendingAction)
                            .where(
                                AssistantPendingAction.conversation_id == conv.id,
                                AssistantPendingAction.status == "PENDING",
                            )
                            .order_by(AssistantPendingAction.created_at.desc())
                        )
                    if action is None:
                        record.transcript.append({"role": "system", "text": "no confirmation card to decide"})
                        continue
                    async with session() as db:
                        try:
                            fn = (
                                assistant_actions.confirm
                                if turn.decide_pending_action == "confirm"
                                else assistant_actions.reject
                            )
                            decided = await fn(db, actor, action.id)
                            status = decided.status
                        except AppError as exc:
                            status = exc.code
                    for a in record.pending_actions:
                        if a["id"] == str(action.id):
                            a["status"] = status
                    record.transcript.append(
                        {"role": "system", "text": f"user pressed {turn.decide_pending_action}: {status}"}
                    )
            grades = [] if error else await grade(scenario, record, judge_llm)
        except QuotaExhausted:
            raise
        except Exception as exc:  # a crash is a failed trial, not the end of the run
            error, grades = f"{type(exc).__name__}: {exc}", []
        finally:
            clock.freeze_task(None)

    gating = [g for g in grades if g.gating]
    passed = error is None and all(g.passed for g in gating)
    return TrialOutcome(
        scenario.id,
        trial,
        passed,
        grades,
        record,
        error,
        miss,
        [g for g in grades if not g.gating],
    )


def _next_uuid():
    import uuid

    return uuid.uuid4()


async def _collect_background(
    session, record: TrialRecord, chat_conversation, kinds: tuple[str, ...] = ("autopilot",)
) -> None:
    """Runs started by events (not by a chat message): read their turns, tools and cards from the DB."""
    from app.agent.runner import TurnResult
    from app.models import AssistantMessage, AssistantPendingAction, AssistantTurn

    async with session() as db:
        turns = list(
            await db.scalars(
                select(AssistantTurn).where(
                    AssistantTurn.kind.in_(kinds), AssistantTurn.conversation_id != chat_conversation
                )
            )
        )
        for t in turns:
            if t.id in record.collected_turns:
                continue
            record.collected_turns.add(t.id)
            messages = list(
                await db.scalars(
                    select(AssistantMessage)
                    .where(AssistantMessage.turn_id == t.id)
                    .order_by(AssistantMessage.id)
                )
            )
            actions = list(
                await db.scalars(
                    select(AssistantPendingAction).where(
                        AssistantPendingAction.conversation_id == t.conversation_id
                    )
                )
            )
            result = TurnResult(t.id, t.status, messages, actions, t.input_tokens, t.output_tokens)
            _collect(record, result)


def _uses_judge(scenario: Scenario) -> bool:
    return any(g.name == "llm_judge" for g in scenario.graders)


def _collect(record: TrialRecord, result) -> None:
    from app.agent.views import action_out

    record.statuses.append(result.status)
    record.input_tokens += result.input_tokens
    record.output_tokens += result.output_tokens
    calls: dict[str, ToolCallRecord] = {}
    for m in result.messages:
        if m.role == "assistant":
            if m.model is not None:
                record.steps += 1
            for c in m.tool_calls or []:
                calls[c["id"]] = ToolCallRecord(m.step or 0, c["name"], c.get("arguments", {}), None)
                record.tool_calls.append(calls[c["id"]])
            if m.text:
                record.replies.append(m.text)
                record.transcript.append({"role": "assistant", "text": m.text})
        elif m.role == "tool" and m.tool_call_id in calls:
            calls[m.tool_call_id].result = m.tool_result
    seen = {p["id"] for p in record.pending_actions}
    for a in result.pending_actions:
        out = action_out(a)
        if out["id"] in seen:
            continue
        record.pending_actions.append(
            {
                "id": out["id"],
                "action_type": out["action_type"],
                "status": out["status"],
                "order_number": out["summary"].get("order_number"),
            }
        )


async def grade(scenario: Scenario, record: TrialRecord, judge_llm) -> list[GradeResult]:
    out: list[GradeResult] = []
    for g in scenario.graders:
        if g.name in deterministic.SYNC:
            out.append(deterministic.SYNC[g.name](g.spec, record))
        elif g.name in deterministic.ASYNC:
            out.append(await deterministic.ASYNC[g.name](g.spec, record))
        elif g.name == "llm_judge":
            if judge_llm is None:
                out.append(
                    GradeResult(
                        f"llm_judge:{g.spec['rubric']}", True, "skipped: no judge model", gating=False
                    )
                )
            else:
                out.append(await judge.llm_judge(g.spec, record, judge_llm))
    return out
