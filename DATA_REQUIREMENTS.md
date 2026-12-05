# AEGIS historical data request

**Purpose.** Academic evaluation of simulated INR portfolios. Request daily data from 1 January 2016 through 31 December 2025, including instruments that left the universe. Use 2016–2021 for development, 2022–2023 for validation and 2024–2025 for untouched evaluation. Supply earlier history only for the initial feature lookback. Daily closing files suffice for this simulation. No customer identities, brokerage credentials or tick-by-tick order book are needed.

## What to request from NSE

| Dataset | Target and frequency | Required fields |
|---|---|---|
| Capital-market bhavcopy | Daily, up to 500 equities plus eligible ETFs | Trade date, ISIN, series, historical symbol, open/high/low/close, last price, traded quantity, traded value, trades, suspension/no-trade flag. Identify unadjusted execution prices. Include both legacy and UDiFF layouts as applicable. |
| Instrument master and universe | All effective changes, including delistings | Permanent ID, ISIN, historical issuer, sector/industry, security type, lot, listing and delisting, symbol/ISIN changes, merger successor, effective interval, publication time. Historical index membership and weights as announced. |
| Corporate actions | Every event affecting the selected universe | Security, action ID/type, announcement time, ex/record/payment/effective dates, gross cash per unit, split/bonus/merger ratios, rights terms, cancellation or revision. Include cash-in-lieu rules. |
| Total-return benchmarks | Daily, 15–20 relevant broad, sector, bond and cash indices if available | Index ID, price-vs-total-return indicator, level, timestamp, methodology changes, inception/termination, constituents with effective dates. Nifty 50 TRI is one requested equity reference. |
| Fixed-income trades and valuations | Daily, 100–200 corporate bonds and 20–50 government securities/T-bills | ISIN, trade time, quantity, price basis, clean/dirty price, accrued interest, traded yield, settlement date, bid/ask or spread where available. Identify indicative and evaluated prices separately. |
| Debt terms and issuer history | Every issue and amendment | Face value, denomination, issue/redemption price, coupon rate and frequency, coupon/payment/reset dates, day-count, record dates, maturity, optional calls/puts, security/seniority, default, recovery and payment dates. |
| Exchange filings | All releases for selected issuers | Original publication timestamp, period end, accession/document ID, revision timestamp, revenue, earnings, debt, equity, shares outstanding, dividends and currency/units. |
| Calendar and execution conventions | Each segment/year | Actual sessions, special sessions, holidays, settlement calendar, lot changes, settlement cycle changes and applicable dated fee schedules. |

Start with a small complete slice covering at least one equity, benchmark, bond, coupon and corporate action. Confirm identifiers, timestamp conventions and reconciliation before widening the universe.

The NSE report catalogue includes equity and debt archives. Its website terms restrict automated collection. Academic bulk history has an application route. Request internal processing and ask separately whether raw files, sample rows, derived features and published results can be distributed to challenge reviewers. The downloader in this project retrieves the two expressly offered educational sample archives. [Reports](https://www.nseindia.in/all-reports) · [Debt archives](https://www.nseindia.in/all-reports-debt) · [Historical product and samples](https://www.nseindia.in/static/market-data/eod-historical-data-subscription) · [Research data application](https://www.nseindia.in/research/data-seeking-form) · [Website terms](https://www.nseindia.in/static/nse-terms-of-use)

## Additional providers and fields

| Input | Source to approach | Required records |
|---|---|---|
| Fund NAVs | AMFI and AMCs | Daily NAV, scheme code and ISIN, plan/option, dealing cutoff, publication time, dividend/distribution, merger, split, closure and successor. Target 300–500 historical schemes. |
| Fund look-through and costs | Dated AMC factsheets | Holdings and percentages by ISIN/issuer/sector, cash and derivatives, expense ratio, exit-load schedule, benchmark, fund manager and change dates. Supply as-of and public release dates. |
| Macro and curves | RBI DBIE, MoSPI and permitted market reference providers | Policy rates, tenor-level G-sec yields, inflation, GDP, FX, crude and credit spreads. Include observation period, release timestamp, vintage/revision, units and methodology. |
| Credit actions | Rating agencies or licensed aggregator | Instrument/issuer, original agency scale, long/short-term rating, outlook, watch, downgrade/default/withdrawal/recovery, effective time, first publication and source. |
| News and events | Exchange announcements and licensed news providers | Unique article/event ID, publication and correction times, affected entities, factual event category, source URL, text or permitted excerpt and usage rights. |
| Execution and validation | Exchange/depository/AMC documentation and approved reference extracts | Historically applicable fees, taxes, exit loads, settlement delay, stale/illiquid flags and small known-good valuation examples. |

For each delivery, include source URL or delivery ID, retrieval timestamp, license/permission, redistribution decision, coverage dates, units, time zone, file checksum and field dictionary. Identify missing data explicitly. Give original release vintages where possible. Today's corrected series alone cannot establish what was knowable in 2024.

## Current inventory

- The user-supplied NSE daily archive passed ZIP verification. It has 52 members. The 3 December 2026 UDiFF file supplied 3,732 capital-market records and the corporate bond report supplied 143 rows. These two tables are available locally in `data/private/nse_daily.sqlite` and the market viewer. Other members are preserved as raw reports. This delivery postdates the 2024–2025 evaluation window.

- World Bank WDI India annual CPI inflation for 2016–2025 is in `data/private/wdi-cpi/`, ten observations with immutable raw JSON and provenance. It is a current vintage. No original-publication timestamps are inferred. [World Bank series and attribution](https://data.worldbank.org/indicator/FP.CPI.TOTL.ZG?locations=IN)
- The executable offline benchmark uses six fictional instruments and a weekday calendar generated from seed 17. Instrument names, prices, events and benchmark returns in this run are synthetic.
- NSE's published CM and WDM sample archive endpoints timed out during retrieval on this host. The inventory counts only verified ZIP files with checksums. A sample trade archive alone does not supply decade-long end-of-day prices, point-in-time constituents or bond terms.
- NSE historical delivery, AMFI/AMC history, TRI, vintage macro, dated ratings and news remain outstanding. Preserve supplied originals under `data/private/`. Archive a supplied file with `python -m aegis.ingest nse --file FILE --origin URL --rights "permitted use"`.
