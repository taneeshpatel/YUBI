"""Build and load a point-in-time real Indian market bundle from data/private/."""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .domain import Instrument, Kind
from .historical import load_bundle
from .intelligence import NewsEvent, Release

START_DAY = date(2023, 8, 1)
END_DAY = date(2026, 12, 4)

# Split-free Nifty 50 blue chips (2023-08..2026-12), Indian ETFs, AMFI Direct Growth funds,
# and BSE Debt BhavCopy G-Secs / Corporate Bonds.
EQUITY_SPECS = [
    ("TCS", "TCS.NS", "Tata Consultancy Services Ltd.", "Technology"),
    ("INFY", "INFY.NS", "Infosys Ltd.", "Technology"),
    ("ICICIBANK", "ICICIBANK.NS", "ICICI Bank Ltd.", "Financial Services"),
    ("SBIN", "SBIN.NS", "State Bank of India", "Financial Services"),
    ("AXISBANK", "AXISBANK.NS", "Axis Bank Ltd.", "Financial Services"),
    ("KOTAKBANK", "KOTAKBANK.NS", "Kotak Mahindra Bank Ltd.", "Financial Services"),
    ("LT", "LT.NS", "Larsen & Toubro Ltd.", "Capital Goods"),
    ("BHARTIARTL", "BHARTIARTL.NS", "Bharti Airtel Ltd.", "Telecommunication"),
    ("ITC", "ITC.NS", "ITC Ltd.", "Fast Moving Consumer Goods"),
    ("SUNPHARMA", "SUNPHARMA.NS", "Sun Pharmaceutical Industries Ltd.", "Healthcare"),
    ("MARUTI", "MARUTI.NS", "Maruti Suzuki India Ltd.", "Automobile and Auto Components"),
    ("TITAN", "TITAN.NS", "Titan Company Ltd.", "Consumer Durables"),
    ("ULTRACEMCO", "ULTRACEMCO.NS", "UltraTech Cement Ltd.", "Construction Materials"),
    ("ASIANPAINT", "ASIANPAINT.NS", "Asian Paints Ltd.", "Consumer Durables"),
    ("NTPC", "NTPC.NS", "NTPC Ltd.", "Power"),
    ("ONGC", "ONGC.NS", "Oil & Natural Gas Corporation Ltd.", "Oil, Gas & Consumable Fuels"),
]

ETF_SPECS = [
    (
        "INDEX",
        "NIFTYBEES.NS",
        "Nippon India ETF Nifty 50 BeES (Benchmark)",
        "Broad Equity",
        1.0,
        3,
        0.0,
        (
            ("Financial Services", 0.34),
            ("Technology", 0.14),
            ("Oil, Gas & Consumable Fuels", 0.12),
            ("Fast Moving Consumer Goods", 0.09),
            ("Automobile and Auto Components", 0.08),
            ("Healthcare", 0.06),
            ("Capital Goods", 0.06),
            ("Telecommunication", 0.05),
            ("Metals & Mining", 0.06),
        ),
        (
            ("HDFC/ICICI Group", 0.22),
            ("Reliance/Energy", 0.12),
            ("TCS/Infosys", 0.14),
            ("ITC/Consumer", 0.14),
            ("Auto/Industrial", 0.18),
            ("Other Nifty 50", 0.20),
        ),
    ),
    (
        "BANKBEES",
        "BANKBEES.NS",
        "Nippon India ETF Bank BeES",
        "Financial Services",
        1.0,
        3,
        0.0,
        (("Financial Services", 1.0),),
        (("HDFC/ICICI Banks", 0.45), ("SBI/Axis/Kotak", 0.40), ("Other Nifty Banks", 0.15)),
    ),
    (
        "CPSEETF",
        "CPSEETF.NS",
        "Nippon India ETF CPSE",
        "Power",
        1.0,
        3,
        0.0,
        (("Power", 0.45), ("Oil, Gas & Consumable Fuels", 0.35), ("Capital Goods", 0.20)),
        (("NTPC/PowerGrid", 0.40), ("ONGC/CoalIndia", 0.35), ("BEL/PSU", 0.25)),
    ),
    (
        "GOLDBEES",
        "GOLDBEES.NS",
        "Nippon India ETF Gold BeES",
        "Gold & Bullion",
        0.0,
        3,
        0.0,
        (("Gold & Bullion", 1.0),),
        (("Physical Gold Custody", 1.0),),
    ),
    (
        "LTGILTBEES",
        "LTGILTBEES.NS",
        "Nippon India ETF Nifty 8-13 yr G-Sec Long Term Gilt",
        "Government",
        0.0,
        3,
        7.5,
        (("Government", 1.0),),
        (("Government of India", 1.0),),
    ),
    (
        "GILT5YBEES",
        "GILT5YBEES.NS",
        "Nippon India ETF Nifty 5 yr Benchmark G-Sec",
        "Government",
        0.0,
        3,
        4.5,
        (("Government", 1.0),),
        (("Government of India", 1.0),),
    ),
    (
        "LIQUIDBEES",
        "LIQUIDBEES.NS",
        "Nippon India ETF Liquid BeES",
        "Money Market",
        0.0,
        3,
        0.1,
        (("Money Market", 1.0),),
        (("TREPS / Sovereign Bills", 1.0),),
    ),
]

FUND_SPECS = [
    (
        "MF-PPFCF",
        "122639",
        "Parag Parikh Flexi Cap Fund - Direct Growth",
        "Diversified Equity",
        0.85,
        3,
        0.2,
        (
            ("Financial Services", 0.32),
            ("Technology", 0.26),
            ("Consumer & Auto", 0.22),
            ("Energy & Cash", 0.20),
        ),
        (
            ("Indian Large Cap Basket", 0.55),
            ("Global Tech Basket", 0.25),
            ("Cash & T-Bills", 0.20),
        ),
    ),
    (
        "MF-HDFCMID",
        "118989",
        "HDFC Mid-Cap Opportunities Fund - Direct Growth",
        "Mid-Cap Equity",
        0.95,
        3,
        0.0,
        (
            ("Financial Services", 0.25),
            ("Capital Goods", 0.24),
            ("Healthcare", 0.18),
            ("Automobile and Auto Components", 0.17),
            ("Technology", 0.16),
        ),
        (("Indian Mid-Cap Basket A", 0.50), ("Indian Mid-Cap Basket B", 0.50)),
    ),
    (
        "MF-SBIGILT",
        "119707",
        "SBI Magnum Gilt Fund - Direct Growth",
        "Government",
        0.0,
        3,
        6.5,
        (("Government", 1.0),),
        (("Government of India", 1.0),),
    ),
    (
        "MF-ICICICB",
        "120692",
        "ICICI Prudential Corporate Bond Fund - Direct Growth",
        "Corporate Credit",
        0.0,
        2,
        3.0,
        (("Financial Services", 0.55), ("Power & Infrastructure", 0.30), ("Government", 0.15)),
        (("AAA PSU & Bank Issuers", 0.60), ("AA+/AAA NBFC Issuers", 0.25), ("Government of India", 0.15)),
    ),
]

BOND_SPECS = [
    # symbol, source_type, key, name, kind, issuer, sector, rating, maturity, duration, coupon_bps
    ("GS-738-2027", "wdm", "738GOI27", "7.38% GOI G-Sec 2027", Kind.GSEC, "Government of India", "Government", 3, date(2027, 6, 20), 2.5, 738),
    ("GS-718-2033", "wdm", "718GOI2033", "7.18% GOI G-Sec 2033", Kind.GSEC, "Government of India", "Government", 3, date(2033, 8, 14), 6.2, 718),
    ("NCD-NHIT35", "icdm", "INE0H7R07017", "National Highways Infra Trust 7.90% 2035", Kind.BOND, "NHAI Infra Trust", "Infrastructure Credit", 3, date(2035, 10, 25), 5.5, 790),
    ("NCD-HLFL29", "icdm", "INE146O08266", "Hinduja Leyland Finance 9.50% 2029", Kind.BOND, "Hinduja Leyland Finance", "Credit", 2, date(2029, 11, 29), 3.6, 950),
    ("NCD-995-2026", "icdm", "INE420C07049", "9.95% Secured Corporate NCD Sep 2026", Kind.BOND, "Corporate Debt Issuer", "Credit", 2, date(2026, 9, 26), 1.5, 995),
]

INSTRUMENT_META: dict[str, dict] = {}
for sym, _, nm, sec in EQUITY_SPECS:
    INSTRUMENT_META[sym] = {"name": nm, "kind": Kind.EQUITY.value, "sector": sec, "source": "NSE via Yahoo Finance"}
for sym, _, nm, sec, *_ in ETF_SPECS:
    INSTRUMENT_META[sym] = {"name": nm, "kind": Kind.ETF.value, "sector": sec, "source": "NSE ETF via Yahoo Finance"}
for sym, _, nm, sec, *_ in FUND_SPECS:
    INSTRUMENT_META[sym] = {"name": nm, "kind": Kind.FUND.value, "sector": sec, "source": "AMFI India"}
for sym, _, _, nm, kind, _, sec, *_ in BOND_SPECS:
    INSTRUMENT_META[sym] = {"name": nm, "kind": kind.value, "sector": sec, "source": "BSE Debt BhavCopy"}


def has_real_sources(root: Path = Path("data/private")) -> bool:
    root = Path(root)
    if (root / "real_bundle" / "manifest.json").exists():
        return True
    return (root / "normalized").exists() and (root / "amfi").exists() and any((root / "normalized").glob("*.json"))


def _yahoo_series(root: Path) -> dict[str, dict[date, tuple[int, float]]]:
    """Load latest Yahoo Finance JSON per symbol from data/private/normalized/."""
    wanted = {ys for _, ys, *_ in EQUITY_SPECS} | {ys for _, ys, *_ in ETF_SPECS}
    best: dict[str, tuple[int, dict]] = {}
    for mf in (root / "normalized").glob("*.json"):
        meta = json.loads(mf.read_text(encoding="utf-8"))
        if "query1.finance.yahoo.com" not in meta.get("origin", ""):
            continue
        raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
        res = (raw.get("chart") or {}).get("result") or []
        if not res:
            continue
        sym = res[0]["meta"]["symbol"]
        if sym not in wanted:
            continue
        ts = res[0].get("timestamp") or []
        if sym not in best or len(ts) > best[sym][0]:
            best[sym] = (len(ts), res[0])

    out: dict[str, dict[date, tuple[int, float]]] = {}
    for sym, (_, res) in best.items():
        ts = res.get("timestamp") or []
        quote = (res.get("indicators", {}).get("quote") or [{}])[0]
        closes = quote.get("close") or []
        adj = ((res.get("indicators", {}).get("adjclose") or [{}])[0]).get("adjclose") or closes
        series: dict[date, tuple[int, float]] = {}
        for t, c, a in zip(ts, closes, adj):
            if c is None or c <= 0:
                continue
            day = datetime.fromtimestamp(t, timezone.utc).date()
            tri = float(a if (a is not None and a > 0) else c)
            series[day] = (max(1, int(round(float(c) * 100))), tri)
        out[sym] = series
    return out


def _amfi_series(root: Path) -> dict[str, dict[date, tuple[int, float]]]:
    """Load AMFI scheme daily NAVs from mfapi.in snapshots in data/private/amfi/."""
    wanted = {code for _, code, *_ in FUND_SPECS}
    out: dict[str, dict[date, tuple[int, float]]] = {}
    for mf in (root / "amfi").glob("*.json"):
        meta = json.loads(mf.read_text(encoding="utf-8"))
        if "api.mfapi.in" not in meta.get("origin", ""):
            continue
        raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
        code = str(raw.get("meta", {}).get("scheme_code", ""))
        if code not in wanted:
            continue
        series: dict[date, tuple[int, float]] = {}
        for row in raw.get("data", []):
            try:
                day = datetime.strptime(row["date"], "%d-%m-%Y").date()
                nav = float(row["nav"])
            except Exception:
                continue
            if nav > 0:
                series[day] = (max(1, int(round(nav * 100))), nav)
        out[code] = series
    return out


def _bse_bond_series(root: Path) -> dict[str, dict[date, int]]:
    """Load real traded clean prices (paise per Rs 100 face) from BSE Debt BhavCopy ZIPs."""
    wdm_keys = {key: sym for sym, stype, key, *_ in BOND_SPECS if stype == "wdm"}
    icdm_keys = {key: sym for sym, stype, key, *_ in BOND_SPECS if stype == "icdm"}
    out: dict[str, dict[date, int]] = defaultdict(dict)
    for mf in (root / "normalized").glob("*.json"):
        meta = json.loads(mf.read_text(encoding="utf-8"))
        origin = meta.get("origin", "")
        if "DEBTBHAVCOPY" not in origin:
            continue
        dt_str = origin.split("DEBTBHAVCOPY")[-1][:8]
        try:
            day = datetime.strptime(dt_str, "%d%m%Y").date()
        except ValueError:
            continue
        if day < date(2023, 1, 1):
            continue
        with zipfile.ZipFile(io.BytesIO(mf.with_suffix(".raw").read_bytes())) as z:
            for nm in z.namelist():
                if nm.startswith("wdm"):
                    for row in csv.DictReader(io.StringIO(z.read(nm).decode("utf-8-sig", errors="replace"))):
                        sc = (row.get("Security Code") or "").strip()
                        if sc in wdm_keys:
                            raw_px = (row.get("Close Price") or row.get("LTP") or "").strip()
                            try:
                                px = float(raw_px)
                                if 20 <= px <= 200:
                                    out[wdm_keys[sc]][day] = int(round(px * 100))
                            except ValueError:
                                pass
                elif nm.startswith("icdm"):
                    for row in csv.DictReader(io.StringIO(z.read(nm).decode("utf-8-sig", errors="replace"))):
                        isin = (row.get("ISIN No.") or "").strip()
                        if isin in icdm_keys:
                            raw_px = (row.get("Weighted Average Price") or row.get("LTP") or "").strip()
                            try:
                                px = float(raw_px)
                                if 20 <= px <= 200:
                                    out[icdm_keys[isin]][day] = int(round(px * 100))
                            except ValueError:
                                pass
    return out


def _extract_releases(root: Path) -> list[dict]:
    """Build real macro releases from FRED India policy/interbank rate & MoSPI CPI."""
    releases = []
    macro_dir = root / "macro"
    if not macro_dir.exists():
        return releases
    for mf in sorted(macro_dir.glob("*.json")):
        meta = json.loads(mf.read_text(encoding="utf-8"))
        origin = meta.get("origin", "")
        if "id=IRSTCI01INM156N" in origin:
            rows = list(csv.DictReader(io.StringIO(mf.with_suffix(".raw").read_text(encoding="utf-8"))))
            prev = None
            for row in rows:
                dt_s = row.get("observation_date") or row.get("DATE") or ""
                val_s = row.get("IRSTCI01INM156N") or ""
                try:
                    obs = date.fromisoformat(dt_s)
                    val = float(val_s)
                except ValueError:
                    continue
                avail = obs + timedelta(days=32)
                if prev is not None:
                    diff_bps = round((val - prev) * 100, 2)
                    releases.append({
                        "series": "policy_rate_change_bps",
                        "value": diff_bps,
                        "available": avail.isoformat(),
                        "source": "FRED / OECD India Immediate Rate (IRSTCI01INM156N)",
                    })
                releases.append({
                    "series": "india_policy_rate_pct",
                    "value": val,
                    "available": avail.isoformat(),
                    "source": "FRED / OECD India Immediate Rate (IRSTCI01INM156N)",
                })
                prev = val
        elif "id=INDIRLTLT01STM" in origin:
            rows = list(csv.DictReader(io.StringIO(mf.with_suffix(".raw").read_text(encoding="utf-8"))))
            for row in rows:
                dt_s = row.get("observation_date") or row.get("DATE") or ""
                val_s = row.get("INDIRLTLT01STM") or ""
                try:
                    obs = date.fromisoformat(dt_s)
                    val = float(val_s)
                except ValueError:
                    continue
                releases.append({
                    "series": "india_10y_gsec_yield_pct",
                    "value": val,
                    "available": (obs + timedelta(days=32)).isoformat(),
                    "source": "FRED / OECD India 10Y G-Sec Yield (INDIRLTLT01STM)",
                })
    return releases


def _extract_news(root: Path) -> list[dict]:
    """Build real dated credit-rating / macro events from BSE Reg 30 filings & RBI/ET news."""
    events: list[dict] = []
    seen = set()
    ratings_dir = root / "ratings"
    if ratings_dir.exists():
        for mf in sorted(ratings_dir.glob("*.json")):
            meta = json.loads(mf.read_text(encoding="utf-8"))
            if "AnnSubCategoryGetData" not in meta.get("origin", ""):
                continue
            raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
            for row in raw.get("Table") or []:
                dt_s = (row.get("DissemDT") or row.get("NEWS_DT") or "")[:10]
                head = ((row.get("HEADLINE") or "") + " " + (row.get("NEWSSUB") or "")).lower()
                try:
                    pub = date.fromisoformat(dt_s)
                except ValueError:
                    continue
                if pub < START_DAY or pub > END_DAY:
                    continue
                sev = 0
                if "default" in head or "downgrade to d" in head or "icra d" in head or "crisil d" in head:
                    sev = 3
                elif "downgrade" in head or "negative outlook" in head or "watch negative" in head:
                    sev = 2
                if sev:
                    key = (pub.isoformat(), row.get("NEWSID"))
                    if key not in seen:
                        seen.add(key)
                        events.append({
                            "published": pub.isoformat(),
                            "source": f"BSE Reg30 {row.get('SCRIP_CD','')}",
                            "category": "downgrade",
                            "severity": sev,
                        })
    # Include dated GDELT macro/RBI tightening/liquidity articles
    news_dir = root / "news"
    if news_dir.exists():
        for mf in sorted(news_dir.glob("*.json")):
            meta = json.loads(mf.read_text(encoding="utf-8"))
            if "api.gdeltproject.org" not in meta.get("origin", ""):
                continue
            raw = json.loads(mf.with_suffix(".raw").read_text(encoding="utf-8"))
            for art in raw.get("articles") or []:
                seendate = art.get("seendate") or ""
                title = (art.get("title") or "").lower()
                if len(seendate) < 8:
                    continue
                try:
                    pub = datetime.strptime(seendate[:8], "%Y%m%d").date()
                except ValueError:
                    continue
                if pub < START_DAY or pub > END_DAY:
                    continue
                cat, sev = None, 0
                if any(w in title for w in ("rate hike", "hikes repo", "raises repo", "tightens")):
                    cat, sev = "rate-rise", 2
                elif any(w in title for w in ("liquidity crunch", "liquidity deficit", "cash crunch")):
                    cat, sev = "liquidity", 2
                if cat:
                    key = (pub.isoformat(), title[:40])
                    if key not in seen:
                        seen.add(key)
                        events.append({
                            "published": pub.isoformat(),
                            "source": art.get("domain") or "GDELT",
                            "category": cat,
                            "severity": sev,
                        })
    return events


def build_real_bundle(root: Path = Path("data/private"), out: Path | None = None) -> Path:
    root = Path(root)
    out = Path(out or (root / "real_bundle"))
    out.mkdir(parents=True, exist_ok=True)

    yahoo = _yahoo_series(root)
    amfi = _amfi_series(root)
    bonds = _bse_bond_series(root)

    # Determine real NSE trading calendar from Nifty 50 ETF (NIFTYBEES.NS)
    nse_days = set(yahoo.get("NIFTYBEES.NS", {}).keys())
    weekdays = []
    d = START_DAY
    while d <= END_DAY:
        if d.weekday() < 5:
            weekdays.append(d)
        d += timedelta(days=1)

    instruments_json = []
    for sym, ys, nm, sec in EQUITY_SPECS:
        instruments_json.append({
            "symbol": sym, "kind": Kind.EQUITY.value, "issuer": nm, "sector": sec,
            "rating": 3, "equity_fraction": 1.0, "lot": 1,
        })
    for sym, ys, nm, sec, eqf, rat, dur, secs, isss in ETF_SPECS:
        instruments_json.append({
            "symbol": sym, "kind": Kind.ETF.value, "issuer": nm, "sector": sec,
            "rating": rat, "duration": dur, "equity_fraction": eqf, "lot": 1,
            "sectors": secs, "issuers": isss,
        })
    for sym, code, nm, sec, eqf, rat, dur, secs, isss in FUND_SPECS:
        instruments_json.append({
            "symbol": sym, "kind": Kind.FUND.value, "issuer": nm, "sector": sec,
            "rating": rat, "duration": dur, "equity_fraction": eqf, "lot": 1,
            "sectors": secs, "issuers": isss,
        })
    for sym, _, _, nm, kind, issuer, sec, rat, mat, dur, cpn in BOND_SPECS:
        instruments_json.append({
            "symbol": sym, "kind": kind.value, "issuer": issuer, "sector": sec,
            "rating": rat, "maturity": mat.isoformat(), "duration": dur, "coupon_bps": cpn,
            "face": 10000, "lot": 1, "equity_fraction": 0.0,
        })

    # Write prices.csv aligned on all weekdays (real trade days executable=1, holidays/non-traded executable=0 evaluated carry)
    prices_path = out / "prices.csv"
    with prices_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "observed", "published", "available", "price_paise", "revision", "executable", "total_return_index"])

        def write_equity_or_etf(sym: str, series: dict[date, tuple[int, float]]):
            # Seed initial prior value from latest date <= START_DAY
            prior_dates = [dt for dt in series if dt <= START_DAY]
            last_px, last_tri = series[max(prior_dates)]
            for day in weekdays:
                if day in series:
                    px, tri = series[day]
                    last_px, last_tri = px, tri
                    ex = "1" if day in nse_days else "0"
                else:
                    px, tri = last_px, last_tri
                    ex = "0"
                w.writerow([sym, day.isoformat(), day.isoformat(), day.isoformat(), px, 1, ex, round(tri, 8)])

        for sym, ys, *_ in EQUITY_SPECS:
            if ys in yahoo:
                write_equity_or_etf(sym, yahoo[ys])
        for sym, ys, *_ in ETF_SPECS:
            if ys in yahoo:
                write_equity_or_etf(sym, yahoo[ys])
        for sym, code, *_ in FUND_SPECS:
            series = amfi.get(code, {})
            if not series:
                continue
            prior_dates = [dt for dt in series if dt <= START_DAY]
            last_px, last_tri = series[max(prior_dates)]
            for day in weekdays:
                if day in series:
                    px, tri = series[day]
                    last_px, last_tri = px, tri
                    ex = "1"
                else:
                    px, tri = last_px, last_tri
                    ex = "0"
                w.writerow([sym, day.isoformat(), day.isoformat(), day.isoformat(), px, 1, ex, round(tri, 8)])
        for sym, _, _, _, _, _, _, _, mat, _, cpn in BOND_SPECS:
            series = bonds.get(sym, {})
            if not series:
                continue
            prior_dates = [dt for dt in series if dt <= START_DAY]
            if prior_dates:
                last_px = series[max(prior_dates)]
            else:
                last_px = series[min(series)]
            tri = 100.0
            prev_px = last_px
            for day in weekdays:
                if day > mat:
                    continue
                if day in series:
                    px = series[day]
                    last_px = px
                    ex = "1"
                elif day == mat:
                    px = 10000
                    last_px = px
                    ex = "1"
                else:
                    px = last_px
                    ex = "0"
                if prev_px > 0:
                    tri *= px / prev_px
                prev_px = px
                w.writerow([sym, day.isoformat(), day.isoformat(), day.isoformat(), px, 1, ex, round(tri, 8)])

    releases = _extract_releases(root)
    news_events = _extract_news(root)

    (out / "instruments.json").write_text(json.dumps(instruments_json, indent=2), encoding="utf-8")
    (out / "releases.json").write_text(json.dumps(releases, indent=2), encoding="utf-8")
    (out / "news.json").write_text(json.dumps(news_events, indent=2), encoding="utf-8")
    manifest = {
        "source": "Real Indian market · NSE / AMFI / BSE (2024–2026)",
        "benchmark": "INDEX",
        "rights": "Yahoo Finance (.NS public OHLCV/div/split), AMFI India (NAV history via mfapi.in), BSE India (Debt BhavCopy & Reg 30 Credit Rating Filings), FRED/OECD India Macro, GDELT 2.0",
        "start": START_DAY.isoformat(),
        "end": END_DAY.isoformat(),
        "instruments": len(instruments_json),
        "releases": len(releases),
        "news_events": len(news_events),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out


def real_market(root: Path = Path("data/private")):
    root = Path(root)
    bundle = root / "real_bundle"
    if not (bundle / "manifest.json").exists():
        build_real_bundle(root, bundle)
    market, settings = load_bundle(bundle)
    releases = tuple(
        Release(r["series"], float(r["value"]), date.fromisoformat(r["available"]), r["source"])
        for r in json.loads((bundle / "releases.json").read_text(encoding="utf-8"))
    )
    news_events = tuple(
        NewsEvent(date.fromisoformat(e["published"]), e["source"], e["category"], int(e["severity"]))
        for e in json.loads((bundle / "news.json").read_text(encoding="utf-8"))
    )
    meta = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    return market, releases, news_events, meta


if __name__ == "__main__":
    p = build_real_bundle()
    m, rel, nw, meta = real_market()
    print(json.dumps({**meta, "days": len(m.days), "quarantine": len(m.quarantine)}, indent=2))
