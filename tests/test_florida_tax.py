from datetime import date
from decimal import Decimal
import unittest
from florida_tax import VerifiedFloridaRate, calculate_tax

class FloridaTaxTests(unittest.TestCase):
    def test_required_shipping_is_taxed_and_rounded(self):
        rate=VerifiedFloridaRate('Example',Decimal('0.07'),date(2026,1,1),date(2026,12,31),'test data')
        self.assertEqual(calculate_tax(3200,795,rate,date(2026,12,13)),280)
        self.assertEqual(calculate_tax(8400,0,rate,date(2026,12,13)),588)
    def test_unverified_or_expired_rates_fail_closed(self):
        rate=VerifiedFloridaRate('Example',Decimal('0.07'),date(2026,1,1),date(2026,12,31),'test data')
        with self.assertRaises(ValueError): calculate_tax(3200,795,rate,date(2027,1,1))
        with self.assertRaises(ValueError): calculate_tax(3200,795,None,date(2026,12,13))
        with self.assertRaises(ValueError): calculate_tax(500001,0,rate,date(2026,12,13))
