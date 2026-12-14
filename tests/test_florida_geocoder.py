import pytest
import requests
from florida_geocoder import AddressLookupError, find_county


def match():
    return {'addressComponents': {'state': 'FL', 'zip': '32399'},
            'geographies': {'Counties': [{'STATE': '12', 'COUNTY': '073', 'BASENAME': 'Leon'}]},
            'matchedAddress': '5050 W TENNESSEE ST, TALLAHASSEE, FL, 32399'}


class Fake:
    def __init__(self, matches): self.matches = matches
    def get(self, url, **kwargs):
        assert url.startswith('https://geocoding.geo.census.gov/')
        class Response:
            def raise_for_status(self): pass
            def json(inner): return {'result': {'addressMatches': self.matches}}
        return Response()


def test_unique_florida_match():
    result = find_county('5050 W Tennessee St', 'Tallahassee', 'FL', '32399', session=Fake([match()]))
    assert result['county_fips'] == '073' and result['county'] == 'Leon'


@pytest.mark.parametrize('matches', [[], [match(), match()]])
def test_missing_and_ambiguous_matches_fail_closed(matches):
    with pytest.raises(AddressLookupError):
        find_county('5050 W Tennessee St', 'Tallahassee', 'FL', '32399', session=Fake(matches))


def test_service_error_fails_closed():
    class Broken:
        def get(self, *args, **kwargs): raise requests.Timeout()
    with pytest.raises(AddressLookupError):
        find_county('5050 W Tennessee St', 'Tallahassee', 'FL', '32399', session=Broken())
