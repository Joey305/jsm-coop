import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo
from florida_address_reference import AddressError
import production_tax

ADDRESS={'line1':'1 Main St','city':'Miami','state':'FL','postal_code':'33101','country':'US'}
REVIEW={'policy':'collect_florida','evidence':'documented test review','reviewed_at':'2026-12-01'}
FOUND={'county':'MIAMI-DADE','county_id':'086','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2026-07-01','dataset_authenticity':'fixture'}

class ProductionTaxTests(unittest.TestCase):
    def test_unreviewed_and_unmatched_addresses_fail_closed(self):
        now=datetime(2026,12,15,tzinfo=ZoneInfo('America/New_York'))
        with self.assertRaises(production_tax.TaxUnavailable):
            production_tax.quote(ADDRESS,3299,795,review=None,reference_path='x',reference_path_2026='y',now=now)
        with patch('production_tax.lookup',side_effect=AddressError()):
            with self.assertRaises(production_tax.TaxUnavailable):
                production_tax.quote(ADDRESS,3299,795,review=REVIEW,reference_path='x',reference_path_2026='y',now=now)

    def test_delivery_year_reference_and_rate_apply_to_december_preorders(self):
        now=datetime(2026,12,15,tzinfo=ZoneInfo('America/New_York'))
        with patch('production_tax.lookup',return_value=FOUND) as lookup:
            quote=production_tax.quote(ADDRESS,3299,795,review=REVIEW,reference_path='x',reference_path_2026='y',now=now)
            self.assertEqual((quote['tax_cents'],quote['version'],quote['rate_year']), (287,'2026','2027'))
            self.assertEqual(lookup.call_args.args[0], 'x')
            self.assertEqual(lookup.call_args.args[2].isoformat(), '2027-01-01')
            next_year = production_tax.quote(ADDRESS,3299,795,review=REVIEW,reference_path='x',reference_path_2026='y',now=datetime(2027,1,15,tzinfo=ZoneInfo('America/New_York')))
            self.assertEqual((next_year['tax_cents'],next_year['version'],next_year['rate_year']), (287,'2027','2027'))
        with patch('production_tax.lookup',return_value={**FOUND,'county':'BROWARD'}):
            broward = production_tax.quote(ADDRESS,3299,795,review=REVIEW,reference_path='x',reference_path_2026='y',now=now)
            self.assertEqual((broward['tax_cents'],broward['jurisdiction']), (297,'Broward, FL'))

    def test_out_of_state_requires_documented_no_collection_review(self):
        address={**ADDRESS,'state':'GA'}
        with self.assertRaises(production_tax.TaxUnavailable):
            production_tax.quote(address,3299,795,review={'policy':'hold','evidence':'x','reviewed_at':'today'},reference_path='',reference_path_2026='')
        result=production_tax.quote(address,3299,795,review={'policy':'no_collection','evidence':'review','reviewed_at':'today'},reference_path='',reference_path_2026='')
        self.assertEqual(result['tax_cents'],0)
        self.assertNotIn('sandbox',str(result).lower())

if __name__ == '__main__': unittest.main()
