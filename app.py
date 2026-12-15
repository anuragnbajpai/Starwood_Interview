"""A per-customer conversation with a rewrite -> classify -> specialist pipeline."""

import json
import re
from collections.abc import Callable

from agents import (create_orchestrator, create_query_agent, create_query_rewriter,
                    create_return_agent)
from agents.schemas import RewrittenQuery, RouteDecision
from model_config import create_model_factory
from tools import JsonRepository, OrderTools, ReturnService, ReturnTools
from tools.repository import normalize_email


class SupportApplication:
    def __init__(self, user_email: str, repository: JsonRepository | None = None,
                 model_factory: Callable | None = None, today: Callable | None = None):
        self.user_email = normalize_email(user_email)
        self.repository = repository or JsonRepository()
        self.return_tools = ReturnTools(ReturnService(self.repository, today), self.user_email)
        factory = model_factory or create_model_factory()
        self.query_rewriter = create_query_rewriter(factory())
        self.orchestrator = create_orchestrator(factory())
        self.return_agent = create_return_agent(factory(), self.return_tools)
        self.query_agent = create_query_agent(factory(), OrderTools(self.repository, self.user_email))
        self.history: list[dict[str, str]] = []
        self.last_route: str | None = None
        self.last_rewritten_query: str | None = None
        self.return_item_choices: list[dict] = []

    def _record(self, message: str, response: str) -> str:
        self.history.extend([{"role": "user", "content": message},
                             {"role": "assistant", "content": response}])
        return response

    def _clear_return_selection(self) -> None:
        self.return_item_choices = []
        self.return_tools.clear_selection()

    def _return_item_menu(self) -> str:
        self._clear_return_selection()
        result = self.return_tools.get_orders(self.user_email)
        if result["status"] == "error":
            return "Could not load your recent purchases. " + result["message"]
        orders = sorted(result["orders"], key=lambda order: str(order.get("order_date") or ""), reverse=True)[:10]
        for order in orders:
            for item in order.get("items", []):
                self.return_item_choices.append({
                    "order_id": order["order_id"], "order_date": order.get("order_date"),
                    "order_status": order.get("status"), "item": item,
                })
        if not self.return_item_choices:
            return "No purchased items were found in your recent orders."
        return self._format_return_item_menu()

    def _format_return_item_menu(self) -> str:
        lines = ["Here are the items from your most recent orders (newest first):", ""]
        for number, selected in enumerate(self.return_item_choices, start=1):
            item = selected["item"]
            lines.append(f"{number}. {item['name']} | Order {selected['order_id']} | "
                         f"Purchased {selected['order_date']} | Quantity {item['quantity']} | "
                         f"Status: {selected['order_status']}")
        return "\n".join([*lines, "", "Which item would you like to return? Enter its item number from this list."])

    def _selected_item_questions(self) -> str:
        selected = self.return_tools.selected_item
        item = selected["item"]
        policy = self.repository.policy(item["item_id"])
        lines = [f"You selected {item['name']} from order {selected['order_id']}.", "",
                 "What is the item's condition: unopened, opened, or defective?"]
        if policy["requires_original_packaging"]:
            lines.append("Do you have the original packaging?")
        if item["quantity"] > 1:
            lines.append(f"How many units would you like to return? You purchased {item['quantity']}.")
        return "\n".join([*lines, "", "Please provide these details to check return eligibility. Type /items to choose another item."])

    @staticmethod
    def _quote_message(quote: dict) -> str:
        packaging = {True: "yes", False: "no", None: "not required"}[quote["has_original_packaging"]]
        return (f"Return quote: {quote['quantity']} x {quote['item_name']} "
                f"({quote['item_id']}, order {quote['order_id']}).\n"
                f"Condition: {quote['item_condition']}. Original packaging: {packaging}.\n"
                f"Purchase subtotal: ${quote['subtotal']}; restocking fee: ${quote['restocking_fee']}; "
                f"return shipping: ${quote['return_shipping_fee']}.\n"
                f"Estimated refund: ${quote['refund_amount']} {quote['currency']}.\n"
                "Do you agree to submit this return? Reply 'yes' or '/confirm' to submit, "
                "or 'no' to cancel.")

    def chat(self, message: str) -> str:
        if not isinstance(message, str) or not message.strip():
            raise ValueError("Enter a nonempty message.")
        command = message.strip().casefold().rstrip(".! ")
        selected_now = False
        if self.return_tools.pending_quote:
            if command in {"yes", "yes please", "yes, please", "confirm", "/confirm", "i agree", "go ahead"}:
                self.last_route = "return_agent"
                result = self.return_tools.confirm_pending()
                if result["status"] in {"submitted", "already_submitted"}:
                    record = result["return_request"]
                    response = (f"Return request {record['return_request_id']} submitted for "
                                f"{record['quantity']} x {record['item_name']} on order {record['order_id']}. "
                                f"Estimated refund: ${record['refund_amount']} {record['currency']}.")
                    self._clear_return_selection()
                else:
                    response = "The return was not submitted. " + json.dumps(result, ensure_ascii=False)
                return self._record(message, response)
            self.return_tools.discard_quote()
            if command in {"no", "no thanks", "cancel", "/cancel"}:
                self._clear_return_selection()
                return self._record(message, "Return cancelled. No request was submitted.")
        if command in {"/items", "choose another item", "return another item", "change item"}:
            self.last_route = "return_agent"
            return self._record(message, self._return_item_menu())
        if ((self.return_item_choices and command in {"no", "no thanks", "cancel", "/cancel"})
                or (self.return_tools.selected_item and command in {"cancel", "/cancel"})):
            self._clear_return_selection()
            return self._record(message, "Return cancelled. No request was submitted.")
        if self.return_item_choices:
            choice = re.fullmatch(r"(?:(?:item(?:\s+number)?|number|option)\s*|#\s*)?([+-]?\d+)", command)
            if choice:
                digits = choice.group(1)
                number = int(digits) if len(digits) < 10 else 0
                if not 1 <= number <= len(self.return_item_choices):
                    return self._record(message, f"Please enter an item number between 1 and {len(self.return_item_choices)}.\n\n"
                                        + self._format_return_item_menu())
                selected = self.return_item_choices[number - 1]
                try:
                    self.return_tools.select_item(selected["order_id"], selected["item"]["item_id"])
                except (ValueError, OSError) as exc:
                    return self._record(message, f"That item could not be selected: {exc}\n\n" + self._return_item_menu())
                self.return_item_choices = []
                selected_now = True
        if command in {"/confirm", "/cancel"}:
            return self._record(message, "There is no pending return quote. Select an item to return first.")

        context = {"session_email": self.user_email,
                   "current_date": str(self.return_tools.service.today()),
                   "conversation_history": self.history, "latest_user_message": message,
                   "selected_return_item": self.return_tools.selected_item}
        try:
            # The application owns the transcript. Each agent gets one explicit copy per turn.
            if selected_now:
                selected = self.return_tools.selected_item
                rewritten = RewrittenQuery(rewritten_query=(
                    f"Return the selected item: {selected['item']['name']} "
                    f"(item ID {selected['item']['item_id']}) from order {selected['order_id']}. "
                    "Use details already provided in the conversation and ask for any missing return information. "
                    "The user's item number selects a list entry; it is not a return quantity."))
                route = RouteDecision(agent="return_agent", reason="Customer selected an item from the return list.")
                self.last_rewritten_query = rewritten.rewritten_query
                self.last_route = route.agent
                return self._record(message, self._selected_item_questions())
            else:
                self.query_rewriter.messages.clear()
                rewritten = self.query_rewriter(json.dumps(context)).structured_output
                if not isinstance(rewritten, RewrittenQuery):
                    raise RuntimeError("query_rewriter did not return a valid rewritten query.")
                self.orchestrator.messages.clear()
                route = self.orchestrator(json.dumps({"rewritten_query": rewritten.rewritten_query})).structured_output
                if not isinstance(route, RouteDecision):
                    raise RuntimeError("orchestrator did not return a valid route.")
            self.last_rewritten_query = rewritten.rewritten_query
            self.last_route = route.agent
            if route.agent == "return_agent" and self.return_tools.selected_item is None:
                return self._record(message, self._return_item_menu())
            if route.agent == "query_agent":
                self._clear_return_selection()
                context["selected_return_item"] = None
            specialist = self.return_agent if route.agent == "return_agent" else self.query_agent
            specialist.messages.clear()
            response = str(specialist(json.dumps({**context, "rewritten_query": rewritten.rewritten_query})))
            if self.return_tools.pending_quote:
                # Always display the exact server-owned terms before accepting a later confirmation.
                response = self._quote_message(self.return_tools.pending_quote)
        except Exception:
            self.return_tools.discard_quote()
            raise
        return self._record(message, response)
