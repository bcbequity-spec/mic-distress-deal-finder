"""SEC EDGAR CMBS loan-level data -> apartment loans in your market that show distress.

Usage:  python tools/cmbs_distress.py [--market market.json] [--days 35] [--out data] [--limit N]
  --market  the market file: metro name, state, counties, zip prefixes, minimum units, your contact
  --days    look back this many days of EDGAR filings (CMBS trusts file ABS-EE monthly)
  --limit   only read the first N CMBS filings (testing)

Every SEC-registered CMBS trust (2016+ conduits: BANK, Benchmark, BMO, BBCMS, Wells Fargo, Morgan
Stanley, CSAIL, 3650R and the rest) files Form ABS-EE each month with exhibit 102: one record per
loan and property, with property type, county, units, year built, payment status, property status,
DSCR, occupancy and servicer fields. This tool reads every one filed in the window, keeps
multifamily (MF) properties in the counties listed in the market file, and flags:
  delinquent      payment status 30+ days, or a non-performing matured balloon
  foreclosure     property status "in foreclosure"
  reo             property status "REO" (lender-owned)
  special_serv    a special-servicer transfer date with no later return to the master servicer,
                  or a workout strategy code
  watch           servicer-watchlist style triggers (the official CREFC watchlist is not public):
                  NOI DSCR under 1.10x, occupancy under 80%, maturity inside 12 months, P&I
                  advances outstanding, a non-recoverability call, or a modification
It also runs EDGAR full-text search over 10-D distribution reports (which list delinquent,
specially serviced and REO loans for older pre-2016 deals that file no ABS-EE) and saves the hits
as leads to read.

It works for any US metro: the data is national, and the market file decides what is kept.
The SEC asks every automated reader to identify itself, so the market file must hold your own
name and email in "contact". The tool stops if it is blank.

Output: <out>/cmbs-<YYYY-MM-DD>.json  {market, pulled_at, filings_read, market_mf_loans, flagged:[...], legacy_leads:[...], tags_seen:[...]}
Needs: requests
"""
import argparse
import datetime as dt
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

UA = {}      # set from the market file in main()
MARKET = {}  # the loaded market file
ARCH = "https://www.sec.gov/Archives/"
NOT_CMBS = re.compile(r"vehicle|auto|lease|leasing|car |card|equipment|receivable|owner trust|student|motorcycle|honda|toyota|nissan|ford|hyundai|kia|carmax|mercedes|volkswagen|bmw|harley|world omni|santander|ally|gm financial|exeter|drive|verizon|dell|john deere|cnh|kubota|caterpillar|sequoia|residential|rmbs|home", re.I)
DELINQ = {"1": "30-59 days", "2": "60-89 days", "3": "90-120 days", "5": "matured balloon, non-performing", "6": "121+ days"}
PROP_STATUS = {"1": "in foreclosure", "2": "REO"}
_last = [0.0]


def get(url, **kw):
    """SEC fair-access: at most ~8 requests a second, retry on 429/5xx."""
    for attempt in range(4):
        wait = 0.13 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            r = requests.get(url, headers=UA, timeout=120, **kw)
            if r.status_code in (429, 500, 502, 503):
                time.sleep(5 * (attempt + 1))
                continue
            return r
        except requests.RequestException:
            time.sleep(3 * (attempt + 1))
    return None


def abs_ee_filings(days):
    """Latest ABS-EE per CIK filed in the window, from EDGAR daily form indexes."""
    today = dt.date.today()
    found = {}
    for n in range(days, -1, -1):
        d = today - dt.timedelta(days=n)
        if d.weekday() >= 5:
            continue
        q = (d.month - 1) // 3 + 1
        r = get(f"{ARCH}edgar/daily-index/{d.year}/QTR{q}/form.{d:%Y%m%d}.idx")
        if r is None or not r.ok:
            continue
        for line in r.text.splitlines():
            if not line.startswith("ABS-EE "):
                continue
            m = re.match(r"ABS-EE\s+(.+?)\s{2,}(\d+)\s+(\d{8})\s+(\S+)", line)
            if not m:
                continue
            name, cik, date, path = m.groups()
            if NOT_CMBS.search(name):
                continue
            found[cik] = {"trust": name.strip(), "cik": cik, "filed": date, "adsh": path.rsplit("/", 1)[1][:-4]}
    return list(found.values())


def ex102_url(f):
    base = f"{ARCH}edgar/data/{f['cik']}/{f['adsh'].replace('-', '')}/"
    r = get(base + "index.json")
    if r is None or not r.ok:
        return None
    for it in r.json().get("directory", {}).get("item", []):
        nm = it["name"].lower()
        if nm.endswith(".xml") and "102" in nm:
            size = int(it.get("size") or 0)
            if size > 60_000_000:  # auto/equipment deals are huge; CMBS files are a few MB
                return None
            return base + it["name"]
    return None


def strip(tag):
    return tag.rsplit("}", 1)[-1]


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def mdy(s):
    try:
        return dt.datetime.strptime(s, "%m-%d-%Y").date()
    except (TypeError, ValueError):
        return None


def read_loans(xml_bytes, tags_seen):
    root = ET.fromstring(xml_bytes)
    for a in root:
        if strip(a.tag) != "assets":
            continue
        loan, props = {}, []
        for el in a:
            t = strip(el.tag)
            if t == "property":
                props.append({strip(p.tag): (p.text or "").strip() for p in el})
                tags_seen.update(props[-1])
            else:
                loan[t] = (el.text or "").strip()
                tags_seen.add(t)
        yield loan, props


def load_market(path):
    m = json.loads(Path(path).read_text())
    contact = (m.get("contact") or "").strip()
    if "@" not in contact or "example.com" in contact:
        sys.exit(f'Add your own name and email to "contact" in {path}. The SEC requires automated readers to identify themselves.')
    m["state"] = m["state"].upper()
    m["_counties"] = {c.lower().replace(" county", "").replace(" parish", "").strip() for c in m["counties"]}
    m["_zips"] = {str(z)[:3] for z in m.get("zip_prefixes", [])}
    return m


def in_market(p):
    county = p.get("propertyCounty", "").lower().replace(" county", "").replace(" parish", "").strip()
    if p.get("propertyState", "").upper() != MARKET["state"]:
        return False
    if county:
        return county in MARKET["_counties"]
    return p.get("propertyZip", "")[:3] in MARKET["_zips"]  # some filings leave the county blank


def flags(loan, p, period_end):
    out = []
    ps = loan.get("paymentStatusLoanCode", "")
    if ps in DELINQ:
        out.append(f"delinquent: {DELINQ[ps]}")
    st = p.get("propertyStatusCode", "")
    if st == "1":
        out.append("foreclosure")
    elif st == "2":
        out.append("reo")
    tr = mdy(loan.get("mostRecentSpecialServicerTransferDate"))
    rt = mdy(loan.get("mostRecentMasterServicerReturnDate"))
    if (tr and (not rt or rt < tr)) or loan.get("workoutStrategyCode"):
        out.append("special_serv")
    watch = []
    dscr = num(p.get("mostRecentDebtServiceCoverageNetOperatingIncomePercentage"))
    if dscr is not None and 0 < dscr < 1.10:
        watch.append(f"DSCR {dscr:.2f}x")
    occ = num(p.get("mostRecentPhysicalOccupancyPercentage"))
    if occ is not None and 0 < occ < 0.80:
        watch.append(f"occupancy {occ:.0%}")
    mat = mdy(loan.get("maturityDate"))
    if mat and period_end and 0 <= (mat - period_end).days <= 365:
        watch.append(f"matures {mat:%b %Y}")
    if (num(loan.get("totalPrincipalInterestAdvancedOutstandingAmount")) or 0) > 0:
        watch.append("P&I advances outstanding")
    if loan.get("nonRecoverabilityIndicator") == "true":
        watch.append("non-recoverability")
    if loan.get("reportPeriodModificationIndicator") == "true" or loan.get("modifiedIndicator") == "true":
        watch.append("modified")
    if watch:
        out.append("watch: " + ", ".join(watch))
    return out


def legacy_leads(days):
    """10-D distribution reports mentioning the market's apartments (covers pre-2016 deals with no ABS-EE)."""
    end = dt.date.today()
    start = end - dt.timedelta(days=days)
    leads, seen = [], set()
    names = MARKET.get("search_names") or [MARKET["market"]]
    queries = [f'"{n}" "{w}"' for n in names for w in ("multifamily", "apartments")] + [f'"{MARKET["state"]}" "REO" "multifamily"']
    for q in queries:
        r = get("https://efts.sec.gov/LATEST/search-index", params={"q": q, "forms": "10-D", "dateRange": "custom", "startdt": f"{start}", "enddt": f"{end}"})
        if r is None or not r.ok:
            continue
        for h in r.json().get("hits", {}).get("hits", []):
            s = h["_source"]
            adsh, fn = h["_id"].split(":", 1)
            if h["_id"] in seen:
                continue
            seen.add(h["_id"])
            cik = (s.get("ciks") or [""])[0].lstrip("0")
            leads.append({"trust": (s.get("display_names") or [""])[0], "filed": s.get("file_date"), "query": q,
                          "url": f"{ARCH}edgar/data/{cik}/{adsh.replace('-', '')}/{fn}"})
    return leads


def main():
    ap = argparse.ArgumentParser()
    root = Path(__file__).resolve().parent.parent
    ap.add_argument("--market", default=str(root / "market.json"))
    ap.add_argument("--days", type=int, default=35)
    ap.add_argument("--min-units", type=int, help="overrides min_units in the market file")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", default=str(root / "data"))
    a = ap.parse_args()
    MARKET.update(load_market(a.market))
    UA["User-Agent"] = f"Public-records research {MARKET['contact']}"
    if a.min_units is None:
        a.min_units = int(MARKET.get("min_units", 10))
    print(f"Market: {MARKET['market']}, {MARKET['state']} ({len(MARKET['_counties'])} counties), {a.min_units}+ units", flush=True)

    filings = abs_ee_filings(a.days)
    print(f"{len(filings)} ABS-EE filers in the last {a.days} days (after dropping obvious non-CMBS)", flush=True)
    if a.limit:
        filings = filings[: a.limit]
    tags_seen, flagged, market_mf, read, skipped = set(), [], 0, 0, []
    for i, f in enumerate(filings, 1):
        url = ex102_url(f)
        if not url:
            skipped.append(f["trust"])
            continue
        r = get(url)
        if r is None or not r.ok or b"<property>" not in r.content[:200_000]:
            skipped.append(f["trust"])
            continue
        read += 1
        try:
            loans = list(read_loans(r.content, tags_seen))
        except ET.ParseError:
            skipped.append(f["trust"])
            continue
        for loan, props in loans:
            for p in props:
                if p.get("propertyTypeCode") != "MF" or not in_market(p):
                    continue
                units = num(p.get("unitsBedsRoomsNumber"))
                if units is not None and units < a.min_units:
                    continue
                market_mf += 1
                fl = flags(loan, p, mdy(loan.get("reportingPeriodEndDate")))
                if not fl:
                    continue
                flagged.append({
                    "property": p.get("propertyName"), "address": p.get("propertyAddress"), "city": p.get("propertyCity"),
                    "zip": p.get("propertyZip"), "county": p.get("propertyCounty"), "units": int(units) if units else None,
                    "units_unconfirmed": units is None, "year_built": p.get("yearBuiltNumber"),
                    "flags": fl, "trust": f["trust"], "loan_id": loan.get("assetNumber"), "filed": f["filed"],
                    "period_end": loan.get("reportingPeriodEndDate"), "original_loan": num(loan.get("originalLoanAmount")),
                    "current_balance": num(loan.get("reportPeriodEndActualBalanceAmount")), "maturity": loan.get("maturityDate"),
                    "paid_through": loan.get("paidThroughDate"), "rate": num(loan.get("reportPeriodInterestRatePercentage")),
                    "dscr_noi": num(p.get("mostRecentDebtServiceCoverageNetOperatingIncomePercentage")),
                    "occupancy": num(p.get("mostRecentPhysicalOccupancyPercentage")), "servicer": loan.get("primaryServicerName"),
                    "special_transfer": loan.get("mostRecentSpecialServicerTransferDate"), "workout": loan.get("workoutStrategyCode"),
                    "source": url,
                })
        if i % 25 == 0:
            print(f"  {i}/{len(filings)} filings checked, {len(flagged)} flagged", flush=True)

    # Pari passu notes put one property in several trusts: merge by property + address.
    merged = {}
    for x in flagged:
        k = (re.sub(r"[^a-z0-9]", "", str(x["property"]).lower()), str(x["zip"])[:5])
        if k in merged:
            m = merged[k]
            m["trusts"].append({"trust": x["trust"], "loan_id": x["loan_id"], "source": x["source"]})
            m["flags"] = list(dict.fromkeys(m["flags"] + [f for f in x["flags"] if f not in m["flags"]]))
        else:
            merged[k] = {**x, "trusts": [{"trust": x["trust"], "loan_id": x["loan_id"], "source": x["source"]}]}
    rows = sorted(merged.values(), key=lambda x: -(x["units"] or 0))

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = dt.date.today().isoformat()
    doc = {"market": MARKET["market"], "state": MARKET["state"], "pulled_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "window_days": a.days,
           "min_units": a.min_units, "filings_read": read, "filings_skipped": len(skipped), "market_mf_loans": market_mf,
           "flagged": rows, "legacy_leads": legacy_leads(a.days), "tags_seen": sorted(tags_seen)}
    (out / f"cmbs-{tag}.json").write_text(json.dumps(doc, indent=2))
    print(f"wrote {out / f'cmbs-{tag}.json'}: {read} CMBS filings, {market_mf} {MARKET['market']} apartment properties, {len(rows)} flagged, {len(doc['legacy_leads'])} 10-D leads")
    return 0


if __name__ == "__main__":
    sys.exit(main())
