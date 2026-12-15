"""Experimental sandbox quotes, never authoritative jurisdiction determinations."""
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from florida_address_reference import lookup as lookup_reference, AddressError

# 2027 DR-15DSS total county surtax, in basis points. 2026 differs in four counties.
RATES_2027 = dict(zip('Alachua|Baker|Bay|Bradford|Brevard|Broward|Calhoun|Charlotte|Citrus|Clay|Collier|Columbia|DeSoto|Dixie|Duval|Escambia|Flagler|Franklin|Gadsden|Gilchrist|Glades|Gulf|Hamilton|Hardee|Hendry|Hernando|Highlands|Hillsborough|Holmes|Indian River|Jackson|Jefferson|Lafayette|Lake|Lee|Leon|Levy|Liberty|Madison|Manatee|Marion|Martin|Miami-Dade|Monroe|Nassau|Okaloosa|Okeechobee|Orange|Osceola|Palm Beach|Pasco|Pinellas|Polk|Putnam|St. Johns|St. Lucie|Santa Rosa|Sarasota|Seminole|Sumter|Suwannee|Taylor|Union|Volusia|Wakulla|Walton|Washington'.split('|'), (150,100,100,100,100,125,150,100,0,150,0,150,150,100,150,150,100,150,200,200,100,150,200,100,150,50,150,150,150,100,150,100,100,100,50,150,100,150,150,100,150,50,100,150,100,100,100,50,150,50,100,100,100,100,50,100,100,100,100,100,100,100,100,50,150,100,150)))
RATES_2026 = {**RATES_2027, 'Broward':100, 'Gadsden':150, 'Gilchrist':100, 'Gulf':100}
SOURCES = {2026:'https://floridarevenue.com/Forms_library/current/dr15dss_26.pdf', 2027:'https://floridarevenue.com/Forms_library/current/dr15dss_27.pdf'}
STATES = set('AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split())

class TaxUnavailable(ValueError):
    pass


def quote(address, subtotal, shipping, *, reference_path=None, reference_path_2026=None, now=None, preorder_rate_year=None):
    """Sandbox estimate: out-of-state nexus policy is not monitored."""
    if any(type(v) is not int or v < 0 for v in (subtotal,shipping)) or subtotal + shipping > 500000:
        raise TaxUnavailable('This order requires manual tax review.')
    state=address.get('state','').strip().upper()
    if state not in STATES:
        raise TaxUnavailable('Enter a valid US state.')
    if state != 'FL':
        return {'tax_cents':0, 'jurisdiction':state, 'basis':'sandbox assumption: no established collection obligation', 'source':'owner-reported business facts', 'version':'sandbox-only'}
    effective_date=(now or datetime.now(ZoneInfo('America/New_York'))).date()
    year=effective_date.year
    if year not in SOURCES:
        raise TaxUnavailable('A current sandbox tax table is not available.')
    rate_year = year if preorder_rate_year is None else preorder_rate_year
    if rate_year not in SOURCES:
        raise TaxUnavailable('The requested sandbox tax table is unavailable.')
    try:
        selected_path = reference_path_2026 if year == 2026 and reference_path_2026 else reference_path
        if not selected_path: raise AddressError('Reference database not configured')
        found=lookup_reference(selected_path,address,effective_date)
        names={''.join(c for c in name.upper() if c.isalnum()):name for name in RATES_2027}
        county=names[''.join(c for c in found['county'].upper() if c.isalnum())]
        rate=(RATES_2026 if rate_year == 2026 else RATES_2027)[county]
    except (AddressError, KeyError, TypeError) as exc:
        raise TaxUnavailable('We could not resolve that Florida address for this test.') from exc
    # The applicable year for a preorder crossing the rate change is not yet verified.
    if year == 2026 and RATES_2026[county] != RATES_2027[county]:
        raise TaxUnavailable('This address requires review of the preorder tax timing.')
    tax=int((Decimal(subtotal+shipping)*Decimal(600+rate)/Decimal(10000)).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    return {'tax_cents':tax,'jurisdiction':county+', FL','county_id':found['county_id'],'basis':'DOR master address exact match; mandatory shipping taxable','source':SOURCES[rate_year],'version':str(year),'rate_year':str(rate_year),'address_source':found['source'],'address_dataset_sha256':found['dataset_sha256'],'address_dataset_effective':found['dataset_effective'],'address_dataset_authenticity':found['dataset_authenticity']}
