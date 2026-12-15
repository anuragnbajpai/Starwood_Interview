"""Read source data and atomically append return requests."""

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from filelock import FileLock


class DataError(ValueError):
    """The source data cannot support a reliable answer."""


def normalize_email(user_email: str) -> str:
    email = user_email.strip().casefold()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("Provide a valid customer email address.")
    return email


class JsonRepository:
    def __init__(self, data_dir: str | Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else Path(__file__).resolve().parents[1] / "data"
        self.returns_path = self.data_dir / "return_request.json"

    def read_list(self, path: Path, *, missing_ok: bool = False) -> list[dict]:
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            if missing_ok:
                return []
            raise DataError(f"Required data file is missing: {path.name}") from None
        except (json.JSONDecodeError, UnicodeError):
            raise DataError(f"Invalid JSON in {path.name}; no data was changed.") from None
        if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
            raise DataError(f"{path.name} must contain a JSON array of objects.")
        return value

    def orders(self, user_email: str) -> list[dict]:
        email = normalize_email(user_email)
        path = self.data_dir / "order.json"
        if not path.exists():
            path = self.data_dir / "orders.json"
        return [row for row in self.read_list(path)
                if str(row.get("customer_email", "")).strip().casefold() == email]

    def policy(self, item_id: str) -> dict:
        matches = [p for p in self.read_list(self.data_dir / "product_return_policy.json")
                   if p.get("item_id") == item_id]
        if len(matches) != 1:
            raise DataError(f"A unique return policy is unavailable for {item_id}.")
        return matches[0]

    def find_items(self, user_email: str, order_id: str | None = None,
                   item_name: str | None = None, item_id: str | None = None) -> list[dict]:
        matches = []
        for order in self.orders(user_email):
            if order_id and str(order.get("order_id", "")).casefold() != order_id.strip().casefold():
                continue
            for item in order.get("items", []):
                if item_id and str(item.get("item_id", "")).casefold() != item_id.strip().casefold():
                    continue
                if item_name and item_name.strip().casefold() not in str(item.get("name", "")).casefold():
                    continue
                matches.append({"order_id": order["order_id"], "order_date": order.get("order_date"),
                                "delivery_date": order.get("delivery_date"),
                                "order_status": order.get("status"), "item": item})
        return matches

    def select_item(self, user_email: str, order_id: str, item_id: str) -> dict:
        matches = self.find_items(user_email, order_id=order_id, item_id=item_id)
        if len(matches) != 1:
            raise ValueError("The order and item must uniquely match this customer's purchases.")
        return matches[0]

    def return_requests(self) -> list[dict]:
        return self.read_list(self.returns_path, missing_ok=True)

    def return_lock(self) -> FileLock:
        return FileLock(str(self.returns_path) + ".lock", timeout=10)

    def write_return_requests(self, requests: list[dict]) -> None:
        """Caller holds return_lock across validation, reading, and writing."""
        temp_path = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.data_dir,
                                    suffix=".tmp", delete=False) as stream:
                temp_path = Path(stream.name)
                json.dump(requests, stream, indent=2, ensure_ascii=False, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.returns_path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
