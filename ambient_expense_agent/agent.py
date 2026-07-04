from google.adk import Workflow, Event, Agent
from google.adk.events import RequestInput
from pydantic import BaseModel, Field

class ExpenseDetail(BaseModel):
    merchant: str = Field(description="The name of the merchant or store.")
    amount: float = Field(description="The expense amount in USD as a float.")
    category: str = Field(description="The expense category (e.g. Food, Travel, Software, Supplies, Utilities).")

# Node 1: AI parser
parse_expense_agent = Agent(
    name="parse_expense_agent",
    model="gemini-3.5-flash",
    instruction=(
        "Extract the merchant name, the exact expense amount as a floating point number (do not include the dollar sign), "
        "and the category from the expense description. "
        "For category, choose the most appropriate one from: Food, Travel, Software, Supplies, Utilities."
    ),
    output_schema=ExpenseDetail,
)

# Node 2: Human in the loop step
def confirm_expense_step(node_input: ExpenseDetail):
    msg = (
        f"Please confirm or adjust the extracted expense details:\n"
        f"  - Merchant: {node_input.merchant}\n"
        f"  - Amount: ${node_input.amount:.2f}\n"
        f"  - Category: {node_input.category}\n\n"
        f"Does this look correct? Reply 'yes' or specify corrections."
    )
    yield RequestInput(
        message=msg,
        payload=node_input.model_dump(),
    )

# Node 3: Save expense
def save_expense_step(node_input: str):
    return Event(
        message=f"Expense confirmed and successfully saved. Human feedback received: '{node_input}'"
    )

# Define the graph workflow
root_agent = Workflow(
    name="ambient_expense_agent",
    edges=[
        ("START", parse_expense_agent, confirm_expense_step, save_expense_step)
    ]
)
