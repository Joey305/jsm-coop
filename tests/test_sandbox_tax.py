import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo
from florida_geocoder import AddressLookupError
import sandbox_tax

FL={'line1':'1 Main St','city':'Miami','state':'FL','postal_code':'33101'}
class TaxTests(unittest.TestCase):
    def test_official_rate_tables_cover_67_counties_and_changes(self):
        self.assertEqual(len(sandbox_tax.RATES_2026),67)
        self.assertEqual(len(sandbox_tax.RATES_2027),67)
        self.assertEqual(sandbox_tax.RATES_2026['Broward'],100)
        self.assertEqual(sandbox_tax.RATES_2027['Broward'],125)
        self.assertEqual(sandbox_tax.RATES_2027['Gilchrist'],200)
    def test_two_counties_and_shipping(self):
        now=datetime(2027,1,20,tzinfo=ZoneInfo('America/New_York'))
        with patch('sandbox_tax.find_county',return_value={'county':'Miami-Dade','county_fips':'086'}):
            self.assertEqual(sandbox_tax.quote(FL,3299,795,now=now)['tax_cents'],287)
        with patch('sandbox_tax.find_county',return_value={'county':'Broward','county_fips':'011'}):
            self.assertEqual(sandbox_tax.quote(FL,7798,0,now=now)['tax_cents'],565)
    def test_no_match_and_changed_rate_fail_closed(self):
        now=datetime(2026,12,13,tzinfo=ZoneInfo('America/New_York'))
        with patch('sandbox_tax.find_county',side_effect=AddressLookupError()):
            with self.assertRaises(sandbox_tax.TaxUnavailable): sandbox_tax.quote(FL,3299,795,now=now)
        with patch('sandbox_tax.find_county',return_value={'county':'Broward','county_fips':'011'}):
            with self.assertRaises(sandbox_tax.TaxUnavailable): sandbox_tax.quote(FL,3299,795,now=now)
    def test_out_of_state_is_explicit_sandbox_assumption(self):
        result=sandbox_tax.quote({**FL,'state':'GA'},7798,0)
        self.assertEqual(result['tax_cents'],0)
        self.assertIn('sandbox',result['basis'])
