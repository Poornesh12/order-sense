"""python -m evals — run the eval suite (spec 04).

    python -m evals [ID_REGEX] [--trials 3] [--concurrency 4] [--mode live|record|replay]
                    [--baseline baselines/main.json] [--max-regression 5] [--save-baseline PATH]
    python -m evals --dry-run            # harness self-check: scripted model, fake embeddings, no key
    python -m evals calibrate [RUBRIC]   # judge agreement with the human labels in judge_calibration/
    python -m evals --list               # scenarios and their categories

Mode also comes from EVAL_MODE. `live` and `record` call the real model and need RUN_LIVE_EVALS=1.
`replay` serves recorded cassettes (no key, no cost): what CI runs.

Exit codes: 0 ok · 1 a `gate` scenario below pass^k = 1, or the pass rate fell more than
--max-regression points below the baseline · 2 configuration problem · 3 model quota exhausted."""

import argparse
import asyncio
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parents[1]
NY = ZoneInfo("America/New_York")


def _eval_base_url() -> str:
    if os.environ.get("EVAL_DATABASE_URL"):
        return os.environ["EVAL_DATABASE_URL"]
    return re.sub(r"/[^/]+$", "/ordersense_eval", os.environ["DATABASE_URL"])


def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m evals", description=__doc__.split("\n\n")[0])
    p.add_argument("pattern", nargs="?", help="only scenarios whose id matches this regex (or `calibrate`)")
    p.add_argument("rubric", nargs="?", help=argparse.SUPPRESS)
    p.add_argument("--trials", type=int, default=3)
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument(
        "--mode", choices=["live", "record", "replay"], default=os.environ.get("EVAL_MODE", "live")
    )
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--baseline", type=Path)
    p.add_argument("--max-regression", type=float, default=5.0, help="allowed pass-rate drop, in points")
    p.add_argument("--save-baseline", type=Path, help="also write the report here (e.g. baselines/main.json)")
    p.add_argument("--rebuild-template", action="store_true", help="re-seed the template database")
    p.add_argument("--list", action="store_true")
    return p.parse_args(argv)


async def main(argv: list[str]) -> int:
    args = parse(argv)
    if args.pattern == "calibrate":
        return await calibrate(args.rubric)

    from evals.harness.scenario import load_scenarios

    scenarios = load_scenarios(args.pattern)
    if args.list:
        for s in scenarios:
            print(f"{s.id:<46} {s.category:<15} {' '.join(s.tags)}")
        print(f"{len(scenarios)} scenarios")
        return 0
    if not scenarios:
        print("No scenarios match.")
        return 2
    mode = "dry-run" if args.dry_run else args.mode
    if mode in ("live", "record") and os.environ.get("RUN_LIVE_EVALS") != "1":
        print("Live and record modes call the real model and cost money. Set RUN_LIVE_EVALS=1 to run them.")
        return 2
    trials = 1 if mode == "dry-run" else args.trials

    os.environ["DATABASE_URL"] = _eval_base_url()
    from app.agent.prompts import PROMPT_VERSION
    from app.agent.providers import create_llm, get_embedder, resolve_llm
    from app.agent.tools import TOOLSET_VERSION
    from app.core.logging import setup_logging
    from app.core.time import today
    from evals.harness import compare as cmp
    from evals.harness.isolation import Databases, default_clock
    from evals.harness.report import Meta, build_report, print_report
    from evals.harness.trials import QuotaExhausted, RunConfig, run_trial

    setup_logging("WARNING", json=False)
    llm = judge_llm = None
    if mode in ("live", "record"):
        config = resolve_llm()
        if not config.configured:
            print(f"LLM provider {config.provider!r} needs {config.missing}.")
            return 2
        llm = create_llm(config)
        judge_llm = _judge_client() or llm
    if mode == "dry-run":
        from app.agent.providers.fakes import FakeEmbeddingClient

        embedder = FakeEmbeddingClient()
    elif mode == "replay":
        # Replay must reproduce the recorded tool results, so it uses the same embedding model the cassettes
        # were recorded with; local embeddings need no key.
        embedder = get_embedder()
    else:
        embedder = get_embedder()
    if embedder is None:
        print("No embedding client is configured (EMBEDDING_PROVIDER).")
        return 2

    clock_now = default_clock(today())
    dbs = Databases(os.environ["DATABASE_URL"])
    started = time.perf_counter()
    try:
        print("Preparing the template database…", end=" ", flush=True)
        built = await dbs.ensure_template(embedder, clock_now, rebuild=args.rebuild_template)
        print("built" if built else "up to date")
        cfg = RunConfig(mode, llm, judge_llm, embedder, clock_now)
        model = llm.model if llm is not None else ("dry-run" if mode == "dry-run" else _recorded_model())
        print(
            f"Running {len(scenarios)} scenarios × {trials} trials ({mode}, model {model}, "
            f"concurrency {args.concurrency}), clock {clock_now:%a %d %b %H:%M %Z}\n"
        )
        semaphore = asyncio.Semaphore(args.concurrency)
        stop = asyncio.Event()

        async def one(s, t):
            async with semaphore:
                if stop.is_set():
                    return None
                try:
                    outcome = await run_trial(dbs, cfg, s, t)
                except QuotaExhausted as exc:
                    stop.set()
                    print(f"ASSISTANT_QUOTA_EXHAUSTED: {exc}")
                    return None
                print(f"{'PASS' if outcome.passed else 'FAIL'}  {s.id} #{t}", flush=True)
                return outcome

        results = await asyncio.gather(*(one(s, t) for s in scenarios for t in range(trials)))
        if stop.is_set():
            print("The model's quota ran out; the run was stopped. Try again when it resets.")
            return 3
    finally:
        await dbs.close()

    outcomes = [o for o in results if o is not None]
    meta = Meta(
        mode=mode,
        trials=trials,
        model=model,
        judge_model=getattr(judge_llm, "model", None),
        embedding_model=embedder.model,
        prompt_version=PROMPT_VERSION,
        toolset_version=TOOLSET_VERSION,
        clock=clock_now.isoformat(),
        started_at=datetime.now(NY).isoformat(timespec="seconds"),
        seconds=round(time.perf_counter() - started, 1),
    )
    report = build_report(meta, scenarios, outcomes)
    print_report(report)
    out = HERE / "results" / f"{datetime.now(NY):%Y%m%d-%H%M%S}-{mode}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str))
    print(f"Saved {out.relative_to(HERE.parent)}")
    if args.save_baseline:
        args.save_baseline.parent.mkdir(parents=True, exist_ok=True)
        args.save_baseline.write_text(json.dumps(report, indent=2, default=str))
        print(f"Saved baseline {args.save_baseline}")
    if mode == "dry-run":
        print("Dry run: the harness works end to end; pass/fail is meaningless with a scripted model.")
        return 0

    baseline = json.loads(args.baseline.read_text()) if args.baseline else None
    verdict = cmp.compare(report, baseline, args.max_regression)
    if verdict.lines:
        print("\n" + "\n".join(verdict.lines))
    return 0 if verdict.ok else 1


def _judge_client():
    """EVAL_JUDGE_PROVIDER / EVAL_JUDGE_MODEL pick a different judge model (default: the agent's model)."""
    provider, model = os.environ.get("EVAL_JUDGE_PROVIDER"), os.environ.get("EVAL_JUDGE_MODEL")
    if not provider and not model:
        return None
    from app.agent.providers import create_llm, resolve_llm
    from app.core.config import get_settings

    update = {k: v for k, v in {"llm_provider": provider, "llm_model": model}.items() if v}
    return create_llm(resolve_llm(get_settings().model_copy(update=update)))


def _recorded_model() -> str:
    from evals.harness.cassette import CASSETTES_DIR

    for f in sorted(CASSETTES_DIR.rglob("*.jsonl")):
        line = f.read_text().split("\n", 1)[0]
        if line.strip():
            return json.loads(line)["request"]["model"]
    return "cassette"


async def calibrate(rubric: str | None) -> int:
    if os.environ.get("RUN_LIVE_EVALS") != "1":
        print("Calibration calls the judge model. Set RUN_LIVE_EVALS=1 to run it.")
        return 2
    from app.agent.providers import create_llm, resolve_llm
    from app.core.logging import setup_logging
    from evals.harness.graders.judge import MIN_AGREEMENT
    from evals.harness.graders.judge import calibrate as run

    setup_logging("WARNING", json=False)
    judge_llm = _judge_client() or create_llm(resolve_llm())
    results = await run(judge_llm, rubric)
    if not results:
        print("No labelled replies found in judge_calibration/.")
        return 2
    for name, r in results.items():
        status = "gating" if r["gating"] else f"advisory only (needs ≥ {MIN_AGREEMENT:.0%} on ≥ 20 labels)"
        print(f"{name}: agreement {r['agreement']:.0%} on {r['n']} labels with {r['judge_model']} → {status}")
        for k, c in r["confusion"].items():
            print(f"    {k:<28} {c}")
        for d in r["disagreements"]:
            print(f"    ✗ {d['id']}: human {d['label']}, judge {d['score']}/5 — {d['reason'][:120]}")
    return 0
