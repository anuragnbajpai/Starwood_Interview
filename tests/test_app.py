import json
import unittest

from strands.types.exceptions import EventLoopException

from app import SupportApplication
from scripted_model import ScriptedModel, tool_call
from test_tools import ALICE, PRIYA, DataTestCase


class ApplicationTests(DataTestCase):
    def application(self, *, with_order_turn=False, fail_after_quote=False, user_email=ALICE):
        return_query = "Return one opened wireless charging pad from ORD-1011 with original packaging."
        rewrites = [tool_call("RewrittenQuery", rewritten_query=return_query) for _ in range(2)]
        routes = [tool_call("RouteDecision", agent="return_agent", reason="Return request") for _ in range(2)]
        order_steps = []
        if with_order_turn:
            rewrites.insert(0, tool_call("RewrittenQuery", rewritten_query="List my orders."))
            routes.insert(0, tool_call("RouteDecision", agent="query_agent", reason="Order information"))
            order_steps = [tool_call("get_orders", user_email=ALICE),
                           {"text": "Your orders are ORD-1011 (charging pads) and ORD-1012 (laptop sleeve)."}]
        selected = {"user_email": ALICE, "order_id": "ORD-1011", "item_id": "ITM-513"}
        return_steps = [tool_call("get_item", user_email=ALICE, item_name="charging"),
                        tool_call("check_return_eligiblity", **selected, item_condition="opened",
                                  has_original_packaging=True, quantity=1),
                        tool_call("calculate_refund_amount", **selected, item_condition="opened",
                                  has_original_packaging=True, quantity=1)]
        if not fail_after_quote:
            return_steps.append({"text": "The estimated refund is $34.00. Please confirm."})
        self.models = [ScriptedModel(rewrites), ScriptedModel(routes),
                       ScriptedModel(return_steps), ScriptedModel(order_steps)]
        models = iter(self.models)
        return SupportApplication(user_email, self.repository, lambda: next(models), lambda: self.current_day)

    def test_real_strands_pipeline_history_tools_quote_and_confirmation(self):
        application = self.application(with_order_turn=True)
        self.assertIn("ORD-1011", application.chat("Show my orders"))
        self.assertEqual(application.last_route, "query_agent")
        menu = application.chat("Return one charging pad. It is opened and I have the original packaging.")
        self.assertIn("1. Wireless Charging Pad", menu)
        self.assertIn("Enter its item number", menu)
        self.assertEqual(len(self.models[2].calls), 0)
        questions = application.chat("1")
        self.assertIn("unopened, opened, or defective", questions)
        self.assertIn("original packaging", questions)
        self.assertIn("How many units", questions)
        self.assertEqual(self.models[2].calls, [])
        response = application.chat("One unit, opened, and I have the original packaging.")
        self.assertEqual(application.last_route, "return_agent")
        self.assertIn("Estimated refund: $34.00 USD", response)
        self.assertIn("Do you agree", response)
        self.assertEqual(self.repository.return_requests(), [])
        # The second rewrite receives the first turn's user and assistant messages.
        rewrite_context = json.loads(self.models[0].calls[1][-1]["content"][0]["text"])
        self.assertEqual(len(rewrite_context["conversation_history"]), 2)
        self.assertEqual(rewrite_context["conversation_history"][0]["content"], "Show my orders")
        # The actual SDK tool loop ran all tools without schema or execution errors.
        tool_results = [block["toolResult"] for message in application.return_agent.messages
                        for block in message["content"] if "toolResult" in block]
        self.assertEqual(len(tool_results), 3)
        self.assertTrue(all(result["status"] == "success" for result in tool_results))
        calls_before = sum(len(model.calls) for model in self.models)
        self.assertIn("submitted", application.chat("yes"))
        self.assertEqual(sum(len(model.calls) for model in self.models), calls_before)
        self.assertEqual(len(self.repository.return_requests()), 1)
        self.assertEqual(self.repository.return_requests()[0]["refund_amount"], "34.00")
        self.assertIsNone(application.return_tools.selected_item)
        self.assertIn("no pending", application.chat("/confirm"))
        self.assertEqual(len(self.repository.return_requests()), 1)

    def test_cancellation_never_writes(self):
        application = self.application()
        application.chat("Return one charging pad, opened, with packaging")
        application.chat("1")
        application.chat("One unit, opened, and I have the original packaging.")
        self.assertIn("cancelled", application.chat("no"))
        self.assertIsNone(application.return_tools.pending_quote)
        self.assertEqual(self.repository.return_requests(), [])

    def test_nonconfirmation_message_invalidates_old_quote(self):
        application = self.application()
        application.chat("Return one charging pad, opened, with packaging")
        application.chat("1")
        application.chat("One unit, opened, and I have the original packaging.")
        self.models[0].steps.append(tool_call("RewrittenQuery", rewritten_query="List my orders"))
        self.models[1].steps.append(tool_call("RouteDecision", agent="query_agent", reason="Order question"))
        self.models[3].steps.extend([tool_call("get_orders", user_email=ALICE), {"text": "Here are your orders."}])
        application.chat("Actually, show my orders")
        self.assertIsNone(application.return_tools.pending_quote)
        self.assertIsNone(application.return_tools.selected_item)
        self.assertIn("no pending", application.chat("/confirm"))
        self.assertEqual(self.repository.return_requests(), [])

    def test_failed_agent_call_discards_unshown_quote(self):
        application = self.application(fail_after_quote=True)
        application.chat("Return one charging pad, opened, with packaging")
        application.chat("1")
        history_before_selection = list(application.history)
        with self.assertLogs("strands", level="ERROR"), self.assertRaises(EventLoopException):
            application.chat("One unit, opened, and I have the original packaging.")
        self.assertIsNone(application.return_tools.pending_quote)
        self.assertEqual(application.history, history_before_selection)
        self.assertEqual(self.repository.return_requests(), [])

    def test_recent_item_list_has_names_and_waits_for_number(self):
        application = self.application()
        response = application.chat("I want to return an item")
        self.assertIn("1. Wireless Charging Pad | Order ORD-1011 | Purchased 2026-12-09 | Quantity 2", response)
        self.assertIn("2. Laptop Sleeve 14-inch | Order ORD-1012", response)
        self.assertIn("Enter its item number", response)
        self.assertEqual(self.models[2].calls, [])
        self.assertIsNone(application.return_tools.pending_quote)
        self.assertIsNone(application.return_tools.selected_item)
        self.assertEqual(self.repository.return_requests(), [])

    def test_invalid_number_repeats_list_without_model_call(self):
        application = self.application()
        application.chat("/items")
        for message in ("0", "-1", "3", "item 99", "99999999999999999999"):
            with self.subTest(message=message):
                response = application.chat(message)
                self.assertIn("between 1 and 2", response)
                self.assertIn("1. Wireless Charging Pad", response)
                self.assertIsNone(application.return_tools.selected_item)
        self.assertTrue(all(not model.calls for model in self.models))

    def test_number_maps_to_exact_selected_order_and_item(self):
        application = self.application()
        application.chat("/items")
        response = application.chat("item 2")
        self.assertIn("You selected Laptop Sleeve 14-inch from order ORD-1012", response)
        self.assertEqual(application.return_tools.selected_item["order_id"], "ORD-1012")
        self.assertEqual(application.return_tools.selected_item["item"]["item_id"], "ITM-514")
        self.assertEqual(application.last_route, "return_agent")
        self.assertEqual(application.return_item_choices, [])
        self.assertEqual(self.models[0].calls, [])
        self.assertEqual(self.models[1].calls, [])
        self.assertEqual(self.models[2].calls, [])

    def test_number_mapping_does_not_change_after_list_is_displayed(self):
        application = self.application()
        application.chat("/items")
        # An updated purchase date would change the order if the list were rebuilt.
        self.change_json("order.json", lambda rows: rows[0].update(order_date="2026-09-01"))
        response = application.chat("1")
        self.assertIn("Wireless Charging Pad", response)
        self.assertEqual(application.return_tools.selected_item["item"]["item_id"], "ITM-513")
        self.assertIsNone(application.return_tools.pending_quote)

    def test_each_item_in_same_order_has_a_number_and_other_customers_are_excluded(self):
        application = self.application(user_email=PRIYA)
        response = application.chat("/items")
        self.assertIn("1. Monitor Riser Stand | Order ORD-1015", response)
        self.assertIn("2. Cable Management Tray | Order ORD-1015", response)
        self.assertNotIn("Wireless Charging Pad", response)
        self.assertEqual(len(application.return_item_choices), 2)

    def test_empty_history_reports_no_purchased_items(self):
        application = self.application(user_email="nobody@example.com")
        self.assertIn("No purchased items", application.chat("/items"))
        self.assertEqual(application.return_item_choices, [])
        self.assertEqual(self.repository.return_requests(), [])

    def test_selection_menu_can_be_cancelled_and_reopened(self):
        application = self.application()
        application.chat("/items")
        self.assertIn("cancelled", application.chat("/cancel"))
        self.assertEqual(application.return_item_choices, [])
        self.assertIsNone(application.return_tools.selected_item)
        self.assertIn("1. Wireless Charging Pad", application.chat("/items"))
        self.assertTrue(all(not model.calls for model in self.models))

    def test_only_ten_most_recent_orders_are_listed(self):
        def add_old_orders(rows):
            for month in range(1, 12):
                rows.append({"order_id": f"OLD-{month}", "customer_email": ALICE,
                             "order_date": f"2025-{month:02}-01", "status": "delivered",
                             "items": [{"item_id": f"OLD-ITEM-{month}", "name": f"Older item {month}",
                                        "quantity": 1, "price": 10}]})
        self.change_json("order.json", add_old_orders)
        application = self.application()
        response = application.chat("/items")
        self.assertEqual(len(application.return_item_choices), 10)
        self.assertEqual(application.return_item_choices[0]["order_id"], "ORD-1011")
        self.assertEqual(application.return_item_choices[-1]["order_id"], "OLD-4")
        self.assertNotIn("Order OLD-1 |", response)


if __name__ == "__main__":
    unittest.main()
