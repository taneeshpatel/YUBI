"""Import a user-supplied NSE daily reports ZIP into a queryable local snapshot."""
import argparse
import csv
import io
import json
import sqlite3
import zipfile
from pathlib import Path
from .ingest import ingest, paise

def read_csv(raw):
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))

def import_archive(path, root=Path("data/private")):
    data = Path(path).read_bytes()
    manifest = ingest(root,"nse",data,"https://www.nseindia.in/all-reports","User-supplied download for local project inspection")
    db = sqlite3.connect(root/"nse_daily.sqlite")
    with zipfile.ZipFile(io.BytesIO(data)) as outer, db:
        if outer.testzip():
            raise ValueError("invalid archive checksum")
        db.execute("CREATE TABLE IF NOT EXISTS quotes(day TEXT,isin TEXT,symbol TEXT,series TEXT,name TEXT,price_paise INTEGER,volume INTEGER,PRIMARY KEY(day,isin,symbol,series))")
        db.execute("CREATE TABLE IF NOT EXISTS bonds(report TEXT,symbol TEXT,series TEXT,name TEXT,price_paise INTEGER,volume INTEGER,PRIMARY KEY(report,symbol,series))")
        for name in outer.namelist():
            if name.startswith("BhavCopy_NSE_CM") and name.endswith(".csv.zip"):
                with zipfile.ZipFile(io.BytesIO(outer.read(name))) as inner:
                    for row in read_csv(inner.read(inner.namelist()[0])):
                        db.execute("INSERT OR REPLACE INTO quotes VALUES(?,?,?,?,?,?,?)",(row["TradDt"],row["ISIN"],row["TckrSymb"],row["SctySrs"],row["FinInstrmNm"],paise(row["ClsPric"]),int(row["TtlTradgVol"])))
            elif name.startswith("corpbond") and name.endswith(".csv"):
                for row in read_csv(outer.read(name)):
                    db.execute("INSERT OR REPLACE INTO bonds VALUES(?,?,?,?,?,?)",(name,row["SYMBOL"],row["SERIES"],row["SECURITY"],paise(row["CLOSE_PRICE"]),int(row["NET_TRDQTY"])))
        result = dict(files=len(outer.namelist()),quotes=db.execute("SELECT day,count(*) FROM quotes GROUP BY day").fetchall(),bond_rows=db.execute("SELECT count(*) FROM bonds").fetchone()[0],source_manifest=str(manifest))
    db.close()
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("archive")
    print(json.dumps(import_archive(p.parse_args().archive),indent=2))
