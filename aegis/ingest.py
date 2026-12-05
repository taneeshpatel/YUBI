"""Content-addressed acquisition. Private source exports stay outside version control."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
import time
import urllib.request
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

WDI = "https://api.worldbank.org/v2/country/IND/indicator/FP.CPI.TOTL.ZG?date=2016:2025&format=json&per_page=100"
SOURCES = {"wdi-cpi", "nse", "amfi", "normalized", "ratings", "terms", "actions", "macro", "constituents", "benchmarks", "fund-holdings", "news"}


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def ingest(root, source, payload, origin, rights):
    if source not in SOURCES or not origin.strip() or not rights.strip() or not payload:
        raise ValueError("source, provenance, permitted use and nonempty payload required")
    root = Path(root)
    key = hashlib.sha256(payload).hexdigest()
    raw = root / source / (key + ".raw")
    manifest = raw.with_suffix(".json")
    if raw.exists() and raw.read_bytes() != payload:
        raise ValueError("stored checksum mismatch")
    if not raw.exists():
        atomic(raw, payload)
    if not manifest.exists():
        atomic(manifest, json.dumps(dict(source=source, sha256=key, bytes=len(payload),
               origin=origin, rights=rights, ingested_at=datetime.now(timezone.utc).isoformat()), indent=2).encode())
    return manifest


def quotes(source, payload):
    """Parse official legacy/UDiFF bhavcopy or AMFI NAV history export."""
    lines = payload.decode("utf-8-sig").splitlines()
    if source == "nse":
        for row in csv.DictReader(lines):
            row = {k.strip(): v.strip() for k, v in row.items() if k and v}
            symbol = row.get("ISIN") or row["ISINCode"]
            raw_day = row.get("TIMESTAMP") or row["TradDt"]
            try:
                day = date.fromisoformat(raw_day)
            except ValueError:
                day = datetime.strptime(raw_day, "%d-%b-%Y").date()
            yield symbol, day, paise(row.get("CLOSE") or row["ClsPric"])
    elif source == "amfi":
        for fields in csv.reader(lines, delimiter=";"):
            if fields and fields[0].isdigit():
                yield fields[0], datetime.strptime(fields[-1], "%d-%b-%Y").date(), paise(fields[4])
    else:
        raise ValueError("unsupported quote format")


def paise(value):
    val = Decimal(value)
    if not val.is_finite() or val <= 0:
        raise ValueError("price must be positive and finite")
    return int((val * 100).to_integral_value())


def fetch_cpi():
    for attempt in range(3):
        try:
            with urllib.request.urlopen(WDI, timeout=15) as r:
                payload = r.read()
            meta, rows = json.loads(payload)
            if not rows or not all(row["countryiso3code"] == "IND" for row in rows):
                raise ValueError("unexpected WDI response")
            return payload
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("source", choices=sorted(SOURCES))
    p.add_argument("--file", type=Path)
    p.add_argument("--origin")
    p.add_argument("--rights")
    p.add_argument("--root", default="data/private")
    args = p.parse_args()
    if args.source == "wdi-cpi" and not args.file:
        print(ingest(args.root, args.source, fetch_cpi(), WDI, "CC BY 4.0; IMF IFS via World Bank WDI"))
    elif args.file and args.origin and args.rights:
        print(ingest(args.root, args.source, args.file.read_bytes(), args.origin, args.rights))
    else:
        p.error("supply --file, --origin and --rights for local exports")


if __name__ == "__main__":
    main()
