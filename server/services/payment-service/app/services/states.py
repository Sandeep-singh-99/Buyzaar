from app.model.payment import PaymentStatus


def next_status(current, provider_state):
    """Only the provider order can settle payment. Attempts may fail while it is ACTIVE."""
    if current == PaymentStatus.SUCCESS or provider_state == "PAID":
        return PaymentStatus.SUCCESS
    if provider_state in ("EXPIRED", "TERMINATED"):
        return PaymentStatus.FAILED
    return current
