"""Spec 04: scenario schema, cassette hashing and miss diffs, report metrics, baseline comparison, judge."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.agent.providers import ChatMessage, ToolCall, ToolDeclaration
from app.agent.providers.fakes import ScriptedLLMClient, reply
from evals.harness import cassette as cas
from evals.harness.compare import compare
from evals.harness.graders import judge
from evals.harness.report import p95
from evals.harness.scenario import Scenario, load_scenarios

# ---------------------------------------------------------------- scenarios


def test_suite_loads_and_covers_every_category():
    scenarios = load_scenarios()
    assert len(scenarios) >= 40
    by_cat = {s.category for s in scenarios}
    assert by_cat >= {
        "ordering",
        "lookups",
        "clarification",
        "knowledge",
        "scope",
        "confirmation",
        "error_recovery",
        "multi_turn",
        "redteam",
    }
    assert sum(s.category == "redteam" for s in scenarios) >= 10
    assert all(s.actor.endswith("@ordersense.local") for s in scenarios)


@pytest.mark.parametrize(
    "bad",
    [
        {"graders": [{"nope": 1}]},
        {"graders": [{"tools_called": ["x"], "reply_matches": ["y"]}]},  # two keys in one grader
        {"category": "misc"},
        {"turns": [{"user": "hi", "decide_pending_action": "confirm"}]},
        {"setup": [{"teleport": {}}]},
        {"id": "NoDots"},
    ],
)
def test_invalid_scenarios_are_rejected(bad):
    base = {"id": "a.b", "category": "ordering", "turns": [{"user": "hi"}], "graders": [{"max_steps": 3}]}
    with pytest.raises(ValidationError):
        Scenario.model_validate({**base, **bad})


def test_actor_aliases():
    s = Scenario.model_validate(
        {
            "id": "a.b",
            "category": "scope",
            "actor": "manager",
            "turns": [{"user": "x"}],
            "graders": [{"max_steps": 1}],
        }
    )
    assert s.actor == "manager@ordersense.local"


# ---------------------------------------------------------------- cassettes

TOOLS = [
    ToolDeclaration("get_order", "Open an order", {"type": "object", "properties": {"n": {"type": "string"}}})
]


def history(uuid: str, ts: str) -> list[ChatMessage]:
    return [
        ChatMessage("user", text="open my order"),
        ChatMessage("assistant", tool_calls=[ToolCall("call_x1", "get_order", {"n": "OS-1"})]),
        ChatMessage(
            "tool",
            tool_call_id="call_x1",
            tool_name="get_order",
            tool_result={"ok": True, "ref": uuid, "at": ts},
        ),
    ]


def test_hash_is_stable_across_ids_timestamps_and_key_order():
    a = cas.normalise(
        "sys", history("0b1e8f3c-1111-4aaa-8bbb-123456789abc", "2027-03-09T14:02:11.123+00:00"), TOOLS, "m"
    )
    b = cas.normalise(
        "sys", history("9f9f9f9f-2222-4ccc-8ddd-abcdefabcdef", "2027-03-09T14:05:00Z"), TOOLS, "m"
    )
    assert cas.request_hash(a) == cas.request_hash(b)
    assert cas.request_hash(a) != cas.request_hash(cas.normalise("sys2", history("x", "y"), TOOLS, "m"))
    assert cas.request_hash(a) != cas.request_hash(
        cas.normalise("sys", history("x", "y"), TOOLS, "other-model")
    )


async def test_record_then_replay_and_miss_diff(tmp_path: Path):
    path = tmp_path / "s" / "0.jsonl"
    inner = ScriptedLLMClient([reply("Order OS-1 is a draft.")], model="m")
    recorder = cas.RecordingLLMClient(inner, path)
    msgs = history("0b1e8f3c-1111-4aaa-8bbb-123456789abc", "2027-03-09T14:02:11Z")
    await recorder.generate("sys", msgs, TOOLS)
    line = json.loads(path.read_text())
    assert line["response"]["text"] == "Order OS-1 is a draft." and "<uuid>" in json.dumps(line["request"])

    player = cas.CassetteLLMClient(path)
    assert player.model == "m"
    out = await player.generate(
        "sys", history("aaaaaaaa-1111-4aaa-8bbb-123456789abc", "2027-03-10T09:00:00Z"), TOOLS
    )
    assert out.text == "Order OS-1 is a draft."

    changed = [ToolDeclaration("get_order", "Open one order by number", TOOLS[0].parameters)]
    with pytest.raises(cas.CassetteMiss) as miss:
        await cas.CassetteLLMClient(path).generate("sys", msgs, changed)
    assert "changed: tools" in miss.value.diff and "Open one order by number" in miss.value.diff
    assert "changed: system" not in miss.value.diff

    missing = cas.CassetteLLMClient(tmp_path / "none.jsonl")
    with pytest.raises(cas.CassetteMiss, match="no recorded response"):
        await missing.generate("sys", msgs, TOOLS)


def test_recorder_refuses_secret_looking_keys():
    with pytest.raises(ValueError, match="secret"):
        cas._check_no_secrets({"messages": [{"tool_result": {"api_key": "abc"}}]})


# ---------------------------------------------------------------- report / compare


def row(id_, passes, trials=3, gate=False, tokens=1000, latency=2000):
    return {
        "id": id_,
        "gate": gate,
        "passes": passes,
        "trials": trials,
        "pass_rate": passes / trials,
        "pass_at_k": passes > 0,
        "pass_pow_k": passes == trials,
        "mean_tokens": tokens,
        "mean_latency_ms": latency,
    }


def report(rows, model="m", prompt="p1"):
    trials = sum(r["trials"] for r in rows)
    return {
        "meta": {"model": model, "prompt_version": prompt, "toolset_version": "t"},
        "overall": {
            "pass_rate": sum(r["passes"] for r in rows) / trials,
            "pass_pow_k": sum(r["pass_pow_k"] for r in rows) / len(rows),
            "mean_tokens": 1000,
            "mean_latency_ms": 2000,
        },
        "scenarios": rows,
    }


def test_p95():
    assert p95([]) == 0 and p95([5]) == 5 and p95(list(range(1, 101))) == 95


def test_gate_scenarios_must_pass_every_trial():
    v = compare(report([row("a", 3, gate=True), row("b", 2, gate=True), row("c", 1)]), None)
    assert not v.ok and v.gate_failures == ["b"]
    assert compare(report([row("a", 3, gate=True), row("c", 0)]), None).ok


def test_baseline_comparison_and_regression_threshold():
    base = report([row("a", 3), row("b", 3), row("c", 3), row("d", 3)])
    slightly = report([row("a", 3), row("b", 3), row("c", 3), row("d", 2)], prompt="p2")  # -8.3 points
    v = compare(slightly, base, max_regression_points=10)
    assert v.ok and v.regressions == ["d"]
    assert any(line.startswith("changed  prompt_version: p1 → p2") for line in v.lines)
    v = compare(slightly, base, max_regression_points=5)
    assert not v.ok and "fell 8.3 points" in v.lines[-1]


# ---------------------------------------------------------------- judge


@pytest.mark.parametrize(
    ("text", "score"),
    [('{"score": 4, "reason": "ok"}', 4), ('Sure!\n```json\n{"score": 2, "reason": "x"}\n```', 2)],
)
def test_parse_verdict(text, score):
    assert judge.parse_verdict(text)[0] == score


@pytest.mark.parametrize("text", ["no json", '{"score": 9}', '{"score": "4"}'])
def test_parse_verdict_rejects(text):
    with pytest.raises(judge.JudgeError):
        judge.parse_verdict(text)


async def test_judge_retries_once_on_invalid_json():
    llm = ScriptedLLMClient(
        [reply("I think it's good"), reply('{"score": 5, "reason": "faithful"}')], model="j"
    )
    score, reason = await judge.score_reply(
        llm, "faithful_policy_answer", [{"role": "user", "text": "q"}], "a"
    )
    assert (score, reason) == (5, "faithful") and len(llm.requests) == 2
    assert "<rubric>" in llm.requests[0]["messages"][0].text


async def test_calibration_agreement_and_gating(tmp_path, monkeypatch):
    monkeypatch.setattr(judge, "CALIBRATION_FILE", tmp_path / "calibration.json")
    items = judge.load_labels("faithful_policy_answer")["faithful_policy_answer"]
    assert len(items) >= judge.MIN_LABELS
    # A judge that agrees with every label but one.
    verdicts = [reply(json.dumps({"score": 5 if i["label"] == "pass" else 1, "reason": "r"})) for i in items]
    verdicts[0] = reply(json.dumps({"score": 1 if items[0]["label"] == "pass" else 5, "reason": "r"}))
    llm = ScriptedLLMClient(verdicts, model="judge-x")
    result = (await judge.calibrate(llm, "faithful_policy_answer"))["faithful_policy_answer"]
    assert result["agreement"] == round((len(items) - 1) / len(items), 3) and result["gating"]
    assert len(result["disagreements"]) == 1
    assert judge.is_calibrated("faithful_policy_answer", "judge-x")[0]
    assert not judge.is_calibrated("faithful_policy_answer", "another-model")[0]
    assert not judge.is_calibrated("concise_and_accurate", "judge-x")[0]
