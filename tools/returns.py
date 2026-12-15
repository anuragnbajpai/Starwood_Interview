"""Deterministic eligibility, refund calculation, and return persistence."""

from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4
from zoneinfo import ZoneInfo

from .repository import DataError, JsonRepository, normalize_email


def money(value) -> Decimal:
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise DataError("Invalid monetary value in source data.") from None
    if not result.is_finite() or result < 0:
        raise DataError("Monetary values must be finite and nonnegative.")
    return result


def amount(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class ReturnService:
    def __init__(self, repository: JsonRepository, today: Callable[[], date] | None = None):
        self.repository = repository
        self.today = today or (lambda: datetime.now(ZoneInfo("America/New_York")).date())

    def evaluate(self, user_email: str, order_id: str, item_id: str,
                 item_condition: str | None = None, has_original_packaging: bool | None = None,
                 quantity: int = 1, *, requests: list[dict] | None = None) -> dict:
        selected = self.repository.select_item(user_email, order_id, item_id)
        item = selected["item"]
        policy = self.repository.policy(item["item_id"])
        if type(quantity) is not int or quantity < 1:
            raise ValueError("Return quantity must be a positive integer.")
        if item_condition not in (None, "unopened", "opened", "defective"):
            raise ValueError("Item condition must be unopened, opened, or defective.")
        if has_original_packaging is not None and type(has_original_packaging) is not bool:
            raise ValueError("Original packaging must be true, false, or unknown.")
        purchased = item.get("quantity")
        if type(purchased) is not int or purchased < 1:
            raise DataError("Invalid purchased quantity in order data.")
        records = self.repository.return_requests() if requests is None else requests
        reserved = 0
        for record in records:
            if (str(record.get("user_email", "")).casefold() == normalize_email(user_email)
                    and record.get("order_id") == selected["order_id"]
                    and record.get("item_id") == item["item_id"]
                    and record.get("status") not in ("cancelled", "rejected")):
                count = record.get("quantity")
                if type(count) is not int or count < 1:
                    raise DataError("Invalid quantity in existing return requests.")
                reserved += count
        remaining = max(0, purchased - reserved)
        reasons, missing = [], []
        if selected["order_status"] != "delivered":
            reasons.append(f"Order status is {selected['order_status']}; only delivered items can be returned.")
        if quantity > remaining:
            reasons.append(f"Only {remaining} unit(s) remain available for return.")
        window = policy.get("return_window_days")
        if type(window) is not int or window < 0:
            raise DataError("The policy has an invalid return window.")
        for key in ("refund_pct_unopened", "refund_pct_opened"):
            if money(policy.get(key)) > 1:
                raise DataError("Policy refund percentages must be between zero and one.")
        for key in ("requires_original_packaging", "defective_full_refund_eligible"):
            if type(policy.get(key)) is not bool:
                raise DataError(f"The policy is missing a valid {key} flag.")
        money(policy.get("return_shipping_fee"))
        money(item.get("price"))
        delivered = None
        if selected["delivery_date"]:
            try:
                delivered = date.fromisoformat(selected["delivery_date"])
            except (ValueError, TypeError):
                raise DataError("Invalid delivery date in order data.") from None
        if delivered is None:
            reasons.append("A delivery date is required to establish return eligibility.")
        elif delivered > self.today():
            reasons.append("The delivery date is in the future.")
        elif window > 0 and (self.today() - delivered).days > window:
            reasons.append(f"The {window}-day return window has expired.")
        if item_condition is None:
            missing.append("item_condition")
        defective_exception = item_condition == "defective" and policy["defective_full_refund_eligible"]
        if window == 0 and not defective_exception:
            reasons.append("Final-sale items can only be returned under the policy's defective-item exception.")
        if item_condition in ("opened", "unopened") and money(policy[f"refund_pct_{item_condition}"]) == 0:
            reasons.append(f"The policy does not allow a refund for an {item_condition} item.")
        if item_condition == "defective" and not defective_exception:
            reasons.append("This policy does not define a defective-item refund; contact support.")
        if policy["requires_original_packaging"]:
            if has_original_packaging is None:
                missing.append("has_original_packaging")
            elif has_original_packaging is False:
                reasons.append("The return policy requires original packaging.")
        return {"status": "ineligible" if reasons else "needs_information" if missing else "eligible",
                "eligible": not reasons and not missing, "reasons": reasons, "missing_fields": missing,
                "order_id": selected["order_id"], "item_id": item["item_id"], "item_name": item["name"],
                "quantity": quantity, "remaining_quantity": remaining, "policy": policy,
                "return_deadline": str(delivered + timedelta(days=window)) if delivered and window > 0 else None}

    def quote(self, user_email: str, order_id: str, item_id: str, item_condition: str,
              has_original_packaging: bool | None = None, quantity: int = 1,
              reason: str = "", *, requests: list[dict] | None = None) -> dict:
        eligibility = self.evaluate(user_email, order_id, item_id, item_condition,
                                    has_original_packaging, quantity, requests=requests)
        if not eligibility["eligible"]:
            return eligibility
        item = self.repository.select_item(user_email, order_id, item_id)["item"]
        policy = eligibility["policy"]
        full_refund = item_condition == "defective" and policy["defective_full_refund_eligible"]
        percentage = Decimal(1) if full_refund else money(policy[f"refund_pct_{item_condition}"])
        subtotal = money(item["price"]) * quantity
        restocking = subtotal * (1 - percentage)
        shipping = Decimal(0) if full_refund else money(policy["return_shipping_fee"])
        return {"status": "quoted", "quote_id": str(uuid4()), "quoted_on": str(self.today()),
                "user_email": normalize_email(user_email), "order_id": eligibility["order_id"],
                "item_id": eligibility["item_id"], "item_name": eligibility["item_name"],
                "item_condition": item_condition, "has_original_packaging": has_original_packaging,
                "quantity": quantity, "reason": reason, "currency": "USD",
                "subtotal": amount(subtotal), "restocking_fee": amount(restocking),
                "return_shipping_fee": amount(shipping),
                "refund_amount": amount(max(Decimal(0), subtotal - restocking - shipping)),
                "return_deadline": eligibility["return_deadline"], "policy": policy}

    def submit(self, quote: dict, *, user_agreed: bool = False) -> dict:
        if user_agreed is not True:
            return {"status": "confirmation_required", "message": "The customer must agree to the refund quote."}
        with self.repository.return_lock():
            records = self.repository.return_requests()
            existing = next((r for r in records if r.get("quote_id") == quote["quote_id"]), None)
            if existing:
                return {"status": "already_submitted", "return_request": existing}
            current = self.quote(**{key: quote[key] for key in (
                "user_email", "order_id", "item_id", "item_condition", "has_original_packaging",
                "quantity", "reason")}, requests=records)
            if current["status"] != "quoted":
                return current
            if any(current[key] != quote[key] for key in current if key != "quote_id"):
                return {"status": "quote_changed", "message": "The quote changed. Request and confirm a fresh quote."}
            request = {**quote, "return_request_id": "RET-" + uuid4().hex[:12].upper(),
                       "status": "submitted", "user_agreed": True,
                       "created_at": datetime.now(timezone.utc).isoformat()}
            self.repository.write_return_requests([*records, request])
        return {"status": "submitted", "return_request": request}
