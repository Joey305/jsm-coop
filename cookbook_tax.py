"""Sales-tax quote adapter for the cookbook sandbox; not yet wired to checkout.

TaxJar's order calculation endpoint accounts for destination and shipping.
The merchant must configure its nexus jurisdictions with the provider first.
"""
from decimal import Decimal, InvalidOperation
import re

import requests


class TaxQuoteError(Exception):
    """A usable, verified tax quote could not be obtained."""


def quote_taxjar(*, api_key, origin, destination, subtotal_cents, shipping_cents,
                 session=requests):
    """Return tax in cents. This function never falls back to zero on failure."""
    if not api_key or any(type(v) is not int or v < 0 for v in (subtotal_cents, shipping_cents)):
        raise TaxQuoteError('Tax service is not configured or amounts are invalid.')
    for address in (origin, destination):
        if not all(isinstance(address.get(k), str) and address[k].strip() for k in ('street', 'city', 'state', 'zip')):
            raise TaxQuoteError('A complete shipping and origin address is required.')
        if not re.fullmatch(r'[A-Z]{2}', address['state']) or not re.fullmatch(r'\d{5}(?:-\d{4})?', address['zip']):
            raise TaxQuoteError('State or ZIP code is invalid.')
    payload = {'from_country': 'US', 'to_country': 'US',
               'amount': float(Decimal(subtotal_cents) / 100),
               'shipping': float(Decimal(shipping_cents) / 100)}
    for prefix, address in (('from', origin), ('to', destination)):
        for key in ('street', 'city', 'state', 'zip'):
            payload[f'{prefix}_{key}'] = address[key].strip()
    try:
        response = session.post('https://api.taxjar.com/v2/taxes',
                                headers={'Authorization': f'Bearer {api_key}'}, json=payload, timeout=15)
        response.raise_for_status()
        value = response.json()['tax']['amount_to_collect']
        if isinstance(value, bool):
            raise ValueError('invalid tax')
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or amount * 100 != (amount * 100).to_integral_value():
            raise ValueError('invalid tax')
        return int(amount * 100)
    except (requests.RequestException, ValueError, KeyError, TypeError, InvalidOperation) as exc:
        raise TaxQuoteError('Could not obtain a valid sales-tax quote.') from exc
