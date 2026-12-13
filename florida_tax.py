"""Florida tax arithmetic; address lookup and production checkout are not wired.

The caller must supply a verified, effective jurisdiction rate. In particular,
do not derive a county from ZIP alone or treat a lookup failure as zero tax.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP


@dataclass(frozen=True)
class VerifiedFloridaRate:
    county: str
    rate: Decimal
    effective_from: date
    effective_to: date
    source: str


def calculate_tax(subtotal_cents, shipping_cents, rate, sale_date):
    """Calculate cents for a verified Florida rate, including required shipping.

    The checkout currently requires shipping, which is included in the taxable
    amount. Orders above $5,000 need separate surtax cap handling and fail closed.
    """
    if any(type(n) is not int or n < 0 for n in (subtotal_cents, shipping_cents)):
        raise ValueError('Invalid amounts')
    if subtotal_cents + shipping_cents > 500000:
        raise ValueError('Order requires surtax cap review')
    if (not isinstance(rate, VerifiedFloridaRate) or not rate.county or not rate.source
            or not isinstance(rate.rate, Decimal) or not rate.rate.is_finite()
            or not Decimal('0') <= rate.rate <= Decimal('1')
            or not isinstance(sale_date, date)
            or not rate.effective_from <= sale_date <= rate.effective_to):
        raise ValueError('A current verified Florida rate is required')
    return int((Decimal(subtotal_cents + shipping_cents) * rate.rate).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
