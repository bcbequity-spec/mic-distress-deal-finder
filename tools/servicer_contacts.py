#!/usr/bin/env python3
"""Who to call on a CMBS loan: the trust's special servicer, from its latest monthly report.

    python tools/servicer_contacts.py                      # every trust in the newest data/cmbs-*.json
    python tools/servicer_contacts.py <source link> ...    # or pass exh_102.xml links / trust CIK numbers

Every CMBS trust files a monthly distribution report (Form 10-D) with the SEC. Exhibit 99.1 of
that report opens with a contacts page naming the master servicer and the special servicer, with
their notice addresses, emails and sometimes phone numbers. The special servicer is the party that
handles a loan once it is in default, in foreclosure or lender-owned. This tool finds each trust's
latest 10-D and reads that page.

Output: data/servicer-contacts-<YYYY-MM-DD>.json
    {cik: {trust, report, special_servicers: [{name, emails, phones, text}], master_servicer: {...}}}

Check before relying on it:
- A trust can name more than one special servicer (one general, others for single loans). All are listed.
- A large loan split across several trusts is serviced under one "lead" trust's agreement, which
  may not be the trust the loan showed up in. If the servicer says the loan is not theirs, ask who leads.
- These are notice addresses, not the asset manager on the loan. Expect to be routed.
- A trust issued in the last month or two has no 10-D yet; it is reported as "no report filed yet".
Needs: requests
"""
import datetime as dt
import html
import json
import re
import sys
from pathlib import Path

import cmbs_distress as cd

ROOT = Path(__file__).resolve().parent.parent
ROLE = re.compile(r"^(General |Excluded )?(Master Servicer|Special Servicer|Primary Servicer|Depositor|Trustee|"
                  r"Certificate Administrator|Operating Advisor|Operating Trust Advisor|Asset Representations Reviewer|"
                  r"Directing Certificateholder|Custodian|Controlling Class)", re.I)
PAGE = re.compile(r"^\d+(\s*-\s*\d+)?$")
EMAIL = re.compile(r"[\w.\-+]+@[\w\-]+(?:\.[\w\-]+)+")
PHONE = re.compile(r"\(?\b\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}\b")


def cik_of(arg):
    m = re.search(r"/data/(\d+)/", arg)
    return m.group(1) if m else (arg if arg.isdigit() else None)


def tokens(page_html):
    x = html.unescape(re.sub(r"<[^>]+>", "|", page_html))
    x = re.sub(r"[\s\xa0]+", " ", x)
    toks = [t.strip() for t in x.split("|") if t.strip()]
    end = next((i for i, t in enumerate(toks) if t.startswith("Page 1 of")), min(len(toks), 400))
    toks = toks[:end]
    # The contacts sit beside a table of contents: drop page numbers and the entry title before each.
    keep = []
    for i, t in enumerate(toks):
        if PAGE.match(t):
            continue
        if i + 1 < len(toks) and PAGE.match(toks[i + 1]):
            continue
        keep.append(t)
    return keep


def blocks(toks, role):
    out = []
    for i, t in enumerate(toks):
        if not re.match(rf"^(General )?{role}:?$", t, re.I):
            continue
        body = []
        for u in toks[i + 1:i + 12]:
            if ROLE.match(u) or u.upper().startswith("TABLE OF CONTENTS"):
                break
            body.append(u)
        if not body:
            continue
        text = " | ".join(body)
        out.append({"name": body[0], "emails": sorted(set(EMAIL.findall(text))),
                    "phones": sorted(set(PHONE.findall(text))), "text": text})
    seen, uniq = set(), []
    for b in out:
        if b["name"] not in seen:
            seen.add(b["name"])
            uniq.append(b)
    return uniq


def lookup(cik):
    r = cd.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")
    if r is None or r.status_code != 200:
        return {"error": "trust not found on EDGAR"}
    s = r.json()
    f = s["filings"]["recent"]
    i = next((k for k, form in enumerate(f["form"]) if form == "10-D"), None)
    if i is None:
        return {"trust": s["name"], "error": "no report filed yet; the prospectus (form 424B2) names the special servicer"}
    base = f"{cd.ARCH}edgar/data/{cik}/{f['accessionNumber'][i].replace('-', '')}"
    idx = cd.get(base + "/index.json")
    names = [x["name"] for x in idx.json()["directory"]["item"]] if idx is not None and idx.status_code == 200 else []
    ex = [n for n in names if re.search(r"99[_.\-]?1", n, re.I) and n.lower().endswith((".htm", ".html"))]
    if not ex:
        return {"trust": s["name"], "report": base, "error": "report has no readable exhibit 99.1; open it by hand"}
    doc = cd.get(f"{base}/{ex[0]}")
    toks = tokens(doc.content.decode("latin-1"))
    master = blocks(toks, "Master Servicer")
    return {"trust": s["name"], "filed": f["filingDate"][i], "report": f"{base}/{ex[0]}",
            "special_servicers": blocks(toks, "Special Servicer"), "master_servicer": master[0] if master else None}


def main():
    market = cd.load_market(str(ROOT / "market.json"))
    cd.UA["User-Agent"] = f"Public-records research {market['contact']}"
    args = sys.argv[1:]
    if not args:
        pulls = sorted((ROOT / "data").glob("cmbs-*.json"))
        if not pulls:
            sys.exit("Run tools/cmbs_distress.py first, or pass source links or CIK numbers.")
        args = [x.get("source", "") for x in json.loads(pulls[-1].read_text()).get("flagged", [])]
    ciks = sorted({c for c in map(cik_of, args) if c})
    out = {}
    for c in ciks:
        out[c] = lookup(c)
        ss = out[c].get("special_servicers") or []
        print(c, out[c].get("trust"), "|", "; ".join(b["name"] for b in ss) or out[c].get("error", "special servicer not found on the contacts page"), flush=True)
    dst = ROOT / "data" / f"servicer-contacts-{dt.date.today().isoformat()}.json"
    dst.parent.mkdir(exist_ok=True)
    dst.write_text(json.dumps(out, indent=1))
    print(f"Wrote {dst} ({len(out)} trusts)")


if __name__ == "__main__":
    main()
