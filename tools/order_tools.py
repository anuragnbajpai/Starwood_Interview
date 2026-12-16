"""Read-only Strands tools, bound to a single customer's session."""

from collections.abc import Callable

from filelock import Timeout
from strands import tool

from .repository import JsonRepository, normalize_email


def tool_result(action: Callable[[], dict]) -> dict:
    try:
        return action()
    except (ValueError, OSError, Timeout) as exc:
        return {"status": "error", "message": str(exc)}


class OrderTools:
    def __init__(self, repository: JsonRepository, user_email: str):
        self.repository = repository
        self.user_email = normalize_email(user_email)
        self.item_choices: list[dict] = []

    def authorize(self, user_email: str) -> str:
        if normalize_email(user_email) != self.user_email:
            raise ValueError("The email must match the current customer's session.")
        return self.user_email

    @tool
    def get_orders(self, user_email: str) -> dict:
        """List this customer's orders and stable numbered items from the 10 newest orders.

        Args:
            user_email: The current customer's complete email address.
        """
        def lookup():
            orders = self.repository.orders(self.authorize(user_email))
            if not self.item_choices:
                recent = sorted(orders, key=lambda order: order.get("order_date") or "", reverse=True)[:10]
                for order in recent:
                    for item in order.get("items", []):
                        self.item_choices.append({
                            "item_number": len(self.item_choices) + 1, "order_id": order["order_id"],
                            "order_date": order.get("order_date"), "order_status": order.get("status"),
                            "item": item,
                        })
            return {"status": "success", "orders": orders, "recent_items": self.item_choices}
        return tool_result(lookup)

    @tool
    def get_item(self, user_email: str, order_id: str | None = None,
                 item_name: str | None = None, item_id: str | None = None) -> dict:
        """Find purchased items by order ID, partial item name, or exact item ID.

        Args:
            user_email: The current customer's complete email address.
            order_id: Optional exact order ID; an order can contain multiple items.
            item_name: Optional case-insensitive part of the purchased item's name.
            item_id: Optional exact item ID to disambiguate an item.
        """
        def lookup():
            matches = self.repository.find_items(self.authorize(user_email), order_id, item_name, item_id)
            return {"status": "not_found" if not matches else "ambiguous" if len(matches) > 1 else "success",
                    "matches": matches,
                    "message": "Ask the customer to choose an order and item when multiple items match."}
        return tool_result(lookup)
