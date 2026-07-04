# ─────────────────────────────────────────────────────────────────────────────
# Ambient Expense Agent — Makefile
#
# Prerequisites: Python 3.10+, make
# All commands run inside .venv so no global installs are needed.
#
# Targets:
#   make install     — create .venv and install all dependencies
#   make playground  — start the ADK Web UI (blocking; open a second terminal
#                      or run 'make playground &' to background it)
#   make run QUERY='…' — send a one-shot query to the agent via adk run
#   make clean       — remove .venv and generated artefacts
# ─────────────────────────────────────────────────────────────────────────────

PYTHON      ?= python3
VENV        := .venv
PIP         := $(VENV)/bin/pip
ADK         := $(VENV)/bin/adk
DOTENV_FILE := .env

# The playground command points at the project root so ADK can discover
# expense_agent/ (and ambient_expense_agent/) as sub-agent directories.
AGENTS_DIR   := .
PLAYGROUND_PORT := 8000
LOG_FILE     := .adk_playground.log
PID_FILE     := .adk_playground.pid

# ── Default ───────────────────────────────────────────────────────────────────
.PHONY: help
help:
	@echo ""
	@echo "  make install       — create .venv and install dependencies"
	@echo "  make playground    — launch the ADK Web UI at http://localhost:$(PLAYGROUND_PORT)"
	@echo "  make playground-bg — launch playground in the background (logs → $(LOG_FILE))"
	@echo "  make stop          — stop the background playground server"
	@echo "  make run QUERY='…' — send a one-shot expense JSON payload via adk run"
	@echo "  make clean         — remove .venv and generated files"
	@echo ""

# ── Install ───────────────────────────────────────────────────────────────────
.PHONY: install
install: $(VENV)/bin/activate

$(VENV)/bin/activate: pyproject.toml
	@echo "→ Creating virtual environment in $(VENV)/ ..."
	$(PYTHON) -m venv $(VENV)
	@echo "→ Upgrading pip ..."
	$(PIP) install --quiet --upgrade pip
	@echo "→ Installing project dependencies (ADK 2.0) ..."
	$(PIP) install --quiet -e ".[dev]"
	@echo "✓ Done. Activate with: source $(VENV)/bin/activate"
	@touch $(VENV)/bin/activate

# ── Playground (foreground) ───────────────────────────────────────────────────
.PHONY: playground
playground: $(VENV)/bin/activate
	@echo "→ Starting ADK Web UI at http://localhost:$(PLAYGROUND_PORT) ..."
	@echo "   Press Ctrl-C to stop."
	@echo "   Select 'expense_agent' from the top-left dropdown."
	@set -a && [ -f $(DOTENV_FILE) ] && . ./$(DOTENV_FILE); set +a && \
	  $(ADK) web \
	    --port $(PLAYGROUND_PORT) \
	    --reload_agents \
	    $(AGENTS_DIR)

# ── Playground (background, logs to file) ────────────────────────────────────
.PHONY: playground-bg
playground-bg: $(VENV)/bin/activate
	@echo "→ Launching ADK playground in the background ..."
	@echo "   Logs: tail -f $(LOG_FILE)"
	@set -a && [ -f $(DOTENV_FILE) ] && . ./$(DOTENV_FILE); set +a && \
	  nohup $(ADK) web \
	    --port $(PLAYGROUND_PORT) \
	    --reload_agents \
	    $(AGENTS_DIR) \
	  > $(LOG_FILE) 2>&1 & echo $$! > $(PID_FILE)
	@sleep 2
	@echo "✓ Playground running (PID $$(cat $(PID_FILE)))"
	@echo "  Open: http://localhost:$(PLAYGROUND_PORT)"
	@echo "  Stop: make stop"

# ── Stop background playground ────────────────────────────────────────────────
.PHONY: stop
stop:
	@if [ -f $(PID_FILE) ]; then \
	  PID=$$(cat $(PID_FILE)); \
	  echo "→ Stopping playground (PID $$PID) ..."; \
	  kill $$PID 2>/dev/null && rm -f $(PID_FILE) && echo "✓ Stopped."; \
	else \
	  echo "No $(PID_FILE) found — playground may not be running."; \
	fi

# ── One-shot run ──────────────────────────────────────────────────────────────
# Usage:
#   make run QUERY='{"data": {"amount": 150.0, "submitter": "alice@company.com", ...}}'
QUERY ?= {"data": {"amount": 45.0, "submitter": "demo", "category": "Food", "description": "Test lunch", "date": "2026-06-30"}}

.PHONY: run
run: $(VENV)/bin/activate
	@set -a && [ -f $(DOTENV_FILE) ] && . ./$(DOTENV_FILE); set +a && \
	  $(ADK) run expense_agent '$(QUERY)'

# ── Logs ──────────────────────────────────────────────────────────────────────
.PHONY: logs
logs:
	@tail -f $(LOG_FILE)

# ── Clean ─────────────────────────────────────────────────────────────────────
.PHONY: clean
clean:
	@echo "→ Removing $(VENV)/ ..."
	rm -rf $(VENV)
	@echo "→ Removing generated files ..."
	rm -f $(LOG_FILE) $(PID_FILE)
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name "*.egg-info"  -exec rm -rf {} + 2>/dev/null || true
	@echo "✓ Clean."
