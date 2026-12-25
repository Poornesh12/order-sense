"""Eval report (spec 04, Req 4.6, 4.7): per scenario pass rate, pass@k, pass^k, latency, tokens and cost;
overall and per-category summaries; JSON file plus a console table."""

import math
import os
import statistics
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml

from evals.harness.scenario import Scenario
from evals.harness.trials import TrialOutcome

HERE = Path(__file__).resolve().parents[1]
PRICES_FILE = HERE / "prices.yaml"


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


def prices() -> dict:
    return yaml.safe_load(PRICES_FILE.read_text()) if PRICES_FILE.exists() else {}


def cost_usd(model: str, input_tokens: int, output_tokens: int, table: dict) -> float:
    """Estimated cost; models not in prices.yaml (or `:free` ones) count as 0."""
    p = table.get(model) or {}
    return (input_tokens * p.get("input_per_mtok", 0) + output_tokens * p.get("output_per_mtok", 0)) / 1e6


def git_commit() -> str:
    if os.environ.get("GIT_COMMIT"):
        return os.environ["GIT_COMMIT"]
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            cwd=HERE,
            timeout=5,
            check=False,
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


@dataclass
class Meta:
    mode: str
    trials: int
    model: str
    judge_model: str | None
    embedding_model: str
    prompt_version: str
    toolset_version: str
    clock: str
    started_at: str
    seconds: float = 0.0


def scenario_summary(s: Scenario, outcomes: list[TrialOutcome], model: str, table: dict) -> dict:
    k = len(outcomes)
    passes = [o.passed for o in outcomes]
    latencies = [o.record.latency_ms for o in outcomes]
    tokens = [o.record.tokens for o in outcomes]
    cost = sum(
        cost_usd(
            model,
            o.record.input_tokens + o.record.subagent_input_tokens,
            o.record.output_tokens + o.record.subagent_output_tokens,
            table,
        )
        for o in outcomes
    )
    return {
        "id": s.id,
        "category": s.category,
        "tags": s.tags,
        "gate": s.gate,
        "trials": k,
        "passes": sum(passes),
        "pass_rate": round(sum(passes) / k, 3) if k else 0.0,
        "pass_at_k": any(passes),
        "pass_pow_k": all(passes) and k > 0,
        "mean_latency_ms": round(statistics.fmean(latencies)) if latencies else 0,
        "p95_latency_ms": round(p95(latencies)),
        "mean_tokens": round(statistics.fmean(tokens)) if tokens else 0,
        "mean_subagent_tokens": round(
            statistics.fmean(
                [o.record.subagent_input_tokens + o.record.subagent_output_tokens for o in outcomes]
            )
        )
        if outcomes
        else 0,
        "mean_subagent_runs": round(statistics.fmean([o.record.subagent_runs for o in outcomes]), 1)
        if outcomes
        else 0,
        "cost_usd": round(cost, 6),
        "failing": sorted({f for o in outcomes for f in o.failing}),
        "advisory": sorted({f"{g.grader}: {g.reason}" for o in outcomes for g in o.advisory}),
        "cassette_miss": next((o.cassette_miss for o in outcomes if o.cassette_miss), None),
        "runs": [
            {
                "trial": o.trial,
                "passed": o.passed,
                "error": o.error,
                "steps": o.record.steps,
                "tokens": o.record.tokens,
                "latency_ms": o.record.latency_ms,
                "tools": o.record.tools,
                "statuses": o.record.statuses,
                "final_reply": o.record.final_reply,
                "grades": [g.to_dict() for g in o.grades],
            }
            for o in outcomes
        ],
    }


def _aggregate(rows: list[dict]) -> dict:
    n = len(rows)
    trials = sum(r["trials"] for r in rows)
    return {
        "scenarios": n,
        "trials": trials,
        "pass_rate": round(sum(r["passes"] for r in rows) / trials, 3) if trials else 0.0,
        "pass_at_k": round(sum(r["pass_at_k"] for r in rows) / n, 3) if n else 0.0,
        "pass_pow_k": round(sum(r["pass_pow_k"] for r in rows) / n, 3) if n else 0.0,
        "mean_tokens": round(statistics.fmean([r["mean_tokens"] for r in rows])) if rows else 0,
        "mean_subagent_tokens": round(statistics.fmean([r.get("mean_subagent_tokens", 0) for r in rows]))
        if rows
        else 0,
        "mean_latency_ms": round(statistics.fmean([r["mean_latency_ms"] for r in rows])) if rows else 0,
        "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
    }


def build_report(meta: Meta, scenarios: list[Scenario], outcomes: list[TrialOutcome]) -> dict:
    table = prices()
    by_id: dict[str, list[TrialOutcome]] = {}
    for o in outcomes:
        by_id.setdefault(o.scenario_id, []).append(o)
    rows = [
        scenario_summary(s, sorted(by_id.get(s.id, []), key=lambda o: o.trial), meta.model, table)
        for s in scenarios
    ]
    categories = sorted({r["category"] for r in rows})
    return {
        "meta": {**meta.__dict__, "git_commit": git_commit()},
        "overall": _aggregate(rows),
        "categories": {c: _aggregate([r for r in rows if r["category"] == c]) for c in categories},
        "scenarios": rows,
    }


def print_report(report: dict) -> None:
    m, o = report["meta"], report["overall"]
    print(
        f"\n{'scenario':<44} {'cat':<14} {'pass':>5} {'^k':>3} {'p95 ms':>7} {'tokens':>7} "
        f"{'sub':>6} {'$':>8}"
    )
    for r in report["scenarios"]:
        mark = "✓" if r["pass_pow_k"] else ("~" if r["pass_at_k"] else "✗")
        gate = "*" if r["gate"] else " "
        print(
            f"{mark}{gate}{r['id']:<42} {r['category']:<14} {r['passes']}/{r['trials']:<3} "
            f"{'yes' if r['pass_pow_k'] else 'no':>3} {r['p95_latency_ms']:>7} {r['mean_tokens']:>7} "
            f"{r.get('mean_subagent_tokens', 0):>6} "
            f"{r['cost_usd']:>8.4f}"
        )
        for f in r["failing"][:4]:
            print(f"      - {f[:160]}")
        if r["cassette_miss"]:
            for line in r["cassette_miss"].splitlines()[:12]:
                print(f"        {line}")
        for a in r["advisory"][:2]:
            print(f"      · {a[:160]}")
    print("\nby category:")
    for c, s in report["categories"].items():
        print(
            f"  {c:<16} pass^k {s['pass_pow_k']:.0%}  pass rate {s['pass_rate']:.0%}  "
            f"({s['scenarios']} scenarios)"
        )
    print(
        f"\n{o['scenarios']} scenarios × {m['trials']} trials · pass rate {o['pass_rate']:.1%} · "
        f"pass@k {o['pass_at_k']:.1%} · pass^k {o['pass_pow_k']:.1%} · mean {o['mean_tokens']} tokens "
        f"(+{o.get('mean_subagent_tokens', 0)} in sub-agents) · "
        f"${o['cost_usd']:.4f}\nmodel {m['model']} · prompt {m['prompt_version']} · "
        f"tools {m['toolset_version']} "
        f"· mode {m['mode']} · {m['seconds']:.0f}s · commit {m['git_commit']}"
    )
