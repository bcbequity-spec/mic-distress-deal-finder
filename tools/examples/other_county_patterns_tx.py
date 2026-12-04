"""EXAMPLE: three more ways counties publish foreclosure notices (Fort Bend, Chambers and Austin counties, Texas).

Usage:  python tools/examples/other_county_patterns_tx.py [--month YYYY-MM] [--county fort-bend,chambers] [--out data]

Shown here so you (and Claude) have a pattern to copy for your own counties:

  one PDF per sale        Fort Bend  a single file with a text layer, split into notices by page
  one PDF per notice      Chambers   files in the county's public document folder, titled by sale date
  a page of dated links   Austin     one PDF per sale date, linked from the clerk's page
  browser only            the rest   sites that refuse scripted requests or need a search session.
                                     This tool does not try to get around that. It writes a file
                                     marked "browser" with the address and steps, and you (or
                                     Claude, in a browser) read those by hand.

Every notice is screened with the same rule as harris_county_tx.py (is_candidate): company
borrowers, larger loans with no named individual, and apartment / multifamily wording are kept;
homeowner notices are discarded in memory and never written.

Output: <out>/<YYYY-MM>-<county>.json
  {county, month, sale_date, pulled_at, mode, status, reason, source, total_notices, candidates:[...]}
  status is "read", "partly read", "not reached" or "browser".
Needs: requests beautifulsoup4 pymupdf rapidocr-onnxruntime
"""
import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import fitz  # pymupdf
import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harris_county_tx import UA, is_candidate, ocr_pages, parse, sale_date, next_sale  # noqa: E402

MAX_OCR_PAGES = 150  # per county, so one huge scanned file cannot stall the weekly run
NOTICE_START = re.compile(r"notice\s+of\s+(?:substitute\s+|successor\s+)?trustee|notice\s+of\s+(?:foreclosure\s+)?sale|notice\s+of\s+non-?judicial", re.I)
SALE_VENUES = ("Eugene Heimann",)  # where the auction is held, which notices print as an address; never the property
ADDRESS = re.compile(r"\d{2,6}\s+[A-Za-z0-9 .#'-]{3,40},\s*[A-Za-z .]{3,25},\s*(?:TX|Texas)\s*7\d{4}")

COUNTIES = {
    "fort-bend": {
        "name": "Fort Bend", "mode": "pdf",
        "source": "https://www.fortbendcountytx.gov/sites/default/files/document-central/document-central/county-clerk-documents/home-page-county-clerk/research-foreclosures/{Month}-{YYYY}.pdf",
        "note": "The county posts each sale's file on or before the 20th of the month before.",
    },
    "chambers": {
        "name": "Chambers", "mode": "folder",
        "source": "https://www.chamberscountytx.gov/DocumentCenter/Index/157",
        "note": "Each notice is its own PDF, titled with the sale date.",
    },
    "austin": {
        "name": "Austin", "mode": "index",
        "source": "https://www.austincounty.com/page/austin.Foreclosure.Notices",
        "note": "One PDF per sale date, linked by date. Some months have no postings.",
    },
    "montgomery": {
        "name": "Montgomery", "mode": "browser",
        "source": "https://montgomery.tx.publicsearch.us/",
        "note": "Records search refuses scripted requests. In the browser: open the search, choose Foreclosures, filter by the sale date, open each notice.",
    },
    "galveston": {
        "name": "Galveston", "mode": "browser",
        "source": "https://www.galvestoncountytx.gov/our-county/county-clerk/foreclosure-information/property-foreclosures",
        "note": "County site refuses scripted requests. In the browser: open the folder for the sale month and read each notice PDF.",
    },
    "brazoria": {
        "name": "Brazoria", "mode": "browser",
        "source": "https://www.brazoriacountyclerktx.gov/search-records/land-vitals-assumed-names",
        "note": "Notices sit in the clerk's records search behind a disclaimer page. In the browser: 'search our records', accept the disclaimer, search Foreclosure notices by sale date.",
    },
    "liberty": {
        "name": "Liberty", "mode": "browser",
        "source": "https://www.libertycountytx.gov/page/Foreclosures",
        "note": "The county's public list stopped at August 2023. In the browser: check that page for newer months, then the clerk's records search.",
    },
    "waller": {
        "name": "Waller", "mode": "browser",
        "source": "https://www.co.waller.tx.us/page/County.Clerk",
        "note": "County site refuses scripted requests. In the browser: County Clerk page, foreclosure notices for the sale date.",
    },
}

_ocr = [None]
_ocr_used = [0]


def ocr():
    if _ocr[0] is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr[0] = RapidOCR()
    return _ocr[0]


def get(url, **kw):
    for attempt in range(3):
        try:
            return requests.get(url, headers=UA, timeout=180, **kw)
        except requests.RequestException as e:
            err = e
            time.sleep(3 + attempt * 4)
    raise err


def page_lines(pdf_bytes):
    """Text of every page as lines: the text layer where there is one, OCR where there is not."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages, skipped = [], 0
    for i, pg in enumerate(doc):
        text = pg.get_text()
        if len(text.strip()) >= 50:
            pages.append([l.strip() for l in text.splitlines() if l.strip()])
        elif _ocr_used[0] < MAX_OCR_PAGES:
            _ocr_used[0] += 1
            pages.append(ocr_pages(pdf_bytes, ocr(), (i,)))
        else:
            skipped += 1
            pages.append([])
    return pages, skipped


def split_notices(pages):
    """Group pages into notices. A page whose top looks like a notice heading starts a new one."""
    groups, cur = [], None
    for i, lines in enumerate(pages):
        head = " ".join(lines[:12])
        if NOTICE_START.search(head):
            cur = [i]
            groups.append(cur)
        elif cur is not None:
            cur.append(i)
    return groups


def screen(pdf_bytes, url, id_prefix, sale):
    """All candidate notices in one PDF. Returns (notices_found, candidates, pages_skipped)."""
    pages, skipped = page_lines(pdf_bytes)
    groups = split_notices(pages) or ([list(range(len(pages)))] if any(pages) else [])
    cands = []
    for g in groups:
        lines = [l for i in g for l in pages[i]]
        info = parse(lines)
        if not info["address"] or any(v in info["address"] for v in SALE_VENUES):
            found = [m.group(0) for m in ADDRESS.finditer(" ".join(lines))]
            info["address"] = next((f for f in found if not any(v in f for v in SALE_VENUES)), "")
        if is_candidate(info):
            first = g[0] + 1
            cands.append({"doc_id": f"{id_prefix}-p{first}", "url": f"{url}#page={first}", "sale_date": sale.strftime("%m/%d/%Y"),
                          "pages": len(g), "first_page": first, **info})
    return len(groups), cands, skipped


def pull_fort_bend(cfg, sale):
    url = cfg["source"].format(Month=sale.strftime("%B"), YYYY=sale.year)
    r = get(url)
    if r.status_code == 404 or r.content[:4] != b"%PDF":
        return {"status": "not reached", "reason": f"No file posted yet for the {sale:%B %Y} sale. {cfg['note']}", "source": url}
    n, cands, skipped = screen(r.content, url, f"FB-{sale:%Y-%m}", sale)
    return {"status": "partly read" if skipped else "read", "reason": f"{skipped} scanned pages not read" if skipped else "",
            "source": url, "total_notices": n, "candidates": cands}


def pull_chambers(cfg, sale):
    base = "https://www.chamberscountytx.gov"
    s = requests.Session()
    s.headers.update(UA)
    s.get(cfg["source"], timeout=60)
    docs, page = [], 1
    while True:
        r = s.post(base + "/Admin/DocumentCenter/Home/Document_AjaxBinding?renderMode=0&loadSource=7", timeout=60, data={
            "folderId": "157", "getDocuments": "1", "imageRepo": "false", "renderMode": "0", "loadSource": "7", "requestingModuleID": "75",
            "searchString": "", "pageNumber": str(page), "rowsPerPage": "100", "sortColumn": "DisplayName", "sortOrder": "0"})
        if not r.ok:
            return {"status": "not reached", "reason": f"Document folder returned HTTP {r.status_code}", "source": cfg["source"]}
        batch = r.json().get("Documents") or []
        docs += batch
        if len(batch) < 100 or page >= 20:
            break
        page += 1
    want = f"{sale:%B} {sale.day}, {sale.year}".lower()
    mine = [d for d in docs if re.sub(r"\s+", " ", d.get("DisplayName") or "").lower().startswith(want)]
    cands, failed, skipped = [], 0, 0
    for d in mine:
        url = base + d["URL"]
        try:
            r = s.get(url, timeout=120)
        except requests.RequestException:
            failed += 1
            continue
        if not r.ok or r.content[:4] != b"%PDF":
            failed += 1
            continue
        _, c, sk = screen(r.content, url, f"CH-{d['ID']}", sale)
        skipped += sk
        for x in c:
            x["title"] = d["DisplayName"]
        cands += c
        time.sleep(0.5)  # be polite to the county server
    partial = failed or skipped
    return {"status": "partly read" if partial else "read",
            "reason": f"{failed} notices failed to download, {skipped} scanned pages not read" if partial else "",
            "source": cfg["source"], "total_notices": len(mine), "candidates": cands}


def pull_austin(cfg, sale):
    r = get(cfg["source"])
    if not r.ok:
        return {"status": "not reached", "reason": f"Clerk page returned HTTP {r.status_code}", "source": cfg["source"]}
    want = {f"{sale:%B} {sale.day}, {sale.year}".lower(), f"{sale:%B} {sale.day} {sale.year}".lower()}
    links = []
    for a in BeautifulSoup(r.text, "html.parser").select("a[href]"):
        label = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).lower()
        if a["href"].lower().endswith(".pdf") and label in want:
            links.append(requests.compat.urljoin(cfg["source"], a["href"]))
    if not links:
        return {"status": "read", "reason": f"No file listed for the {sale:%B %-d, %Y} sale (the county lists nothing in months with no postings).",
                "source": cfg["source"], "total_notices": 0, "candidates": []}
    total, cands, skipped = 0, [], 0
    for url in dict.fromkeys(links):
        pr = get(url)
        if not pr.ok or pr.content[:4] != b"%PDF":
            return {"status": "not reached", "reason": f"Sale file would not download ({url})", "source": cfg["source"]}
        n, c, sk = screen(pr.content, url, f"AU-{sale:%Y-%m}", sale)
        total, cands, skipped = total + n, cands + c, skipped + sk
    return {"status": "partly read" if skipped else "read", "reason": f"{skipped} scanned pages not read" if skipped else "",
            "source": cfg["source"], "total_notices": total, "candidates": cands}


PULL = {"pdf": pull_fort_bend, "folder": pull_chambers, "index": pull_austin}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--month")
    ap.add_argument("--county", default=",".join(COUNTIES))
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent.parent / "data"))
    a = ap.parse_args()
    if a.month:
        y, m = map(int, a.month.split("-"))
        sale = sale_date(y, m)
    else:
        sale = next_sale()
    tag = f"{sale:%Y-%m}"
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    for key in [k.strip() for k in a.county.split(",") if k.strip()]:
        cfg = COUNTIES.get(key)
        if not cfg:
            print(f"unknown county '{key}' (choose from {', '.join(COUNTIES)})")
            continue
        _ocr_used[0] = 0
        if cfg["mode"] == "browser":
            res = {"status": "browser", "reason": cfg["note"], "source": cfg["source"]}
        else:
            try:
                res = PULL[cfg["mode"]](cfg, sale)
            except Exception as e:  # one county's site being down must not stop the others
                res = {"status": "not reached", "reason": f"{type(e).__name__}: {str(e)[:200]}", "source": cfg["source"]}
        cands = sorted(res.get("candidates", []), key=lambda c: -(c["original_amount"] or 0))
        doc = {"county": cfg["name"], "month": tag, "sale_date": sale.isoformat(),
               "pulled_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "mode": cfg["mode"],
               "status": res["status"], "reason": res.get("reason", ""), "source": res["source"],
               "total_notices": res.get("total_notices"), "candidates": cands}
        (out / f"{tag}-{key}.json").write_text(json.dumps(doc, indent=2))
        print(f"{cfg['name']}: {res['status']}" + (f", {res.get('total_notices')} notices, {len(cands)} candidates" if "total_notices" in res else "")
              + (f" ({res['reason']})" if res.get("reason") else ""), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
