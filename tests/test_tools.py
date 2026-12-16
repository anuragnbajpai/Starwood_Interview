import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from tools import JsonRepository, OrderTools, ReturnService, ReturnTools


DATA = Path(__file__).resolve().parents[1] / "data"
ALICE = "alice.chen@example.com"
PRIYA = "priya.patel@example.com"


class DataTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        for name in ("order.json", "product_return_policy.json"):
            shutil.copyfile(DATA / name, self.path / name)
        self.repository = JsonRepository(self.path)
        self.current_day = date(2026, 12, 14)
        self.service = ReturnService(self.repository, lambda: self.current_day)
        self.orders = OrderTools(self.repository, ALICE)
        self.returns = ReturnTools(self.service, ALICE)

    def change_json(self, name, change):
        path = self.path / name
        rows = json.loads(path.read_text(encoding="utf-8"))
        change(rows)
        path.write_text(json.dumps(rows), encoding="utf-8")

    def quote(self, **changes):
        args = {"user_email": ALICE, "order_id": "ORD-1011", "item_id": "ITM-513",
                "item_condition": "opened", "has_original_packaging": True, "quantity": 1}
        return self.service.quote(**{**args, **changes})

    def add_order(self, item_id, condition_policy_name="Test Item"):
        policy = self.repository.policy(item_id)
        self.change_json("order.json", lambda rows: rows.append({
            "order_id": "ORD-TEST", "customer_email": ALICE, "customer_name": "Alice Chen",
            "order_date": "2026-12-01", "delivery_date": "2026-12-10", "status": "delivered",
            "items": [{"item_id": item_id, "name": condition_policy_name,
                       "price": policy["unit_price"], "quantity": 1}]}))


class LookupTests(DataTestCase):
    def test_orders_use_email_and_isolate_sessions(self):
        alice = self.orders.get_orders(" ALICE.CHEN@EXAMPLE.COM ")
        self.assertEqual({o["order_id"] for o in alice["orders"]}, {"ORD-1011", "ORD-1012"})
        david = OrderTools(self.repository, "dkim88@example.com")
        self.assertEqual([o["order_id"] for o in david.get_orders("dkim88@example.com")["orders"]], ["ORD-1019"])
        self.assertEqual(self.orders.get_orders("dkim88@example.com")["status"], "error")
        self.assertEqual(len(self.orders.get_orders(ALICE)["orders"]), 2)

    def test_partial_name_and_exact_order_filters(self):
        result = self.orders.get_item(ALICE, item_name="CHARGING")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["matches"][0]["item"]["item_id"], "ITM-513")
        self.assertEqual(self.orders.get_item(ALICE, "ORD-1012", "charging")["status"], "not_found")
        self.assertEqual(self.orders.get_item(ALICE, item_name="unknown")["matches"], [])
        self.assertEqual(self.orders.get_item(ALICE, order_id="ORD-1020")["status"], "not_found")

    def test_multiple_items_require_disambiguation(self):
        tools = OrderTools(self.repository, PRIYA)
        result = tools.get_item(PRIYA, order_id="ORD-1015")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(len(result["matches"]), 2)
        self.assertEqual(tools.get_item(PRIYA, "ORD-1015", item_id="ITM-518")["status"], "success")

    def test_plural_filename_fallback(self):
        (self.path / "order.json").rename(self.path / "orders.json")
        self.assertEqual(len(self.repository.orders(ALICE)), 2)


class EligibilityTests(DataTestCase):
    def test_missing_condition_and_packaging_are_requested(self):
        result = self.returns.check_return_eligiblity(ALICE, "ORD-1011", "ITM-513")
        self.assertEqual(result["status"], "needs_information")
        self.assertEqual(set(result["missing_fields"]), {"item_condition", "has_original_packaging"})
        self.assertFalse(result["eligible"])

    def test_expired_refunded_and_undelivered_items_are_rejected(self):
        cases = [(ALICE, "ORD-1012", "ITM-514"),
                 ("jtaylor@example.com", "ORD-1017", "ITM-520"),
                 ("jtaylor@example.com", "ORD-1018", "ITM-521")]
        for email, order_id, item_id in cases:
            with self.subTest(order_id=order_id):
                result = self.service.evaluate(email, order_id, item_id, "unopened", True)
                self.assertFalse(result["eligible"])
                self.assertTrue(result["reasons"])

    def test_delivery_window_boundary_is_inclusive(self):
        self.current_day = date(2027, 1, 10)  # Exactly 30 days after Dec 11.
        self.assertEqual(self.quote()["status"], "quoted")
        self.current_day += timedelta(days=1)
        self.assertEqual(self.quote()["status"], "ineligible")
        self.assertEqual(self.quote(item_condition="defective")["status"], "ineligible")

    def test_future_delivery_and_missing_packaging_are_rejected(self):
        self.assertEqual(self.quote(has_original_packaging=False)["status"], "ineligible")
        self.current_day = date(2026, 12, 10)
        self.assertEqual(self.quote()["status"], "ineligible")

    def test_quantity_and_condition_validation(self):
        for quantity in (0, -1, True, 1.5):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                self.quote(quantity=quantity)
        self.assertEqual(self.quote(quantity=3)["status"], "ineligible")
        with self.assertRaises(ValueError):
            self.quote(item_condition="used")
        with self.assertRaises(ValueError):
            self.quote(has_original_packaging="yes")

    def test_final_sale_defect_exception_and_opened_hygiene_rules(self):
        self.add_order("ITM-512")
        args = {"order_id": "ORD-TEST", "item_id": "ITM-512", "has_original_packaging": None}
        self.assertEqual(self.quote(**args, item_condition="unopened")["status"], "ineligible")
        self.assertEqual(self.quote(**args, item_condition="defective")["refund_amount"], "15.00")
        self.add_order("ITM-511")
        self.assertEqual(self.quote(order_id="ORD-TEST", item_id="ITM-511")["status"], "ineligible")
        self.assertEqual(self.quote(order_id="ORD-TEST", item_id="ITM-511",
                                    item_condition="defective")["refund_amount"], "25.00")

    def test_missing_and_invalid_policies_block_returns(self):
        self.change_json("product_return_policy.json", lambda rows: rows.__setitem__(slice(None), [
            row for row in rows if row["item_id"] != "ITM-513"]))
        result = self.returns.check_return_eligiblity(ALICE, "ORD-1011", "ITM-513", "unopened", True)
        self.assertEqual(result["status"], "error")
        self.assertFalse(self.repository.return_requests())


class RefundTests(DataTestCase):
    def test_opened_unopened_and_partial_refunds(self):
        self.assertEqual(self.quote()["refund_amount"], "34.00")
        self.assertEqual(self.quote(quantity=2)["refund_amount"], "68.00")
        self.assertEqual(self.quote(quantity=2, item_condition="unopened")["refund_amount"], "80.00")
        self.assertEqual(self.quote(item_condition="defective")["refund_amount"], "40.00")

    def test_restocking_and_shipping_and_defect_waiver(self):
        args = {"user_email": PRIYA, "order_id": "ORD-1015", "item_id": "ITM-517"}
        opened = self.quote(**args)
        self.assertEqual(opened["restocking_fee"], "5.50")
        self.assertEqual(opened["return_shipping_fee"], "8.00")
        self.assertEqual(opened["refund_amount"], "41.50")
        defective = self.quote(**args, item_condition="defective")
        self.assertEqual(defective["return_shipping_fee"], "0.00")
        self.assertEqual(defective["refund_amount"], "55.00")

    def test_purchase_price_overrides_catalog_price_and_uses_decimal_rounding(self):
        self.change_json("order.json", lambda rows: rows[0]["items"][0].update(price=19.99))
        quote = self.quote()
        self.assertEqual(quote["subtotal"], "19.99")
        self.assertEqual(quote["refund_amount"], "16.99")


class SubmissionTests(DataTestCase):
    def test_same_turn_confirmation_cannot_authorize_a_new_quote(self):
        self.returns.begin_turn("yes")
        quote = self.returns.calculate_refund_amount(ALICE, "ORD-1011", "ITM-513", "opened", True)
        result = self.returns.submit_return(ALICE, quote["quote_id"], True)
        self.assertEqual(result["status"], "confirmation_required")
        self.assertEqual(self.repository.return_requests(), [])

    def test_nonconfirmation_revokes_an_existing_quote_before_tools_run(self):
        quote = self.returns.calculate_refund_amount(ALICE, "ORD-1011", "ITM-513", "opened", True)
        self.returns.mark_quote_displayed("Wireless Charging Pad ORD-1011 refund $34.00")
        self.returns.begin_turn("no, thank you")
        self.assertIsNone(self.returns.pending_quote)
        self.returns.begin_turn("yes")
        self.assertEqual(self.returns.submit_return(ALICE, quote["quote_id"], True)["status"], "confirmation_required")
        self.assertEqual(self.repository.return_requests(), [])

    def test_selection_rejects_noninteger_or_out_of_range_item_numbers(self):
        self.returns.get_orders(ALICE)
        for value in (0, -1, 3, True, 1.5, "1"):
            with self.subTest(item_number=value):
                self.assertEqual(self.returns.select_return_item(ALICE, value)["status"], "invalid_selection")
                self.assertIsNone(self.returns.selected_item)

    def test_return_tools_cannot_switch_to_an_unselected_item(self):
        self.returns.select_item("ORD-1011", "ITM-513")
        result = self.returns.check_return_eligiblity(ALICE, "ORD-1012", "ITM-514", "unopened", True)
        self.assertEqual(result["status"], "error")
        result = self.returns.calculate_refund_amount(ALICE, "ORD-1012", "ITM-514", "unopened", True)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(self.returns.pending_quote)
        quote = self.returns.calculate_refund_amount(ALICE, "ORD-1011", "ITM-513", "opened", True)
        self.assertEqual(quote["refund_amount"], "34.00")

    def test_confirmation_is_required_even_if_model_sets_user_agreed(self):
        quote = self.returns.calculate_refund_amount(ALICE, "ORD-1011", "ITM-513", "opened", True)
        self.assertEqual(self.returns.submit_return(ALICE, quote["quote_id"], True)["status"], "confirmation_required")
        self.assertEqual(self.service.submit(quote)["status"], "confirmation_required")
        self.assertEqual(self.repository.return_requests(), [])
        self.returns.mark_quote_displayed("Wireless Charging Pad ORD-1011 refund $34.00")
        self.returns.begin_turn("yes")
        result = self.returns.submit_return(ALICE, quote["quote_id"], True)
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(len(self.repository.return_requests()), 1)
        self.assertTrue(result["return_request"]["user_agreed"])
        self.assertIsNone(self.returns.pending_quote)

    def test_partial_returns_reserve_quantity_and_submission_retry_is_idempotent(self):
        first = self.quote()
        too_many = self.quote(quantity=2)
        self.assertEqual(self.service.submit(first, user_agreed=True)["status"], "submitted")
        self.assertEqual(self.service.submit(first, user_agreed=True)["status"], "already_submitted")
        self.assertEqual(self.service.submit(too_many, user_agreed=True)["status"], "ineligible")
        self.assertEqual(self.service.submit(self.quote(), user_agreed=True)["status"], "submitted")
        self.assertEqual(self.quote()["status"], "ineligible")
        self.assertEqual(len(self.repository.return_requests()), 2)

    def test_cancelled_request_releases_reserved_quantity(self):
        self.service.submit(self.quote(quantity=2), user_agreed=True)
        self.change_json("return_request.json", lambda rows: rows[0].update(status="cancelled"))
        self.assertEqual(self.quote(quantity=2)["status"], "quoted")

    def test_changed_policy_and_expired_quote_need_new_confirmation(self):
        quote = self.quote()
        self.change_json("product_return_policy.json", lambda rows: [
            row.update(refund_pct_opened=0.8) for row in rows if row["item_id"] == "ITM-513"])
        self.assertEqual(self.service.submit(quote, user_agreed=True)["status"], "quote_changed")
        self.assertEqual(self.repository.return_requests(), [])
        fresh = self.quote()
        self.current_day += timedelta(days=1)
        self.assertEqual(self.service.submit(fresh, user_agreed=True)["status"], "quote_changed")

    def test_corrupted_requests_are_preserved_and_submission_is_blocked(self):
        quote = self.returns.calculate_refund_amount(ALICE, "ORD-1011", "ITM-513", "opened", True)
        self.returns.mark_quote_displayed("Wireless Charging Pad ORD-1011 refund $34.00")
        self.returns.begin_turn("yes")
        self.repository.returns_path.write_text("{broken", encoding="utf-8")
        result = self.returns.submit_return(ALICE, quote["quote_id"], True)
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.repository.returns_path.read_text(encoding="utf-8"), "{broken")

    def test_concurrent_returns_cannot_exceed_purchased_quantity(self):
        quotes = [self.quote(quantity=2), self.quote(quantity=2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda q: self.service.submit(q, user_agreed=True), quotes))
        self.assertCountEqual([r["status"] for r in results], ["submitted", "ineligible"])
        self.assertEqual(len(self.repository.return_requests()), 1)

    def test_concurrent_different_items_do_not_lose_updates(self):
        quotes = [self.quote(), self.quote(user_email=PRIYA, order_id="ORD-1015", item_id="ITM-518")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda q: self.service.submit(q, user_agreed=True), quotes))
        self.assertEqual([r["status"] for r in results], ["submitted", "submitted"])
        self.assertEqual(len(self.repository.return_requests()), 2)

    def test_failed_atomic_write_keeps_previous_records(self):
        self.service.submit(self.quote(), user_agreed=True)
        before = self.repository.returns_path.read_bytes()
        with patch("tools.repository.os.replace", side_effect=OSError("Write failed")):
            with self.assertRaises(OSError):
                self.service.submit(self.quote(), user_agreed=True)
        self.assertEqual(self.repository.returns_path.read_bytes(), before)
        self.assertEqual(list(self.path.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
