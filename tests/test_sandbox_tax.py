import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo
from florida_address_reference import AddressError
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
        with patch('sandbox_tax.lookup_reference',return_value={'county':'MIAMI-DADE','county_id':'086','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2026-01-01','dataset_authenticity':'fixture'}):
            self.assertEqual(sandbox_tax.quote(FL,3299,795,reference_path='fixture',now=now)['tax_cents'],287)
        with patch('sandbox_tax.lookup_reference',return_value={'county':'BROWARD','county_id':'011','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2027-01-01','dataset_authenticity':'fixture'}):
            self.assertEqual(sandbox_tax.quote(FL,7798,0,reference_path='fixture',now=now)['tax_cents'],565)
    def test_no_match_and_changed_rate_fail_closed(self):
        now=datetime(2026,12,13,tzinfo=ZoneInfo('America/New_York'))
        with patch('sandbox_tax.lookup_reference',side_effect=AddressError()):
            with self.assertRaises(sandbox_tax.TaxUnavailable): sandbox_tax.quote(FL,3299,795,reference_path='fixture',now=now)
        with patch('sandbox_tax.lookup_reference',return_value={'county':'BROWARD','county_id':'011','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2027-01-01','dataset_authenticity':'fixture'}):
            with self.assertRaises(sandbox_tax.TaxUnavailable): sandbox_tax.quote(FL,3299,795,reference_path='fixture',now=now)
    def test_2027_preorder_rate_keeps_changed_counties_blocked(self):
        now = datetime(2026, 12, 15, tzinfo=ZoneInfo('America/New_York'))
        found = {'county':'MIAMI-DADE','county_id':'086','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2026-07-01','dataset_authenticity':'fixture'}
        with patch('sandbox_tax.lookup_reference', return_value=found):
            quote = sandbox_tax.quote(FL,3299,795,reference_path='fixture',now=now,preorder_rate_year=2027)
            self.assertEqual((quote['tax_cents'], quote['rate_year'], quote['version']), (287,'2027','2026'))
        with patch('sandbox_tax.lookup_reference', return_value={**found, 'county':'BROWARD'}):
            with self.assertRaises(sandbox_tax.TaxUnavailable):
                sandbox_tax.quote(FL,3299,795,reference_path='fixture',now=now,preorder_rate_year=2027)

    def test_reference_selection_follows_order_year(self):
        from datetime import datetime
        address={'line1':'1 Main','city':'Miami','state':'FL','postal_code':'33101'}
        found={'county':'MIAMI-DADE','county_id':'086','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2026-07-01','dataset_authenticity':'fixture'}
        with patch('sandbox_tax.lookup_reference',return_value=found) as lookup:
            sandbox_tax.quote(address,3299,795,reference_path='2027.sqlite3',reference_path_2026='2026.sqlite3',now=datetime(2026,12,13,tzinfo=ZoneInfo('America/New_York')))
            self.assertEqual(lookup.call_args.args[0],'2026.sqlite3')
            sandbox_tax.quote(address,3299,795,reference_path='2027.sqlite3',reference_path_2026='2026.sqlite3',now=datetime(2027,1,20,tzinfo=ZoneInfo('America/New_York')))
            self.assertEqual(lookup.call_args.args[0],'2027.sqlite3')

    def test_out_of_state_is_explicit_sandbox_assumption(self):
        result=sandbox_tax.quote({**FL,'state':'GA'},7798,0)
        self.assertEqual(result['tax_cents'],0)
        self.assertIn('sandbox',result['basis'])
