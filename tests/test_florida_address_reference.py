import csv
import io
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from florida_address_reference import AddressError, import_master, lookup, norm
from sandbox_tax import RATES_2027

FIELDS=['NUMBER','PREDIR','STNAME','STSUFFIX','POSTDIR','UNITTYPE','UNITNUM','MAILCITY','ZIP','ZIP+4','COUNTY','COUNTYID','EFFDATE']

class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.zip=Path(self.tmp.name)/'master.zip'; self.db=Path(self.tmp.name)/'reference.sqlite3'
        with zipfile.ZipFile(self.zip,'w') as archive:
            for name in RATES_2027:
                county=norm(name); buf=io.StringIO(newline=''); writer=csv.DictWriter(buf,fieldnames=FIELDS); writer.writeheader()
                writer.writerow({'NUMBER':'100','STNAME':'MAIN','STSUFFIX':'ST','MAILCITY':'EXAMPLE','ZIP':'32000','ZIP+4':'1234','COUNTY':county,'COUNTYID':county,'EFFDATE':'01/01/2027'})
                archive.writestr(county+'_2027-01-01.csv',buf.getvalue())
        import_master(self.zip,self.db,'2027-01-01')
    def test_ambiguous_counties_are_not_guessed(self):
        address={'line1':'100 Main St','city':'Example','postal_code':'32000'}
        with self.assertRaises(AddressError): lookup(self.db,address,date(2027,1,2))
    def test_fixture_unique_match_and_date_guard(self):
        import sqlite3
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM addresses WHERE county != 'ALACHUA'")
        address={'line1':'100 Main St','city':'Example','postal_code':'32000-1234'}
        self.assertEqual(lookup(self.db,address,date(2027,1,2))['county'],'ALACHUA')
        for changed in ({**address,'line1':'101 Main St'},{**address,'postal_code':'32000-9999'}):
            with self.assertRaises(AddressError): lookup(self.db,changed,date(2027,1,2))
        with self.assertRaises(AddressError): lookup(self.db,address,date(2026,12,13))
        with self.assertRaises(AddressError): lookup(self.db,address,date(2028,1,1))
    def test_city_alias_requires_matching_street_and_unambiguous_county(self):
        import sqlite3
        address={'line1':'100 Main St','city':'Alternate','postal_code':'32000'}
        with self.assertRaises(AddressError): lookup(self.db,address,date(2027,1,2))
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM addresses WHERE county != 'ALACHUA'")
        self.assertEqual(lookup(self.db,address,date(2027,1,2))['county'],'ALACHUA')
        with self.assertRaises(AddressError):
            lookup(self.db,{**address,'line1':'101 Main St'},date(2027,1,2))

    def test_unit_specific_records_do_not_fall_back_to_other_units(self):
        import sqlite3
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM addresses WHERE county != 'ALACHUA'")
            db.execute("INSERT INTO addresses VALUES ('100','MAIN ST','EXAMPLE','32000','1234','APT','2','BAKER','002','2027-01-01')")
        base={'line1':'100 Main St','city':'Example','postal_code':'32000-1234'}
        with self.assertRaises(AddressError): lookup(self.db,base,date(2027,1,2))
        with self.assertRaises(AddressError): lookup(self.db,{**base,'line2':'APT 3'},date(2027,1,2))
        self.assertEqual(lookup(self.db,{**base,'line2':'APT 2'},date(2027,1,2))['county'],'BAKER')

    def test_refuses_overwrite(self):
        with self.assertRaises(FileExistsError): import_master(self.zip,self.db,'2027-01-01')
