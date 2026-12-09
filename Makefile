UV := uv
PYTHON := 3.14.7t
RUN := $(UV) run --locked --python $(PYTHON)
BFF_RULES_COMMAND := $(RUN) python .agents/python_bff_harness/guardrails/guardrail_runner.py app

.PHONY: sync runtime bff-rules harness-gate precommit hooks format lint typecheck guards test run check container-config ci

sync:
	$(UV) sync --locked --python $(PYTHON)

runtime:
	$(RUN) python -c "import sys; assert sys.version_info[:3] == (3, 14, 7) and not sys._is_gil_enabled()"

bff-rules:
	$(BFF_RULES_COMMAND)

harness-gate:
	$(RUN) python hooks/verify_harness.py
	$(BFF_RULES_COMMAND)
	$(RUN) python -m pytest tests/harness -q

hooks:
	$(RUN) pre-commit install

format:
	$(RUN) ruff format app tests hooks

lint:
	$(RUN) ruff format --check app tests hooks
	$(RUN) ruff check app tests hooks

typecheck:
	$(RUN) pyrefly check

guards: bff-rules

test:
	$(RUN) python -m pytest tests -q

run: runtime
	$(RUN) uvicorn app.bootstrap:create_app --factory --host 127.0.0.1 --port 7979 --loop asyncio --http h11 --workers 1 --limit-concurrency 100 --timeout-graceful-shutdown 10 --no-proxy-headers

ci:
	$(MAKE) runtime
	$(MAKE) lint
	$(MAKE) typecheck
	$(RUN) python -m pytest tests -q --ignore=tests/harness

precommit:
	$(RUN) pre-commit run --all-files --hook-stage pre-commit

check: ci harness-gate

container-config:
	docker compose config --quiet
	docker build --check .
