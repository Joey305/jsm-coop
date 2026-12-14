import unittest
import requests
from florida_geocoder import AddressLookupError, find_county


def match():
    return {'addressComponents': {'state':'FL','zip':'32399'}, 'geographies':{'Counties':[{'STATE':'12','COUNTY':'073','BASENAME':'Leon'}]}, 'matchedAddress':'5050 W TENNESSEE ST, TALLAHASSEE, FL, 32399'}

class Fake:
    def __init__(self,matches): self.matches=matches
    def get(self,url,**kwargs):
        if not url.startswith('https://geocoding.geo.census.gov/'): raise AssertionError('Unexpected endpoint')
        class Response:
            def raise_for_status(self): pass
            def json(inner): return {'result':{'addressMatches':self.matches}}
        return Response()

class GeocoderTests(unittest.TestCase):
    def test_unique_florida_match(self):
        result=find_county('5050 W Tennessee St','Tallahassee','FL','32399',session=Fake([match()]))
        self.assertEqual((result['county_fips'],result['county']),('073','Leon'))
    def test_missing_and_ambiguous_matches_fail_closed(self):
        for matches in ([],[match(),match()]):
            with self.subTest(matches=matches), self.assertRaises(AddressLookupError):
                find_county('5050 W Tennessee St','Tallahassee','FL','32399',session=Fake(matches))
    def test_service_error_fails_closed(self):
        class Broken:
            def get(self,*args,**kwargs): raise requests.Timeout()
        with self.assertRaises(AddressLookupError):
            find_county('5050 W Tennessee St','Tallahassee','FL','32399',session=Broken())
