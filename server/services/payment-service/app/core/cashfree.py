import base64
import hashlib
import hmac
import logging
import os
from decimal import Decimal, InvalidOperation
import httpx
from typing import Dict, Any, Optional
from fastapi import HTTPException
from app.core.config import (
    CASHFREE_APP_ID,
    CASHFREE_SECRET_KEY,
    CASHFREE_BASE_URL,
    CASHFREE_API_VERSION,
)

logger = logging.getLogger(__name__)


class CashfreeClient:
    @staticmethod
    async def create_order(
        order_id: str,
        user_id: str,
        amount: Decimal,
        expires_at: str,
        customer_name: Optional[str] = "Customer",
        customer_email: Optional[str] = "customer@example.com",
        customer_phone: Optional[str] = "9999999999",
    ) -> Dict[str, Any]:
        url = f"{CASHFREE_BASE_URL}/orders"
        phone_digits = "".join(filter(str.isdigit, customer_phone or "")) if customer_phone else ""
        valid_phone = phone_digits[-10:] if len(phone_digits) >= 10 else "9999999999"

        frontend = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
        body = {
            "order_id": order_id,
            # Cashfree expects a JSON number. Amounts are bounded to 10 digits and two decimals.
            "order_amount": float(amount),
            "order_currency": "INR",
            "order_expiry_time": expires_at,
            "customer_details": {
                "customer_id": user_id,
                "customer_name": customer_name or "Customer",
                "customer_email": customer_email or "customer@example.com",
                "customer_phone": valid_phone,
            },
            "order_meta": {
                "return_url": f"{frontend}/order-confirmation?order_id={order_id}"
            },
        }

        headers = {
            "x-client-id": CASHFREE_APP_ID,
            "x-client-secret": CASHFREE_SECRET_KEY,
            "x-api-version": CASHFREE_API_VERSION,
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(url, json=body, headers=headers)

            if response.status_code == 409:
                data = await CashfreeClient.get_order(order_id)
            elif response.status_code in (200, 201):
                data = response.json()
            else:
                logger.error(
                    "Cashfree create_order failed (%s): %s",
                    response.status_code,
                    response.text,
                )
                raise HTTPException(502, "Could not start payment")
            validate_order(data, order_id, amount)
            if not data.get("payment_session_id"):
                raise HTTPException(502, "Missing payment session")
            return {
                "payment_session_id": data["payment_session_id"],
                "cf_order_id": str(data["cf_order_id"]),
                "order_status": data["order_status"],
            }
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise HTTPException(502, "Payment provider unavailable") from exc

    @staticmethod
    async def get_order(order_id: str) -> Dict[str, Any]:
        url = f"{CASHFREE_BASE_URL}/orders/{order_id}"
        headers = {
            "x-client-id": CASHFREE_APP_ID,
            "x-client-secret": CASHFREE_SECRET_KEY,
            "x-api-version": CASHFREE_API_VERSION,
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(url, headers=headers)
            if response.status_code == 404:
                raise HTTPException(404, "Provider order unavailable")
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(502, "Could not retrieve payment status") from exc

    @staticmethod
    def verify_signature(raw_body: str, timestamp: str, signature: str) -> bool:
        if not signature or not timestamp or not CASHFREE_SECRET_KEY:
            return False
        try:
            data_to_sign = f"{timestamp}{raw_body}".encode("utf-8")
            secret = CASHFREE_SECRET_KEY.encode("utf-8")
            expected = base64.b64encode(
                hmac.new(secret, data_to_sign, hashlib.sha256).digest()
            ).decode("utf-8")
            return hmac.compare_digest(expected.encode(), signature.encode())
        except Exception as err:
            logger.error(f"[Cashfree] Signature verification exception: {err}")
            return False


def validate_order(data, order_id, amount):
    try:
        matches = Decimal(str(data.get("order_amount"))) == amount
    except InvalidOperation:
        matches = False
    if not matches or data.get("order_id") != order_id or data.get("order_currency") != "INR":
        raise HTTPException(409, "Provider order does not match the checkout")
