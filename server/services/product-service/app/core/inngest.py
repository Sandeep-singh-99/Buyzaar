import logging
import os
from inngest import Inngest
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

is_dev = os.getenv("INNGEST_DEV") == "1"

inngest_client = Inngest(
    app_id="buyzaar-product-service",
    signing_key=os.getenv("INNGEST_SIGNING_KEY") if not is_dev else None,
    is_production=not is_dev,
)


async def emit_product_event(name: str, product_id: str) -> None:
    """Publish a product lifecycle event to Inngest as best-effort.

    Skips sending when Inngest is not configured (neither INNGEST_DEV=1 nor
    INNGEST_EVENT_KEY is set) and logs delivery errors so product CRUD
    endpoints do not fail when Inngest or recommendation-service is disabled.
    """
    if not is_dev and not os.getenv("INNGEST_EVENT_KEY"):
        logger.debug("Skipping Inngest event %s: Inngest is not configured", name)
        return

    try:
        await inngest_client.send(
            {
                "name": name,
                "data": {
                    "product_id": product_id,
                },
            }
        )
    except Exception as exc:
        logger.warning(
            "Failed to send Inngest event %s for product %s: %s",
            name,
            product_id,
            exc,
        )