"""Razorpay, the only place this code talks to the payment gateway.

Security rules kept here and in the operations service:
  * The secret keys come from the environment only, are never logged and never sent to the browser.
  * The server decides every amount. The browser never sends one.
  * Money counts as received only after Razorpay says so: a signed webhook, or our own server asking Razorpay.
Tests replace the client with a fake through set_gateway().
"""
import hashlib
import hmac
import re
from decimal import Decimal
from typing import Protocol

import httpx

from institute_common.config import settings

_ID = re.compile(r"^[A-Za-z0-9_]{6,64}$")      # Razorpay ids, e.g. order_Abc123. Checked before being put into a URL.


class PaymentGatewayError(Exception):
    """The gateway could not be reached or refused the request. The message never contains keys.

    refused=True means Razorpay said a clear NO, so nothing happened. False means we do not know whether it happened."""

    def __init__(self, message: str, *, refused: bool = False) -> None:
        super().__init__(message)
        self.refused = refused


class PaymentGateway(Protocol):
    def create_order(self, amount_paise: int, receipt: str) -> str: ...
    def order_payments(self, order_id: str) -> list[dict]: ...
    def refund(self, payment_id: str, amount_paise: int, request_id: str) -> tuple[str, str]: ...


def to_paise(amount: Decimal) -> int:
    """Razorpay works in paise. Refuses amounts with more than 2 decimals rather than rounding them silently."""
    paise = amount * 100
    if paise != paise.to_integral_value():
        raise ValueError("amount has more than 2 decimal places")
    return int(paise)


def _checked(value: str) -> str:
    if not _ID.fullmatch(value or ""):
        raise PaymentGatewayError("Invalid gateway id.")
    return value


class RazorpayGateway:
    def __init__(self) -> None:
        self._http = httpx.Client(base_url="https://api.razorpay.com/v1", timeout=httpx.Timeout(10.0, connect=5.0),
                                  auth=(settings.razorpay_key_id, settings.razorpay_key_secret))

    def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise PaymentGatewayError("The payment gateway could not be reached.") from exc
        if response.status_code != 200:
            raise PaymentGatewayError(f"The payment gateway refused the request ({response.status_code}).",
                                      refused=response.status_code == 400)
        return response.json()

    def create_order(self, amount_paise: int, receipt: str) -> str:
        body = {"amount": amount_paise, "currency": "INR", "receipt": receipt[:40]}
        return _checked(self._call("POST", "/orders", json=body)["id"])

    def order_payments(self, order_id: str) -> list[dict]:
        return self._call("GET", f"/orders/{_checked(order_id)}/payments").get("items", [])

    def refund(self, payment_id: str, amount_paise: int, request_id: str) -> tuple[str, str]:
        """(refund id, "pending" | "processed" | "failed")."""
        # Razorpay pays a refund once per idempotency key, so retrying after a timeout cannot refund twice.
        body = self._call("POST", f"/payments/{_checked(payment_id)}/refund",
                          json={"amount": amount_paise, "notes": {"request_id": request_id}},
                          headers={"X-Refund-Idempotency": request_id})
        return _checked(body["id"]), str(body.get("status", "pending"))


_gateway: PaymentGateway | None = None


def get_gateway() -> PaymentGateway | None:
    """None when no keys are configured: online payment is then switched off."""
    global _gateway
    if _gateway is None and settings.razorpay_key_id and settings.razorpay_key_secret:
        _gateway = RazorpayGateway()
    return _gateway


def set_gateway(gateway: PaymentGateway | None) -> None:
    global _gateway
    _gateway = gateway


def valid_webhook_signature(raw_body: bytes, signature: str | None, secrets: str) -> bool:
    """True when `signature` is the HMAC-SHA256 of the EXACT bytes received.

    `secrets` may hold two comma-separated secrets while one is being rotated. compare_digest takes the same time for a
    right and a wrong guess, so the signature cannot be found by timing the answers."""
    if not signature:
        return False
    for secret in (s.strip() for s in secrets.split(",")):
        if secret:
            expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
            if hmac.compare_digest(expected.encode(), signature.encode()):
                return True
    return False
