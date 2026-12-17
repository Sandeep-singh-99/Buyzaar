import httpx
from app.core.config import ORDER_SERVICE_URL
from shared.internal import headers_for


async def deliver(result):
    async with httpx.AsyncClient(timeout=50) as client:
        response = await client.post(
            f"{ORDER_SERVICE_URL}/internal/orders/{result['order_id']}/payment-status",
            json=result, headers=headers_for("PAYMENT"))
        response.raise_for_status()
        return response.json()["state"]
