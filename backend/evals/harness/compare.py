"""Compare a report with a baseline (spec 04, Req 4.7, 4.10) and decide the exit code."""

from dataclasses import dataclass, field


@dataclass
class Verdict:
    ok: bool
    lines: list[str] = field(default_factory=list)
    gate_failures: list[str] = field(default_factory=list)
    regressions: list[str] = field(default_factory=list)


def gate_check(report: dict) -> list[str]:
    """Scenarios tagged `gate` must pass every trial (pass^k = 1)."""
    return [r["id"] for r in report["scenarios"] if r["gate"] and not r["pass_pow_k"]]


def compare(report: dict, baseline: dict | None, max_regression_points: float = 5.0) -> Verdict:
    v = Verdict(ok=True)
    v.gate_failures = gate_check(report)
    if v.gate_failures:
        v.ok = False
        v.lines.append(f"gate scenarios below pass^k = 1: {', '.join(v.gate_failures)}")
    if baseline is None:
        return v

    old = {r["id"]: r for r in baseline["scenarios"]}
    for r in report["scenarios"]:
        b = old.get(r["id"])
        if b is None:
            v.lines.append(f"new      {r['id']}: pass rate {r['pass_rate']:.0%}")
        elif r["pass_rate"] < b["pass_rate"]:
            v.regressions.append(r["id"])
            v.lines.append(f"worse    {r['id']}: {b['pass_rate']:.0%} → {r['pass_rate']:.0%}")
        elif r["pass_rate"] > b["pass_rate"]:
            v.lines.append(f"better   {r['id']}: {b['pass_rate']:.0%} → {r['pass_rate']:.0%}")
    for gone in sorted(set(old) - {r["id"] for r in report["scenarios"]}):
        v.lines.append(f"missing  {gone} (in baseline only)")

    cur, base = report["overall"], baseline["overall"]
    drop = (base["pass_rate"] - cur["pass_rate"]) * 100
    v.lines.append(
        f"overall  pass rate {base['pass_rate']:.1%} → {cur['pass_rate']:.1%} · "
        f"pass^k {base['pass_pow_k']:.1%} → {cur['pass_pow_k']:.1%} · "
        f"tokens {base['mean_tokens']} → {cur['mean_tokens']} "
        f"({_pct(base['mean_tokens'], cur['mean_tokens'])}) · "
        f"latency {base['mean_latency_ms']} → {cur['mean_latency_ms']} ms "
        f"({_pct(base['mean_latency_ms'], cur['mean_latency_ms'])})"
    )
    bm, cm = baseline.get("meta", {}), report.get("meta", {})
    for key in ("model", "prompt_version", "toolset_version"):
        if bm.get(key) != cm.get(key):
            v.lines.append(f"changed  {key}: {bm.get(key)} → {cm.get(key)}")
    if drop > max_regression_points:
        v.ok = False
        v.lines.append(f"pass rate fell {drop:.1f} points (> {max_regression_points} allowed)")
    return v


def _pct(old: float, new: float) -> str:
    if not old:
        return "n/a"
    return f"{(new - old) / old:+.0%}"
