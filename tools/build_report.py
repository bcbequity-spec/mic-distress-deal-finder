#!/usr/bin/env python3
"""Turn a finished list (lists/<date>.json) into the email-ready report (lists/<date>.html).

    python tools/build_report.py                 # newest list in lists/
    python tools/build_report.py lists/2026-01-05.json

The layout is fixed so every run looks the same: totals, read-this-first, what changed,
a by-county table, then the four lists, each split by county with one bullet per deal.
Every bullet names the owner, the lender and who to call. Inline styles only, so it survives email.
"""
import html
import json
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAVY, GOLD, GOLD2, GREY, RULE, PANEL = "#1e3a5f", "#b08d3e", "#9a7630", "#8a8478", "#e7e1d5", "#faf8f3"
SERIF = "Georgia,'Times New Roman',serif"
SECTIONS = [
    ("foreclosure", "FORECLOSURE LIST", "Foreclosure"),
    ("reo", "REO LIST", "REO"),
    ("delinquent", "DELINQUENCY AND SPECIAL SERVICING LIST", "Delinquent"),
    ("watchlist", "WATCHLIST", "Watchlist"),
]
DISCLAIMER = (
    "Built from county foreclosure postings, SEC EDGAR CMBS loan-level filings and public reports. "
    "A posting is not a sale; many are withdrawn or cured before the sale date. Watchlist triggers come "
    "from servicer-reported loan data, not the servicer's own watchlist. Contacts are public notice "
    "addresses and general lines unless a name is given. Verify before acting. Not investment advice."
)
e = html.escape


def head(text):
    return (f'<div style="font-family:{SERIF};font-size:18px;font-weight:700;letter-spacing:2px;color:{NAVY};'
            f'border-bottom:2px solid {GOLD};padding:30px 0 8px">{e(text)}</div>\n')


def subhead(text):
    return f'<div style="font-size:12px;letter-spacing:1.5px;color:{GREY};padding-top:16px">{e(text)}</div>\n'


def units_text(u):
    if u in (None, "", 0):
        return "units not found"
    return f"{u:,} units" if isinstance(u, int) else f"{u} units"


def units_sum(rows):
    return sum(r["units"] for r in rows if isinstance(r.get("units"), int))


def bullet(r):
    new = f' <b style="color:{GOLD}">NEW</b>' if r.get("new") else ""
    where = r.get("city") or r.get("address") or "address not found"
    parts = [f'<b>{e(r["property"])}</b>{new}, {e(where)}, {e(units_text(r.get("units")))}.']
    if r.get("summary"):
        parts.append(e(r["summary"].rstrip(".")) + ".")
    owner, entity = r.get("owner"), r.get("borrower")
    if owner and entity and entity.lower() not in owner.lower():
        owner += f" (borrowing entity: {entity})"
    parts.append(f"<b>Owner:</b> {e((owner or entity or 'not found').rstrip('.'))}.")
    lender = r.get("lender") or "not found"
    if r.get("balance"):
        lender += f', {r["balance"]}'
    parts.append(f"<b>Lender:</b> {e(lender)}.")
    call = r.get("contact") or "not found"
    parts.append(f"<b>Who to call:</b> {e(call.rstrip('.'))}.")
    if r.get("source"):
        parts.append(f'<a href="{e(r["source"])}">Source</a>')
    return "<li>" + " ".join(parts) + "</li>\n"


def build(d):
    raw = d.get("buckets", {})
    buckets = {k: raw.get(k) or (raw.get("delinquent_special_servicing", []) if k == "delinquent" else []) for k, _, _ in SECTIONS}
    total = sum(len(v) for v in buckets.values())
    market = d.get("market", "Market")
    title = d.get("title") or f"{market} Distress List"
    built = datetime.strptime(d["built"], "%Y-%m-%d").date() if d.get("built") else date.today()
    counties = list(d.get("counties") or [])
    for rows in buckets.values():
        for r in rows:
            c = r.get("county") or "not found"
            if c not in counties:
                counties.append(c)
    if "not found" in counties:  # always last
        counties.remove("not found")
        counties.append("not found")

    o = f'<div style="max-width:640px;margin:0 auto;font-family:Helvetica,Arial,sans-serif;font-size:15px;line-height:1.55;color:#2b2b2b">'
    o += (f'<div style="font-size:12px;letter-spacing:1.5px;color:{GREY}">'
          f'{e(built.strftime("%A, %B").upper())} {built.day}, {built.year} · {e(market.upper())} METRO</div>\n')
    o += (f'<div style="font-family:{SERIF};font-size:36px;color:{NAVY};text-align:center;padding:22px 0 18px;'
          f'line-height:1.1;border-bottom:1px solid {NAVY}">{e(title)}</div>\n')
    intro = f"{total} apartment properties in distress, built from public records."
    if d.get("next_sale"):
        intro += f' Next foreclosure sale: {d["next_sale"]}.'
    if d.get("compared_with"):
        intro += f' Compared against the last list, built {d["compared_with"]}.'
    o += f"<p>{e(intro)}</p>\n"

    o += '<table width="100%" cellpadding="0" cellspacing="0"><tr>'
    for k, _, short in SECTIONS:
        o += (f'<td width="25%" valign="top"><div style="font-family:{SERIF};font-size:30px;color:{NAVY}">{len(buckets[k])}</div>'
              f'<div style="font-size:12px;color:{GREY}">{short}<br>{units_sum(buckets[k]):,} units</div></td>')
    o += "</tr></table>\n"

    if d.get("read_first"):
        o += (f'<p style="background:{PANEL};border-left:3px solid {GOLD};padding:10px 14px">'
              f'<b>Read this first.</b> {e(d["read_first"])}</p>\n')

    if d.get("changes"):
        label = f'WHAT CHANGED SINCE {d["compared_with"].upper()}' if d.get("compared_with") else "WHAT CHANGED"
        o += head(label) + '<ul style="padding-left:20px">\n'
        o += "".join(f"<li>{e(c)}</li>\n" for c in d["changes"]) + "</ul>\n"

    coverage = d.get("coverage", {})
    o += head("BY COUNTY")
    o += (f'<table width="100%" cellpadding="6" cellspacing="0" border="0" style="font-size:13px;margin-top:8px">'
          f'<tr style="color:{GREY}"><td>County</td>' + "".join(f"<td>{s}</td>" for _, _, s in SECTIONS)
          + "<td>Notices read</td></tr>\n")
    for c in counties:
        name = "County not disclosed" if c == "not found" else c
        o += f"<tr><td><b>{e(name)}</b></td>"
        for k, _, _ in SECTIONS:
            o += f'<td>{sum(1 for r in buckets[k] if (r.get("county") or "not found") == c)}</td>'
        o += f'<td>{e(coverage.get(c, ""))}</td></tr>\n'
    o += "</table>\n"

    for k, label, _ in SECTIONS:
        o += head(f"{label} ({len(buckets[k])})")
        if not buckets[k]:
            o += "<p>None found this run.</p>\n"
        for c in counties:
            rows = [r for r in buckets[k] if (r.get("county") or "not found") == c]
            if not rows:
                continue
            rows.sort(key=lambda r: -(r["units"] if isinstance(r.get("units"), int) else 0))
            name = "COUNTY NOT DISCLOSED" if c == "not found" else f"{c.upper()} COUNTY"
            o += subhead(f"{name} · {len(rows)}") + '<ul style="margin:6px 0 0;padding-left:20px">\n'
            o += "".join(bullet(r) for r in rows) + "</ul>\n"

    if d.get("not_covered"):
        o += head("WHAT WAS NOT COVERED") + '<ul style="padding-left:20px">\n'
        o += "".join(f"<li>{e(x)}</li>\n" for x in d["not_covered"]) + "</ul>\n"
    o += (f'<p style="color:{GREY};font-size:12px;border-top:1px solid {RULE};padding-top:12px">{e(DISCLAIMER)}</p>\n</div>\n')
    return o, total


def main():
    if len(sys.argv) > 1:
        src = Path(sys.argv[1])
    else:
        found = sorted((ROOT / "lists").glob("*.json"))
        if not found:
            sys.exit("No list found in lists/. Build the list first.")
        src = found[-1]
    d = json.loads(src.read_text())
    out, total = build(d)
    dst = src.with_suffix(".html")
    dst.write_text(out)
    built = d.get("built", src.stem)
    print(f"Wrote {dst} ({len(out):,} bytes)")
    print(f'Suggested subject: {d.get("market", "Market")} Distress List: {built} ({total} properties, by section and county)')


if __name__ == "__main__":
    main()
