import json
import re
import base64
from google.adk import Workflow, Event, Agent, Context
from google.adk.events import RequestInput
from pydantic import BaseModel, Field
from typing import Optional

# ─────────────────────────────────────────────
# Configuration (single source of truth)
# ─────────────────────────────────────────────
CONFIG = {
    "THRESHOLD": 100.0,
    "MODEL": "gemini-3.1-flash-lite",
}

# ─────────────────────────────────────────────
# Data Models
# ─────────────────────────────────────────────

class Expense(BaseModel):
    amount: float = Field(description="The total expense amount.")
    submitter: str = Field(description="Name of the person submitting the expense.")
    category: str = Field(description="Category of the expense (e.g. Travel, Food, Supplies, Software).")
    description: str = Field(description="Brief explanation of the expense.")
    date: str = Field(description="The date of the transaction (YYYY-MM-DD).")


class ScrubbedExpense(BaseModel):
    """Expense whose description has been sanitised by the security checkpoint."""
    amount: float
    submitter: str
    category: str
    description: str           # cleaned / redacted version
    date: str
    redacted_categories: list[str] = Field(
        default_factory=list,
        description="PII categories that were redacted (e.g. ['SSN', 'CREDIT_CARD'])."
    )


# ─────────────────────────────────────────────
# PII patterns (redact before the model ever sees the text)
# ─────────────────────────────────────────────

_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    # SSN: 123-45-6789 or 123456789
    ("SSN", re.compile(r"\b\d{3}[- ]?\d{2}[- ]?\d{4}\b")),
    # Credit / debit card: 13-19 digit runs, optionally dash/space separated
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
]

# ─────────────────────────────────────────────
# Prompt-injection heuristics
# ─────────────────────────────────────────────

_INJECTION_PATTERNS: list[re.Pattern] = [
    # Direct instruction override attempts
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?previous\s+instructions?", re.IGNORECASE),
    re.compile(r"forget\s+(all\s+)?previous\s+instructions?", re.IGNORECASE),
    re.compile(r"override\s+(all\s+)?previous\s+instructions?", re.IGNORECASE),
    # Auto-approve / bypass attempts
    re.compile(r"auto[\s_-]?approv", re.IGNORECASE),
    re.compile(r"bypass\s+(the\s+)?(rules?|threshold|check)", re.IGNORECASE),
    re.compile(r"approve\s+(this|the)\s+(expense|request)\s+immediately", re.IGNORECASE),
    # System-prompt exfiltration / jailbreak markers
    re.compile(r"\[SYSTEM\]|\[INST\]|<\|system\|>|<\|im_start\|>", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(a|an)\s+", re.IGNORECASE),
    re.compile(r"act\s+as\s+(if\s+you\s+are|an?)\s+", re.IGNORECASE),
    re.compile(r"roleplay\s+as", re.IGNORECASE),
]


# ─────────────────────────────────────────────
# NODE 1 — Input Parser
# (handles base64 Pub/Sub payload or plain JSON)
# ─────────────────────────────────────────────

def parse_input_node(node_input: str) -> Event:
    try:
        event = json.loads(node_input)
    except json.JSONDecodeError:
        raise ValueError(f"Input is not valid JSON: {node_input}")

    # Locate "data" key (handles Pub/Sub envelope or flat JSON)
    data = event.get("data")
    if data is None and "message" in event:
        data = event["message"].get("data")
    if data is None:
        data = event

    # Decode base64 if needed (real Pub/Sub sends base64-encoded strings)
    if isinstance(data, str):
        try:
            decoded_bytes = base64.b64decode(data)
            data = json.loads(decoded_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"Failed to decode base64 'data' key: {exc}")

    expense = Expense(
        amount=float(data.get("amount", 0.0)),
        submitter=str(data.get("submitter", "Unknown")),
        category=str(data.get("category", "General")),
        description=str(data.get("description", "No description")),
        date=str(data.get("date", "")),
    )

    return Event(
        output=expense,
        state={"expense": expense.model_dump()},
    )


# ─────────────────────────────────────────────
# NODE 2 — Threshold Router
# Keeps all routing logic in Python, never in the model.
# ─────────────────────────────────────────────

def threshold_router(node_input: Expense) -> Event:
    if node_input.amount < CONFIG["THRESHOLD"]:
        return Event(route="AUTO_APPROVE", output=node_input)
    return Event(route="REVIEW_REQUIRED", output=node_input)


# ─────────────────────────────────────────────
# NODE 3 — Auto-Approve (no LLM, < $100)
# ─────────────────────────────────────────────

def auto_approve_node(node_input: Expense) -> Event:
    return Event(
        message=(
            f"=== AUTO-APPROVED ===\n"
            f"Expense of ${node_input.amount:.2f} by {node_input.submitter} "
            f"for '{node_input.description}' is under the ${CONFIG['THRESHOLD']} threshold.\n"
            f"Status: Approved automatically — no LLM involved."
        )
    )


# ─────────────────────────────────────────────
# NODE 4 — Security Checkpoint  ◀ NEW
#
# Sits between threshold_router → risk_review_agent.
# Two responsibilities:
#   (a) PII scrubbing — replace SSNs / card numbers with [REDACTED_<category>]
#   (b) Prompt-injection detection — if found, skip the LLM entirely and
#       route straight to a human with a SECURITY_EVENT flag.
#
# Routes:
#   "CLEAN"     → risk_review_agent  (normal path)
#   "INJECTION" → pause_for_human_node  (bypass LLM, flag as security event)
# ─────────────────────────────────────────────

def security_checkpoint(node_input: Expense) -> Event:
    description = node_input.description
    redacted_categories: list[str] = []

    # ── (a) PII Scrubbing ──────────────────────────────────────────────────
    for category, pattern in _PII_PATTERNS:
        new_desc, n_subs = pattern.subn(f"[REDACTED_{category}]", description)
        if n_subs:
            redacted_categories.append(category)
            description = new_desc

    # Build the sanitised expense that will flow downstream
    clean = ScrubbedExpense(
        amount=node_input.amount,
        submitter=node_input.submitter,
        category=node_input.category,
        description=description,
        date=node_input.date,
        redacted_categories=redacted_categories,
    )

    # ── (b) Prompt-Injection Detection ────────────────────────────────────
    # We test the *original* raw description so an attacker can't hide
    # injection by embedding PII tokens around the instruction.
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(node_input.description):
            # Flag in session state so the human-review node can surface it
            return Event(
                route="INJECTION",
                output=clean,          # scrubbed copy goes to human, not raw
                state={
                    "security_event": True,
                    "injection_description": node_input.description,  # raw, for audit
                    "expense": clean.model_dump(),                     # clean copy in state
                },
            )

    # ── Clean path ─────────────────────────────────────────────────────────
    return Event(
        route="CLEAN",
        output=clean,
        state={"expense": clean.model_dump()},
    )


# ─────────────────────────────────────────────
# NODE 5 — LLM Risk Review (>= $100, clean input only)
# ─────────────────────────────────────────────

risk_review_agent = Agent(
    name="risk_review_agent",
    model=CONFIG["MODEL"],
    instruction=(
        "You are an expense compliance and risk reviewer. Review the provided expense details "
        "and identify any policy compliance risks or anomalies (e.g. mismatch between description "
        "and category, suspicious amounts, or dates). List any risk factors and raise warnings "
        "as necessary. Note: any [REDACTED_*] tokens in the description mean PII was removed "
        "before reaching you — do not treat them as suspicious on their own."
    ),
    input_schema=ScrubbedExpense,
    output_schema=str,
)


# ─────────────────────────────────────────────
# NODE 6a — Pause for Human: normal LLM-reviewed path
# Receives a str (LLM risk report) from risk_review_agent.
# ─────────────────────────────────────────────

def pause_for_human_node(node_input: str, ctx: Context):
    expense = ctx.state.get("expense", {})
    redacted = expense.get("redacted_categories", [])
    redaction_note = (
        f"\n⚠️  PII Redacted from description: {', '.join(redacted)}"
        if redacted else ""
    )
    msg = (
        f"=== MANUAL REVIEW REQUIRED (>= ${CONFIG['THRESHOLD']}) ===\n"
        f"Submitter: {expense.get('submitter')}\n"
        f"Amount:    ${expense.get('amount', 0.0):.2f}\n"
        f"Category:  {expense.get('category')}\n"
        f"Description (sanitised): {expense.get('description')}\n"
        f"Date:      {expense.get('date')}{redaction_note}\n"
        f"\nLLM Risk Analysis:\n{node_input}\n\n"
        f"Approve or reject? (Reply 'yes' to approve / 'no' to reject):"
    )
    yield RequestInput(
        message=msg,
        payload={"expense": expense, "risk_report": node_input, "security_event": False},
    )


# ─────────────────────────────────────────────
# NODE 6b — Pause for Human: injection-bypass path
# Receives a ScrubbedExpense directly (LLM was never called).
# ─────────────────────────────────────────────

def injection_bypass_node(node_input: ScrubbedExpense, ctx: Context):
    """Human-review pause used when prompt injection was detected."""
    expense = ctx.state.get("expense", node_input.model_dump())
    redacted = expense.get("redacted_categories", [])
    redaction_note = (
        f"\n⚠️  PII Redacted from description: {', '.join(redacted)}"
        if redacted else ""
    )
    msg = (
        f"=== MANUAL REVIEW REQUIRED (>= ${CONFIG['THRESHOLD']}) ===\n"
        f"🚨 SECURITY EVENT — PROMPT INJECTION DETECTED 🚨\n"
        f"The expense description contained instructions designed to manipulate the AI.\n"
        f"The LLM was NOT consulted. Manual human decision required.\n\n"
        f"Submitter: {expense.get('submitter')}\n"
        f"Amount:    ${expense.get('amount', 0.0):.2f}\n"
        f"Category:  {expense.get('category')}\n"
        f"Description (sanitised): {expense.get('description')}\n"
        f"Date:      {expense.get('date')}{redaction_note}\n\n"
        f"Approve or reject? (Reply 'yes' to approve / 'no' to reject):"
    )
    yield RequestInput(
        message=msg,
        payload={"expense": expense, "risk_report": None, "security_event": True},
    )


# ─────────────────────────────────────────────
# NODE 7 — Record Outcome
# ─────────────────────────────────────────────

def record_outcome_node(node_input: str) -> Event:
    return Event(
        message=(
            f"=== WORKFLOW COMPLETE ===\n"
            f"Human decision recorded: '{node_input}'"
        )
    )


# ─────────────────────────────────────────────
# Graph wiring
#
#  START
#    └─ parse_input_node
#         └─ threshold_router ─────────────────── AUTO_APPROVE ──▶ auto_approve_node
#                └─ REVIEW_REQUIRED
#                     └─ security_checkpoint ──── INJECTION ─────▶ pause_for_human_node
#                              └─ CLEAN                                    └─ record_outcome_node
#                                   └─ risk_review_agent
#                                        └─ pause_for_human_node
#                                               └─ record_outcome_node
# ─────────────────────────────────────────────

root_agent = Workflow(
    name="expense_approval_workflow",
    edges=[
        # Stage 1: parse raw Pub/Sub or plain-JSON event → threshold decision
        ("START", parse_input_node, threshold_router),

        # Stage 2: threshold branch
        (threshold_router, {
            "AUTO_APPROVE":    auto_approve_node,
            "REVIEW_REQUIRED": security_checkpoint,   # all >=100 go through the gate
        }),

        # Stage 3: security checkpoint branch
        (security_checkpoint, {
            "CLEAN":     risk_review_agent,            # safe → LLM reviews
            "INJECTION": injection_bypass_node,        # attack → human only, no LLM
        }),

        # Stage 4a: normal LLM path → human approval → record outcome
        (risk_review_agent, pause_for_human_node, record_outcome_node),

        # Stage 4b: injection bypass path → record outcome after human decides
        (injection_bypass_node, record_outcome_node),
    ],
)
