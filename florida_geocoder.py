"""Experimental Census address-to-county lookup; not production tax evidence.

Census results are interpolated and can differ from Florida DOR's jurisdiction
database. This component is deliberately not connected to customer checkout.
"""
import re
import requests


class AddressLookupError(Exception):
    pass


def find_county(street, city, state, zip_code, *, session=requests):
    if (not all(isinstance(x, str) and x.strip() for x in (street, city, state, zip_code))
            or state.strip().upper() != 'FL'
            or not re.fullmatch(r'\d{5}(?:-\d{4})?', zip_code.strip())):
        raise AddressLookupError('Complete Florida address required')
    try:
        response = session.get('https://geocoding.geo.census.gov/geocoder/geographies/address',
            params={'street': street.strip(), 'city': city.strip(), 'state': 'FL', 'zip': zip_code.strip(),
                    'benchmark': 'Public_AR_Current', 'vintage': 'Current_Current', 'format': 'json'}, timeout=10)
        response.raise_for_status()
        matches = response.json()['result']['addressMatches']
        if len(matches) != 1:
            raise ValueError('Address is ambiguous or unmatched')
        match = matches[0]
        components = match['addressComponents']
        if components['state'].upper() != 'FL' or components['zip'][:5] != zip_code.strip()[:5]:
            raise ValueError('Address match does not match destination')
        counties = match['geographies']['Counties']
        if len(counties) != 1 or counties[0]['STATE'] != '12' or not re.fullmatch(r'\d{3}', counties[0]['COUNTY']):
            raise ValueError('County is ambiguous')
        return {'county_fips': counties[0]['COUNTY'], 'county': counties[0]['BASENAME'],
                'matched_address': match['matchedAddress'], 'source': 'US Census Geocoder'}
    except (requests.RequestException, KeyError, ValueError, TypeError, IndexError) as exc:
        raise AddressLookupError('Could not reliably resolve Florida address') from exc
