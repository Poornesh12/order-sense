# Convenience targets. Everything runs inside the docker compose services.
.PHONY: test lint eval-dry eval-ci eval-record eval-baseline eval-compare

test:
	docker compose exec backend pytest -q
	docker compose exec frontend npm test

lint:
	docker compose exec backend ruff check . && docker compose exec backend ruff format --check .
	docker compose exec frontend npm run lint

# Harness self-check: scripted model, fake embeddings, no key.
eval-dry:
	docker compose exec backend python -m evals --dry-run

# What CI runs: the whole suite against recorded cassettes, one trial, no API key or cost.
# Fails on a gate scenario that doesn't pass, or on a CASSETTE_MISS (re-record after prompt/tool changes).
eval-ci:
	docker compose exec -e EVAL_MODE=replay backend python -m evals --trials 1 --concurrency 4

# Re-record every cassette with the real model (costs quota; see CLAUDE.md for the free-tier caps).
eval-record:
	docker compose exec -e RUN_LIVE_EVALS=1 -e EVAL_MODE=record backend python -m evals --trials 1

# Live run with 5 trials, saved as the new baseline.
eval-baseline:
	docker compose exec -e RUN_LIVE_EVALS=1 backend python -m evals --trials 5 \
		--save-baseline evals/baselines/main.json

# Live run compared with the baseline: exits 1 if a gate scenario fails or the pass rate drops > 5 points.
eval-compare:
	docker compose exec -e RUN_LIVE_EVALS=1 backend python -m evals --trials 5 --baseline evals/baselines/main.json
