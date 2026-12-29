"""Deterministic integer basis-points fee calculation and currency conversion helpers."""

from decimal import ROUND_HALF_UP, Decimal

from app.core.constants import DEFAULT_PROCESSING_FEE_BPS, PLAN_FEE_BPS, SUPPORTED_CURRENCIES
from app.core.exceptions import BadRequestError

# Deterministic reference FX rates expressed as USD per 1 unit of currency.
_USD_PER_UNIT: dict[str, Decimal] = {
    "USD": Decimal("1.0000"),
    "EUR": Decimal("1.0850"),
    "GBP": Decimal("1.2700"),
    "CAD": Decimal("0.7350"),
}


def calculate_fee_cents(amount_cents: int, fee_bps: int = DEFAULT_PROCESSING_FEE_BPS) -> int:
    """Calculate a processing fee in integer cents using half-up rounding.

    Args:
        amount_cents: Positive invoice amount in minor currency units.
        fee_bps: Fee rate in basis points (100 bps = 1.00%).
    """
    if amount_cents < 0:
        raise BadRequestError("Amount cannot be negative")
    if fee_bps < 0 or fee_bps > 10_000:
        raise BadRequestError("Fee basis points must be between 0 and 10000")
    return (amount_cents * fee_bps + 5_000) // 10_000


def get_fee_bps_for_plan(plan: str) -> int:
    """Return processing fee basis points for a tenant subscription plan."""
    return PLAN_FEE_BPS.get(plan, DEFAULT_PROCESSING_FEE_BPS)


def calculate_fee_for_plan(amount_cents: int, plan: str) -> int:
    """Compute invoice processing fee in cents based on the tenant plan."""
    return calculate_fee_cents(amount_cents, get_fee_bps_for_plan(plan))


def convert_currency_cents(amount_cents: int, from_currency: str, to_currency: str) -> int:
    """Convert an integer cent amount between supported currencies deterministically."""
    src = from_currency.upper()
    dst = to_currency.upper()
    if src not in SUPPORTED_CURRENCIES or dst not in SUPPORTED_CURRENCIES:
        raise BadRequestError(f"Unsupported currency conversion: {src} -> {dst}")
    if amount_cents < 0:
        raise BadRequestError("Amount cannot be negative")
    if src == dst or amount_cents == 0:
        return amount_cents

    usd_value = Decimal(amount_cents) * _USD_PER_UNIT[src]
    converted = (usd_value / _USD_PER_UNIT[dst]).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(converted)
