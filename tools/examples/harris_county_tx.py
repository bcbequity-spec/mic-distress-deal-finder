"""EXAMPLE county scraper: Harris County, Texas (Houston) foreclosure postings -> possible apartment loans.

Usage:  python tools/examples/harris_county_tx.py --contact "Your Name you@email.com" [--month YYYY-MM] [--limit N] [--out data]

Every county publishes foreclosure notices its own way, so there is no one scraper for the whole
country. This file is a complete, working example for one county. Use it as the pattern when you
ask Claude to build the scraper for your county (the skill walks through it).

What it does: reads the county clerk's public foreclosure search, downloads each notice (a scanned
PDF), reads page 1 (and page 2 if needed) with OCR, and keeps every notice that could be a 10+ unit
apartment property: a company borrower (LLC/LP/LTD) at any amount, a loan of SMALL_AMOUNT+ with no
named individual borrower, any loan of MIN_AMOUNT+, or apartment / multifamily / units / commercial
mortgage wording. Notices with an individual borrower and only home-loan wording are discarded in
memory and never written, so homeowners' notices are not collected.

Texas specifics: sales are the first Tuesday of the month (first Wednesday when that is Jan 1 or
Jul 4), and notices must be posted at least 21 days before. Other states differ.

Output: <out>/<YYYY-MM>.json  {month, pulled_at, total_notices, candidates:[...]}
Needs: requests beautifulsoup4 pymupdf rapidocr-onnxruntime
"""
import argparse
import datetime as dt
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fitz  # pymupdf
import requests
from bs4 import BeautifulSoup
from rapidocr_onnxruntime import RapidOCR

BASE = "https://www.cclerk.hctx.net/applications/websearch/"
SEARCH = BASE + "FRCL_R.aspx"
P = "ctl00$ContentPlaceHolder1$"
MIN_AMOUNT = 2_000_000   # any borrower
SMALL_AMOUNT = 400_000   # roughly a 10-unit Houston property; kept unless an individual is the borrower
STRONG = re.compile(r"apartment|multi-?family|pass-?through certificates|commercial mortgage|\bunits\b", re.I)
APT = re.compile(r"apartment|multi-?family|commercial mortgage|\bunits\b", re.I)
ENTITY = re.compile(r"\b(?:LLC|L\.L\.C\.|LP|L\.P\.|LTD|Limited Partnership|Partners|Inc|Corp(?:oration)?|Holdings|Properties|Investments|Apartments)\b", re.I)
UA = {"User-Agent": "Mozilla/5.0 (public-records research)"}  # main() adds your contact


def fields(html):
    soup = BeautifulSoup(html, "html.parser")
    f = {i.get("name"): i.get("value", "") for i in soup.select("input[name]") if i.get("type") not in ("submit", "radio", "button")}
    return soup, f


def rows_of(soup):
    out = []
    for a in soup.select("a"):
        t = a.get_text(strip=True)
        if t.startswith("FRCL-") and a.get("href", "").startswith("ViewECdocs"):
            tds = [td.get_text(strip=True) for td in a.find_parent("tr").select("td")]
            out.append({"doc_id": t, "url": BASE + a["href"], "sale_date": tds[1] if len(tds) > 1 else "", "file_date": tds[2] if len(tds) > 2 else ""})
    return out


def list_notices(year, month):
    s = requests.Session()
    s.headers.update(UA)
    soup, f = fields(s.get(SEARCH, timeout=60).text)
    f.update({P + "ddlYear": str(year), P + "rbtlDate": "SaleDate", "__EVENTTARGET": P + "ddlYear"})
    soup, f = fields(s.post(SEARCH, data=f, timeout=60).text)
    f.update({P + "ddlYear": str(year), P + "ddlMonth": str(month), P + "rbtlDate": "SaleDate", P + "btnSearch": "Search", "__EVENTTARGET": ""})
    html = s.post(SEARCH, data=f, timeout=120).text
    m = re.search(r"(\d[\d,]*) Row\(s\) Found", html)
    total = int(m.group(1).replace(",", "")) if m else 0
    seen, rows, page = set(), [], 1
    while True:
        soup, f = fields(html)
        for r in rows_of(soup):
            if r["doc_id"] not in seen:
                seen.add(r["doc_id"])
                rows.append(r)
        if len(rows) >= total:
            break
        page += 1
        f.update({"__EVENTTARGET": P + "GridView1", "__EVENTARGUMENT": f"Page${page}", P + "ddlYear": str(year), P + "ddlMonth": str(month), P + "rbtlDate": "SaleDate"})
        html = s.post(SEARCH, data=f, timeout=120).text
        if not rows_of(BeautifulSoup(html, "html.parser")):
            break
        time.sleep(0.5)  # be polite to the county server
    return total, rows, s


def ocr_pages(pdf_bytes, ocr, pages=(0,)):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    lines = []
    for i in pages:
        if i < len(doc):
            png = doc[i].get_pixmap(dpi=120).tobytes("png")
            res, _ = ocr(png)
            lines += [r[1] for r in (res or [])]
    return lines


AMOUNT = re.compile(r"(?:original|principal|face)[a-z]*?amount[a-z]*?(?:of|:)?\$?([\d,]{5,}(?:\.\d{2})?)", re.I)
AMOUNT2 = re.compile(r"amountof\$([\d,]{5,}(?:\.\d{2})?)", re.I)


def parse(lines):
    raw = " ".join(lines)
    tight = re.sub(r"\s+", "", raw)
    amt = None
    for rx in (AMOUNT, AMOUNT2):
        m = rx.search(tight)
        if m:
            n = m.group(1).rstrip(",")
            # OCR often drops the decimal point: "$147,24400" is $147,244.00.
            if re.search(r",\d{5}$", n):
                n = n[:-2] + "." + n[-2:]
            try:
                amt = float(n.replace(",", ""))
                break
            except ValueError:
                pass
    addr = next((l.strip() for l in lines[:6] if re.search(r"\d", l) and re.search(r"\bTX\b|Texas|TX\s?77", l, re.I)), "")
    lender = ""
    m = re.search(r"([A-Z][A-Za-z0-9,.&'()\- ]{3,120}?)\s*(?:,\s*)?is the (?:current )?(?:mortgagee|beneficiary|holder)", raw)
    if m:
        lender = m.group(1).strip(" ,.")
    borrower = ""
    m = re.search(r"executed by ([A-Za-z0-9,.&'()\- ]{3,120}?)(?:,| as | securing)", raw)
    if m:
        borrower = m.group(1).strip()
    hits = sorted({h.lower() for h in STRONG.findall(raw)})
    entity = bool(ENTITY.search(borrower)) if borrower else False
    return {"address": addr, "original_amount": amt, "lender": lender, "borrower": borrower, "entity_borrower": entity, "keywords": hits}


def is_candidate(info):
    """True if a parsed notice could be a 10+ unit apartment property (see the module docstring)."""
    amt = info["original_amount"]
    individual = bool(info["borrower"]) and not info["entity_borrower"]
    big = amt is not None and amt >= MIN_AMOUNT
    mid = amt is not None and amt >= SMALL_AMOUNT and not individual
    apt_words = any(APT.search(k) for k in info["keywords"])
    cmbs_words = bool(info["keywords"]) and not individual
    return big or mid or info["entity_borrower"] or apt_words or cmbs_words


def sale_date(year, month):
    """Texas foreclosure sale day: the first Tuesday, or the first Wednesday when that Tuesday is Jan 1 or Jul 4."""
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(1 - d.weekday()) % 7)
    if (d.month, d.day) in ((1, 1), (7, 4)):
        d += dt.timedelta(days=1)
    return d


def next_sale(today=None):
    """The next sale date on or after today."""
    today = today or dt.date.today()
    d = sale_date(today.year, today.month)
    if d < today:
        nxt = today.replace(day=1) + dt.timedelta(days=32)
        d = sale_date(nxt.year, nxt.month)
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--month")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent.parent / "data"))
    ap.add_argument("--contact", required=True, help="your name and email, sent to the county server so they can reach you")
    a = ap.parse_args()
    UA["User-Agent"] = f"Mozilla/5.0 (public-records research; {a.contact})"
    if a.month:
        year, month = map(int, a.month.split("-"))
    else:
        t = next_sale()
        year, month = t.year, t.month
    tag = f"{year}-{month:02d}"

    total, rows, sess = list_notices(year, month)
    print(f"{tag}: {total} notices listed, {len(rows)} collected", flush=True)
    if a.limit:
        rows = rows[: a.limit]

    def fetch(r):
        for attempt in range(3):
            try:
                resp = sess.get(r["url"], timeout=120)
                if resp.ok and resp.content[:4] == b"%PDF":
                    return r, resp.content
            except requests.RequestException:
                pass
            time.sleep(2 + attempt * 3)
        return r, None

    ocr = RapidOCR()
    cands, failed = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, (r, pdf) in enumerate(pool.map(fetch, rows), 1):
            if pdf is None:
                failed.append(r["doc_id"])
                continue
            lines = ocr_pages(pdf, ocr, (0,))
            info = parse(lines)
            if info["original_amount"] is None or info["original_amount"] >= SMALL_AMOUNT or info["entity_borrower"]:
                info = parse(lines + ocr_pages(pdf, ocr, (1,)))  # amount or wording often spills to page 2
            if is_candidate(info):
                cands.append({**r, **info, "pages": len(fitz.open(stream=pdf, filetype="pdf"))})
                print(f"  candidate {r['doc_id']}: {info['address']} ${info['original_amount']}", flush=True)
            if i % 50 == 0:
                print(f"  {i}/{len(rows)} read", flush=True)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cands.sort(key=lambda c: -(c["original_amount"] or 0))
    doc = {"month": tag, "pulled_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "total_notices": total,
           "processed": len(rows), "failed": failed, "min_amount": MIN_AMOUNT, "small_amount": SMALL_AMOUNT, "candidates": cands}
    (out / f"{tag}.json").write_text(json.dumps(doc, indent=2))
    print(f"wrote {out / (tag + '.json')}: {len(cands)} candidates, {len(failed)} failed downloads")
    return 0


if __name__ == "__main__":
    sys.exit(main())
