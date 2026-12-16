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
        self.last_submission: dict | None = None
        self._quote_was_displayed = False

    @property
    def quote_was_displayed(self) -> bool:
        return self._quote_was_displayed

    def begin_turn(self, user_message: str) -> None:
        """Only a later, explicit user confirmation can authorize an existing quote."""
        confirmation = user_message.strip().casefold().rstrip(".! ")
        if (self.pending_quote and self._quote_was_displayed and confirmation in {
                "yes", "yes please", "yes, please", "confirm", "/confirm", "i agree", "go ahead"}):
            self._confirmed_quote_id = self.pending_quote["quote_id"]
        else:
            self.discard_quote()
        self._quote_was_displayed = False

    def mark_quote_displayed(self, response: str) -> None:
        """A hidden or incomplete quote cannot be approved on the next turn."""
        quote = self.pending_quote
        if quote:
            self._quote_was_displayed = all(str(quote[key]).casefold() in response.casefold()
                                            for key in ("item_name", "order_id", "refund_amount"))
            if not self._quote_was_displayed:
                self.discard_quote()

    def select_item(self, order_id: str, item_id: str) -> dict:
        """Validate ownership and bind the selected purchase IDs."""
        selected = self.repository.select_item(self.user_email, order_id, item_id)
        self.discard_quote()
        self.selected_item = selected
        return selected

    def clear_selection(self) -> None:
        self.discard_quote()
        self.selected_item = None
        self.item_choices = []

    @tool
    def select_return_item(self, user_email: str, item_number: int) -> dict:
        """Select the item number from the most recently supplied return-item list.

        Args:
            user_email: The current customer's email address.
            item_number: The customer's chosen item number from get_orders.recent_items.
        """
        def select():
            self.authorize(user_email)
            if type(item_number) is not int or not 1 <= item_number <= len(self.item_choices):
                return {"status": "invalid_selection", "recent_items": self.item_choices,
                        "message": "Ask for a valid item number from the displayed list."}
            choice = self.item_choices[item_number - 1]
            selected = self.select_item(choice["order_id"], choice["item"]["item_id"])
            return {"status": "selected", **selected, "policy": self.repository.policy(choice["item"]["item_id"])}
        return tool_result(select)

    @tool
    def cancel_return(self, user_email: str) -> dict:
        """Discard the pending return and selection without changing any business files.

        Args:
            user_email: The current customer's email address.
        """
        def cancel():
            self.authorize(user_email)
            self.clear_selection()
            return {"status": "cancelled", "message": "No return request was submitted."}
        return tool_result(cancel)

    def authorize_item(self, user_email: str, order_id: str, item_id: str) -> str:
        email = self.authorize(user_email)
        if self.selected_item and (
                order_id.strip().casefold() != self.selected_item["order_id"].casefold()
                or item_id.strip().casefold() != self.selected_item["item"]["item_id"].casefold()):
            raise ValueError("Use the item selected from the numbered list.")
        return email

    def discard_quote(self) -> None:
        self.pending_quote = None
        self._confirmed_quote_id = None
        self._quote_was_displayed = False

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
        def check():
            email = self.authorize_item(user_email, order_id, item_id)
            return self.service.evaluate(email, order_id, item_id, item_condition, has_original_packaging, quantity)
        return tool_result(check)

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
            email = self.authorize_item(user_email, order_id, item_id)
            quote = self.service.quote(email, order_id, item_id, item_condition, has_original_packaging, quantity, reason)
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
            result = self.service.submit(self.pending_quote, user_agreed=True)
            if result["status"] in {"submitted", "already_submitted"}:
                self.last_submission = result["return_request"]
                self.clear_selection()
            return result
        return tool_result(submit)
