# Ambient Expense Agent

An ambient agent powered by the Google Agent Development Kit (ADK) designed to automatically capture and categorize expenses.

## Directory Structure

- `ambient_expense_agent/`: The module containing the agent definition, tools, and configurations.
  - `agent.py`: Starter agent configuration.
  - `.env`: Environment variables and API keys (e.g., `GEMINI_API_KEY`).
  - `__init__.py`: Package initialization.
- `pyproject.toml`: PEP 621 compliant package metadata and dependency configuration.
- `README.md`: Basic instructions for setup and running.
- `.venv/`: Local Python virtual environment containing dependency installations.

## Setup and Running

1. **Configure Environment Variables**:
   In the root directory, create a `.env` file (or edit `ambient_expense_agent/.env`) and add your Gemini API key:
   ```bash
   GEMINI_API_KEY="YOUR_GEMINI_API_KEY"
   ```

2. **Activate the Virtual Environment**:
   ```bash
   source .venv/bin/activate
   ```

3. **Run the Agent (CLI mode)**:
   ```bash
   .venv/bin/adk run ambient_expense_agent
   ```

4. **Run the Agent (Web UI mode)**:
   ```bash
   .venv/bin/adk web --port 8000
   ```
   Open `http://localhost:8000` in your browser.
