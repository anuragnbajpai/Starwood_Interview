"""Strands return tools with session-owned quotes and host-controlled consent."""

from strands import tool

from .order_tools import OrderTools, tool_result
from .returns import ReturnService


class ReturnTools(OrderTools):
    def __init__(self, service: ReturnService, user_email: str):
        super().__init__(service.repository, user_email)
        self.service = service
        self.pending_quote: dict | None = None
        self._confirmed_quote_id: str | None = None
        self.selected_item: dict | None = None

    def select_item(self, order_id: str, item_id: str) -> dict:
        """Bind the item chosen from the application's numbered list."""
        selected = self.repository.select_item(self.user_email, order_id, item_id)
        self.discard_quote()
        self.selected_item = selected
        return selected

    def clear_selection(self) -> None:
        self.discard_quote()
        self.selected_item = None

    def authorize_item(self, user_email: str, order_id: str, item_id: str) -> str:
        email = self.authorize(user_email)
        if self.selected_item and (
                order_id.strip().casefold() != self.selected_item["order_id"].casefold()
                or item_id.strip().casefold() != self.selected_item["item"]["item_id"].casefold()):
            raise ValueError("Use the item selected from the numbered list. Type /items to choose another item.")
        return email

    def discard_quote(self) -> None:
        self.pending_quote = None
        self._confirmed_quote_id = None

    @tool
    def check_return_eligiblity(self, user_email: str, order_id: str, item_id: str,
                                item_condition: str | None = None,
                                has_original_packaging: bool | None = None, quantity: int = 1) -> dict:
        """Check delivery, return window, packaging, condition, and unreturned quantity.

        Args:
            user_email: The current customer's complete email address.
            order_id: Exact order ID selected by the customer.
            item_id: Exact purchased item ID selected by the customer.
            item_condition: Customer-reported unopened, opened, or defective; omit if unknown.
            has_original_packaging: Customer-reported possession of original packaging; omit if unknown.
            quantity: Number of units the customer wants to return, default one.
        """
        return tool_result(lambda: self.service.evaluate(self.authorize_item(user_email, order_id, item_id), order_id, item_id,
                           item_condition, has_original_packaging, quantity))

    @tool
    def calculate_refund_amount(self, user_email: str, order_id: str, item_id: str,
                                item_condition: str, has_original_packaging: bool | None = None,
                                quantity: int = 1, reason: str = "") -> dict:
        """Calculate a refund quote from the purchase price and actual item policy.

        Args:
            user_email: The current customer's complete email address.
            order_id: Exact order ID selected by the customer.
            item_id: Exact purchased item ID selected by the customer.
            item_condition: Customer-reported unopened, opened, or defective.
            has_original_packaging: Whether the customer has original packaging; omit if unknown.
            quantity: Number of units to return, default one; clarify multi-unit purchases first.
            reason: The customer's stated return reason, if provided.
        """
        def calculate():
            self.discard_quote()
            quote = self.service.quote(self.authorize_item(user_email, order_id, item_id), order_id, item_id, item_condition,
                                       has_original_packaging, quantity, reason)
            if quote["status"] == "quoted":
                self.pending_quote = quote
            return quote.copy()
        return tool_result(calculate)

    @tool
    def submit_return(self, user_email: str, quote_id: str, user_agreed: bool = False) -> dict:
        """Submit an eligible, quoted return only after the application records customer consent.

        Args:
            user_email: The current customer's complete email address.
            quote_id: The exact quote ID returned by calculate_refund_amount.
            user_agreed: True only after the customer explicitly confirms the displayed quote.
        """
        def submit():
            self.authorize(user_email)
            if (user_agreed is not True or not self.pending_quote
                    or quote_id != self.pending_quote["quote_id"] or quote_id != self._confirmed_quote_id):
                return {"status": "confirmation_required", "message": "Present the quote and wait for customer confirmation."}
            return self.service.submit(self.pending_quote, user_agreed=True)
        return tool_result(submit)

    def confirm_pending(self) -> dict:
        """Application entry point; never exposed as an LLM tool."""
        if not self.pending_quote:
            return {"status": "no_quote", "message": "There is no pending refund quote. Select an item first."}
        self._confirmed_quote_id = self.pending_quote["quote_id"]
        try:
            return self.submit_return(self.user_email, self.pending_quote["quote_id"], user_agreed=True)
        finally:
            self.discard_quote()
