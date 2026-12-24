"""Spec 04, Req 4.5 / 5 / 9.1: trials run in isolated database clones with a frozen clock and deterministic
ids, so a recorded cassette replays with stable request hashes; a changed tool description is a miss."""

import os
import re
from dataclasses import replace

import pytest

from app.agent.providers.fakes import FakeEmbeddingClient, ScriptedLLMClient, call, reply
from app.agent.tools import REGISTRY
from evals.harness.isolation import Databases, default_clock, resolve_date
from evals.harness.scenario import Scenario
from evals.harness.trials import RunConfig, run_trial
from tests.integration.conftest import NOW

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
async def dbs():
    base = re.sub(
        r"/[^/]+$", "/ordersense_evaltest", os.environ.get("TEST_DATABASE_URL") or os.environ["DATABASE_URL"]
    )
    d = Databases(base, template="ordersense_evaltest_tpl", prefix="ordersense_evaltest")
    await d.ensure_template(FakeEmbeddingClient(), default_clock(NOW.date()))
    yield d
    await d.close()


def scenario(**kw) -> Scenario:
    base = {
        "id": "harness.check",
        "category": "ordering",
        "setup": [{"draft": {"location": "DT-ATRIUM", "name": "atrium", "suggestions": True}}],
        "turns": [{"user": "Which drafts do I have? ({atrium})"}],
        "graders": [
            {"tools_called": ["list_orders"]},
            {"reply_matches": ["All good"]},
            {"order_status": {"atrium": "DRAFT"}},
            {
                "db_state": {
                    "order": {"location": "DT-ATRIUM", "delivery_date": "tomorrow", "status": "DRAFT"}
                }
            },
        ],
    }
    return Scenario.model_validate({**base, **kw})


def config(mode, llm, tmp_path):
    return RunConfig(mode, llm, None, FakeEmbeddingClient(), default_clock(NOW.date()), cassettes=tmp_path)


async def test_record_replay_and_cassette_miss(dbs, tmp_path, monkeypatch):
    s = scenario()
    llm = ScriptedLLMClient(
        [call(("list_orders", {"status": "DRAFT"})), reply("All good, one draft.")], model="m1"
    )
    recorded = await run_trial(dbs, config("record", llm, tmp_path), s, 0)
    assert recorded.passed, recorded.failing
    assert recorded.record.tools == ["list_orders"] and recorded.record.made["atrium"].startswith("OS-")
    assert len((tmp_path / "harness.check" / "0.jsonl").read_text().splitlines()) == 2

    replayed = await run_trial(dbs, config("replay", None, tmp_path), s, 0)  # fresh clone, same hashes
    assert replayed.passed, replayed.failing
    assert replayed.record.final_reply == "All good, one draft." and replayed.cassette_miss is None
    assert replayed.record.made == recorded.record.made  # deterministic setup

    spec = REGISTRY["list_orders"]
    monkeypatch.setitem(REGISTRY, "list_orders", replace(spec, description=spec.description + " Changed."))
    missed = await run_trial(dbs, config("replay", None, tmp_path), s, 0)
    assert not missed.passed and missed.error.startswith("CASSETTE_MISS")
    assert "changed: tools" in missed.cassette_miss and "Changed." in missed.cassette_miss


async def test_trials_are_isolated(dbs, tmp_path):
    """Each trial creates the same draft; it only works if trial 1 doesn't see trial 0's order."""
    s = scenario(
        id="harness.isolation",
        setup=[],
        turns=[{"user": "Build tomorrow's order for Civic Center Kiosk"}],
        graders=[{"db_state": {"order": {"location": "DT-CIVIC", "delivery_date": "tomorrow"}}}],
    )
    tomorrow = resolve_date("tomorrow", default_clock(NOW.date())).isoformat()
    outcomes = []
    for trial in (0, 1):
        llm = ScriptedLLMClient(
            [
                call(("create_draft_order", {"location_code": "DT-CIVIC", "delivery_date": tomorrow})),
                reply("Done."),
            ]
        )
        outcomes.append(await run_trial(dbs, config("live", llm, tmp_path), s, trial))
    assert all(o.passed for o in outcomes), [(o.failing, o.record.tool_calls[0].result) for o in outcomes]
    results = [o.record.tool_calls[0].result for o in outcomes]
    assert all(r["ok"] for r in results)  # no "an order already exists" in trial 1
    assert (
        results[0]["created"]["order_number"] == results[1]["created"]["order_number"]
    )  # same clone state → same number
