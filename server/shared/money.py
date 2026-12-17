"""INR values are rounded once per unit, before multiplying by quantity."""
from decimal import Decimal, ROUND_HALF_UP

PAISA = Decimal("0.01")
MAX_AMOUNT = Decimal("99999999.99")


def rupees(value) -> Decimal:
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0 or amount >= MAX_AMOUNT + PAISA:
        raise ValueError("Amount outside the supported INR range")
    rounded = amount.quantize(PAISA, rounding=ROUND_HALF_UP)
    if rounded > MAX_AMOUNT:
        raise ValueError("Amount exceeds the payment limit")
    return rounded
