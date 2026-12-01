PYTHON ?= python3.11
VENV ?= .venv
PY = $(VENV)/bin/python
PIP_ARGS ?=
WORK ?= .work
FIXTURE ?= $(WORK)/default
PORT ?= 8765
ROWS ?= 24000
SEED ?= 1729

.PHONY: setup test smoke fixture reproduce demo serve
setup:
	$(PYTHON) -c 'import sys; assert sys.version_info[:2] == (3, 11), "Python 3.11 required"'
	$(PYTHON) -m venv "$(VENV)"
	$(PY) -m pip install --no-cache-dir $(PIP_ARGS) -r requirements.lock
	$(PY) -m pip check

test:
	$(PY) -m pytest -q

smoke:
	$(PY) -m agentops fixture --output "$(WORK)/smoke" --tiny
	$(PY) -m agentops baseline --fixture "$(WORK)/smoke" --metric revenue

fixture:
	$(PY) -m agentops fixture --output "$(FIXTURE)" --rows "$(ROWS)" --seed "$(SEED)"

reproduce: fixture
	$(PY) -m agentops evaluate --fixture "$(FIXTURE)" --output "$(WORK)/evaluation"

demo: fixture
	$(PY) -m agentops demo --fixture "$(FIXTURE)" --audit "$(WORK)/demo.sqlite3"

serve: fixture
	$(PY) -m agentops serve --fixture "$(FIXTURE)" --audit "$(WORK)/dashboard.sqlite3" --port "$(PORT)"

.PHONY: acceptance
acceptance:
	$(PYTHON) scripts/acceptance.py --workspace "$(WORK)/acceptance" --python "$(PYTHON)" $(if $(WHEELHOUSE),--wheelhouse "$(WHEELHOUSE)")
