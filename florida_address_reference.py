"""Import and query Florida DOR individual-address master files.

Exact matches only: there are no address ranges in the supplied master files.
The downloaded archive is untrusted until verified against DOR distribution.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path


SOURCE = 'https://pointmatch.floridarevenue.com/General/AddressFiles.aspx'
REQUIRED = {'NUMBER','PREDIR','STNAME','STSUFFIX','POSTDIR','UNITTYPE','UNITNUM','MAILCITY','ZIP','COUNTY','COUNTYID','EFFDATE'}

class AddressError(ValueError): pass


def norm(value):
    return re.sub(r'\s+', ' ', re.sub(r'[^A-Z0-9 ]', ' ', str(value or '').upper())).strip()


def key_number(value):
    value = str(value or '').strip()
    if not re.fullmatch(r'\d{1,10}',value): return ''
    return str(int(value))


def sha256(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()


def import_master(archive, target, effective_date, *, changelog=None):
    target=Path(target).expanduser().resolve()
    if target.exists(): raise FileExistsError('Refusing to overwrite an existing reference database')
    if target.name in ('jsm_commerce.sqlite3','jsm_analytics.sqlite3'):
        raise ValueError('Use a dedicated reference database')
    effective=date.fromisoformat(effective_date)
    from sandbox_tax import RATES_2027
    expected={norm(county) for county in RATES_2027}
    archive=Path(archive).expanduser().resolve()
    digest=sha256(archive)
    delta_digest=sha256(changelog) if changelog else None
    target.parent.mkdir(parents=True,exist_ok=True)
    # A failed or interrupted import is never exposed as a complete dataset.
    temp=Path(str(target)+'.importing')
    if temp.exists(): raise FileExistsError('Remove or inspect the previous incomplete import file first')
    db=sqlite3.connect(temp)
    try:
        db.executescript('''PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE addresses (number TEXT NOT NULL, street TEXT NOT NULL, city TEXT NOT NULL,
          zip TEXT NOT NULL, zip4 TEXT NOT NULL, unit_type TEXT NOT NULL, unit_num TEXT NOT NULL,
          county TEXT NOT NULL, county_id TEXT NOT NULL, row_effective TEXT NOT NULL);
        CREATE TABLE metadata (key TEXT PRIMARY KEY,value TEXT NOT NULL);''')
        total=0; invalid=0; counts={}
        with zipfile.ZipFile(archive) as z:
            files=[i for i in z.infolist() if i.filename.upper().endswith('.CSV') and '/' not in i.filename]
            if len(files)!=67: raise ValueError('Expected exactly 67 county CSV files')
            found=set()
            for member in files:
                match=re.fullmatch(r'(.+)_([0-9]{4}-[0-9]{2}-[0-9]{2})\.csv',member.filename,re.I)
                if not match or match.group(2)!=effective_date: raise ValueError('Unexpected county file name or effective date')
                county=norm(match.group(1)); found.add(county)
                if county not in expected: raise ValueError('Unrecognized county file')
                count=0; batch=[]
                with z.open(member) as raw, io.TextIOWrapper(raw,encoding='utf-8-sig',newline='') as stream:
                    reader=csv.DictReader(stream)
                    if not reader.fieldnames or not REQUIRED.issubset(set(reader.fieldnames)) or 'REASON' in reader.fieldnames:
                        raise ValueError('Not a master-address file')
                    for row in reader:
                        number=key_number(row['NUMBER'])
                        street=norm(' '.join(row[k] for k in ('PREDIR','STNAME','STSUFFIX','POSTDIR')))
                        city=norm(row['MAILCITY']); zip5=row['ZIP'].strip(); row_county=norm(row['COUNTY'])
                        try: row_date=datetime.strptime(row['EFFDATE'].strip(),'%m/%d/%Y').date().isoformat()
                        except ValueError: row_date=''
                        if not number or not street or not city or not re.fullmatch(r'\d{5}',zip5) or row_county!=county or not row_date:
                            invalid+=1; continue
                        batch.append((number,street,city,zip5,row.get('ZIP+4','').strip(),norm(row['UNITTYPE']),norm(row['UNITNUM']),row_county,row['COUNTYID'].strip(),row_date))
                        count+=1
                        if len(batch)>=5000:
                            db.executemany('INSERT INTO addresses VALUES (?,?,?,?,?,?,?,?,?,?)',batch); batch.clear()
                    if batch: db.executemany('INSERT INTO addresses VALUES (?,?,?,?,?,?,?,?,?,?)',batch)
                if not count: raise ValueError('Empty county file')
                counts[county]=count;total+=count
                print(f'{county}: {count} rows',flush=True)
            if found!=expected: raise ValueError('County coverage incomplete')
        db.execute('CREATE INDEX address_lookup ON addresses(zip,city,number,street)')
        metadata={'source':SOURCE,'archive_name':archive.name,'sha256':digest,'change_log_sha256':delta_digest,
                  'effective_from':effective.isoformat(),'effective_through':f'{effective.year}-12-31',
                  'imported_at':datetime.now(timezone.utc).isoformat(),'publication_date':None,
                  'archive_entry_dates':sorted({f'{i.date_time[0]:04d}-{i.date_time[1]:02d}-{i.date_time[2]:02d}' for i in files}),
                  'validation':'67 county files, required columns, valid rows and SQLite integrity check', 'county_counts':counts,
                  'rows':total,'invalid_rows':invalid,'archive_authenticity':'user-supplied; not independently verified against DOR'}
        db.executemany('INSERT INTO metadata VALUES (?,?)',[(k,json.dumps(v)) for k,v in metadata.items()])
        db.commit()
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise ValueError('SQLite integrity check failed')
        db.close(); db=None
        os.replace(temp,target)
        return metadata
    finally:
        if db: db.close()
        if temp.exists(): temp.unlink()


def lookup(path, address, as_of):
    path=Path(path).expanduser().resolve()
    if not path.is_file(): raise AddressError('Florida address reference unavailable')
    if not isinstance(as_of,date): raise AddressError('A valid date is required')
    line=norm(address.get('line1','')); parts=line.split(' ',1)
    if len(parts)!=2: raise AddressError('Enter a complete street address')
    number=key_number(parts[0]); street=parts[1]; city=norm(address.get('city',''))
    zipcode=str(address.get('postal_code','')).strip()
    if not number or not city or not re.fullmatch(r'\d{5}(?:-\d{4})?',zipcode): raise AddressError('Enter a complete street address, city and ZIP')
    unit=norm(address.get('line2',''))
    try:
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
            metadata={k:json.loads(v) for k,v in db.execute('SELECT key,value FROM metadata')}
            if not metadata['effective_from'] <= as_of.isoformat() <= metadata['effective_through']:
                raise AddressError('Reference dataset is not effective on this date')
            rows=db.execute('''SELECT DISTINCT county,county_id,unit_type,unit_num,zip4 FROM addresses
                WHERE zip=? AND city=? AND number=? AND street=? AND row_effective<=?''',
                (zipcode[:5],city,number,street,as_of.isoformat())).fetchall()
            # Postal city aliases can differ from the reference file. Only fall
            # back to the same house number, street and ZIP, and retain the
            # jurisdiction and unit ambiguity checks below; never use ZIP alone.
            if not rows:
                rows=db.execute('''SELECT DISTINCT county,county_id,unit_type,unit_num,zip4 FROM addresses
                    WHERE zip=? AND number=? AND street=? AND row_effective<=?''',
                    (zipcode[:5],number,street,as_of.isoformat())).fetchall()
    except (sqlite3.Error,KeyError,ValueError) as exc:
        if isinstance(exc,AddressError): raise
        raise AddressError('Florida address reference unavailable') from exc
    if len(zipcode)>5:
        rows=[r for r in rows if r[4]==zipcode[-4:]]
    if unit:
        unit_specific=[r for r in rows if r[2] or r[3]]
        if unit_specific:
            rows=[r for r in unit_specific if norm(r[2]+' '+r[3])==unit]
        else:
            rows=[r for r in rows if not r[2] and not r[3]]
    counties={(r[0],r[1]) for r in rows}
    if len(counties)!=1: raise AddressError('Address not found or jurisdiction is ambiguous')
    county,county_id=next(iter(counties))
    return {'county':county,'county_id':county_id,'source':metadata['source'],'dataset_sha256':metadata['sha256'],
            'dataset_effective':metadata['effective_from'],'dataset_authenticity':metadata['archive_authenticity']}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Import a DOR statewide master ZIP into a separate SQLite database')
    parser.add_argument('archive'); parser.add_argument('target'); parser.add_argument('--effective-date',required=True); parser.add_argument('--changelog')
    args=parser.parse_args(); print(json.dumps(import_master(args.archive,args.target,args.effective_date,changelog=args.changelog),indent=2))
