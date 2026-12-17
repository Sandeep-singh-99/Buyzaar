import os

import httpx
from fastapi import HTTPException
from shared.internal import headers_for

PRODUCT = os.getenv("PRODUCT_SERVICE_URL", "http://product-service:8000").rstrip("/")
PAYMENT = os.getenv("PAYMENT_SERVICE_URL", "http://payment-service:5000").rstrip("/")
CART = os.getenv("CART_SERVICE_URL", "http://cart-service:8000").rstrip("/")


def post(service, path, payload=None):
    try:
        response = httpx.post(f"{service}/internal/{path}", json=payload,
                              headers=headers_for("ORDER"), timeout=20)
        if response.status_code == 409 or (service == PRODUCT and response.status_code == 404):
            raise HTTPException(response.status_code, response.json()["detail"])
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Checkout temporarily unavailable. Please retry.") from exc
