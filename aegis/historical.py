"""Read a normalized fixed-universe evaluation bundle with explicit source provenance."""
import json
from datetime import date
from pathlib import Path
from .domain import Instrument,Kind
from .market import Market,import_quotes

def load_bundle(path):
    path = Path(path)
    meta = json.loads((path/"manifest.json").read_text(encoding="utf-8"))
    if not meta["rights"] or not meta["source"] or not meta["benchmark"]:
        raise ValueError("missing provenance or benchmark")
    instruments = []
    for row in json.loads((path/"instruments.json").read_text(encoding="utf-8")):
        row["kind"]=Kind(row["kind"])
        if row.get("maturity"):
            row["maturity"]=date.fromisoformat(row["maturity"])
        instruments.append(Instrument(**row))
    market = Market(instruments,import_quotes(path/"prices.csv"))
    if market.quarantine:
        raise ValueError("invalid observations in evaluation bundle")
    return market,dict(source=meta["source"],benchmark_symbol=meta["benchmark"],sample_flows=False)
