"""Retrieve only the two individual sample archives published on NSE's paid historical data page."""
import io
import json
import urllib.request
import zipfile
from pathlib import Path

from .ingest import ingest

PAGE = "https://www.nseindia.in/static/market-data/eod-historical-data-subscription"
FILES = {
    "capital-market": "https://nsearchives.nseindia.com/web/sites/default/files/inline-files/Download%20Sample%20Files%20for%20CM%20%28.zip%29_0.zip",
    "wholesale-debt": "https://nsearchives.nseindia.com/content/press/Sample_WDM.zip",
}


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--sample", choices=FILES)
    selected = p.parse_args().sample
    for label,url in FILES.items():
        if selected and label != selected:
            continue
        with urllib.request.urlopen(url,timeout=90) as response:
            data = response.read()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.testzip():
                raise ValueError("failed archive CRC")
            members = z.namelist()
        path = ingest("data/private","nse",data,url,"NSE original educational sample; local inspection only")
        print(json.dumps({"sample":label,"manifest":str(path),"bytes":len(data),"members":members[:12]}),flush=True)


if __name__ == "__main__":
    main()
