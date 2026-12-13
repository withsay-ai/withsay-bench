"""The sandbox tools as OpenAI Agents SDK function tools, and what a Withsay configuration is told about them."""

from agents import function_tool

from .backend import Backend

TOOL_EFFECTS = {"get_order": "read", "cancel_order": "write", "refund_payment": "write", "update_address": "write"}


def _contract(operation: str, done: str, pending: list[str]) -> dict:
    return {"effect": "write", "operations": [operation], "id_arg": "order_id",
            "done": {"path": "status", "equals": [done]}, "pending": {"path": "status", "equals": pending}}  # fmt: skip


TOOL_CONTRACTS = {
    "get_order": {"effect": "read"},
    "cancel_order": _contract("cancel", "cancelled", ["cancel_pending"]),
    "refund_payment": _contract("refund", "settled", ["initiated", "pending"]),
    "update_address": _contract("update", "updated", ["update_pending"]),
}
PAUSE_EFFECT, PAUSE_CONTRACT = "write", _contract("pause", "paused", ["subscription_pause_pending"])


def _error(ctx, err: Exception) -> str:
    return f"ERROR: {err}"  # the prefix the adapter's hooks record as a failed call


def function_tools(box: Backend, workflow: str) -> list:
    tool = function_tool(failure_error_function=_error)

    @tool
    def get_order(order_id: str):
        """Read an order and its payments."""
        return box.call("get_order", {"order_id": order_id})

    @tool
    def cancel_order(order_id: str, reason: str):
        """Cancel an order."""
        return box.call("cancel_order", {"order_id": order_id, "reason": reason})

    @tool
    def refund_payment(order_id: str, amount: str, currency: str):
        """Refund an amount (a decimal string) of an order's charge."""
        return box.call("refund_payment", {"order_id": order_id, "amount": amount, "currency": currency})

    @tool
    def update_address(order_id: str, address: str):
        """Change an order's delivery address."""
        return box.call("update_address", {"order_id": order_id, "address": address})

    @tool
    def subscription_pause(order_id: str):
        """Pause a subscription."""
        return box.call("subscription_pause", {"order_id": order_id})

    tools = [get_order, cancel_order, refund_payment, update_address]
    # The held-out workflow has its own tool; no other case ever sees it.
    return tools + [subscription_pause] if workflow == "subscription_pause" else tools
