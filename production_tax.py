"""Fail-closed tax quotes for explicitly reviewed production destinations.

The operator must qualify the release and document each jurisdiction before
this module can be used. A review is not a substitute for tax advice.
"""
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from florida_address_reference import AddressError, lookup
from sandbox_tax import RATES_2026, RATES_2027, STATES


class TaxUnavailable(ValueError):
    pass


def quote(address, subtotal, shipping, *, review, reference_path, reference_path_2026, now=None):
    if any(type(n) is not int or n < 0 for n in (subtotal, shipping)) or subtotal + shipping > 500000:
        raise TaxUnavailable('Order requires tax review')
    state = address.get('state', '').strip().upper()
    if state not in STATES: raise TaxUnavailable('Destination is invalid')
    if not review or not review.get('evidence') or not review.get('reviewed_at'):
        raise TaxUnavailable('Destination requires review')
    if state != 'FL':
        if review.get('policy') != 'no_collection': raise TaxUnavailable('Destination requires review')
        return {'tax_cents':0,'jurisdiction':state,'basis':'reviewed seller collection policy',
                'source':'administrative review','version':'reviewed-no-collection',
                'review_evidence':review['evidence'],'review_date':review['reviewed_at']}
    if review.get('policy') != 'collect_florida': raise TaxUnavailable('Florida policy is not approved')
    day = (now or datetime.now(ZoneInfo('America/New_York'))).date()
    if day.year not in (2026,2027): raise TaxUnavailable('Current address and rate data require review')
    selected = reference_path_2026 if day.year == 2026 else reference_path
    try:
        if not selected: raise AddressError('Reference database is not configured')
        found = lookup(selected,address,day)
        counties = {''.join(c for c in name.upper() if c.isalnum()):name for name in RATES_2027}
        county = counties[''.join(c for c in found['county'].upper() if c.isalnum())]
    except (AddressError,KeyError,TypeError) as exc:
        raise TaxUnavailable('Florida address could not be verified') from exc
    # Preserve the cross-year hold while the accounting treatment is unresolved.
    if day.year == 2026 and RATES_2026[county] != RATES_2027[county]:
        raise TaxUnavailable('Cross-year rate treatment requires review')
    rates = RATES_2026 if day.year == 2026 else RATES_2027
    tax = int((Decimal(subtotal+shipping)*Decimal(600+rates[county])/Decimal(10000)).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    return {'tax_cents':tax,'jurisdiction':county+', FL','county_id':found['county_id'],
            'basis':'reviewed Florida preorder policy; required shipping taxable',
            'source':'https://floridarevenue.com/Forms_library/current/dr15dss_' + str(day.year)[-2:] + '.pdf',
            'version':str(day.year),'rate_year':str(day.year),'review_evidence':review['evidence'],
            'review_date':review['reviewed_at'],'address_source':found['source'],
            'address_dataset_sha256':found['dataset_sha256'],'address_dataset_effective':found['dataset_effective'],
            'address_dataset_authenticity':found['dataset_authenticity']}
