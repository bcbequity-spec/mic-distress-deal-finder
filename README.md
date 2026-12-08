# MIC Distress Deal Finder

A Claude skill and a set of tools that build a list of distressed apartment properties in your market from public records. It ships set up for Houston and can be pointed at any US metro.

## What you get

One list, in four buckets:

1. **Foreclosure postings**: apartment properties posted for an upcoming foreclosure sale.
2. **REO**: properties a lender has taken back.
3. **Delinquent / special servicing**: loans 30+ days late or handed to a special servicer.
4. **Watchlist**: loans showing early trouble, such as low debt coverage, low occupancy or a maturity inside 12 months.

Each deal shows the property, city, units, what is wrong, the owner, the lender and loan balance, who to call, and a link to the source document.

The list arrives as a designed report you can read in a browser or have Claude email to you: totals at the top, what changed since last time, a by-county table, then the four lists, each split by county with one bullet per deal.

## What you need

- [Claude Code](https://claude.com/claude-code) (desktop app or terminal) with a paid Claude plan.
- Python 3.10 to 3.12. Claude installs the rest for you.
- About 20 minutes for the first setup.

## Setup

1. Download this folder (or the zip) and unzip it.
2. Open the folder in Claude Code.
3. Type: **Set up my market. I invest in [your city].**

Claude asks for your name and email, fills in `market.json` with your metro's counties, finds how each county publishes foreclosure notices, installs the tools, and runs the first pull. Your name and email are sent to the SEC and county servers as identification, which they ask of every automated reader. They go nowhere else.

## Using it

- **Run the list.** Claude runs the full sweep, saves the list in `lists/` and opens the report.
- **Email me the list.** If you have connected your email to Claude, it sends the report to your own address. Otherwise open the `.html` file in `lists/`, copy it, and paste it into an email.
- **Run the weekly list.** Same sweep, and the list opens with what is new since last time.
- **Build a scraper for [county].** Claude writes one for that county's foreclosure page, using the examples in `tools/examples/`.

A full run takes 30 to 90 minutes, mostly Claude reading notices and filings.

## What is in the folder

| File | What it does |
|---|---|
| `.claude/skills/distress-deal-finder/SKILL.md` | The playbook Claude follows: what to check, how to verify, how to build the list. |
| `market.json` | Your market: metro, state, counties, minimum units, your contact. |
| `tools/cmbs_distress.py` | Reads the loan-level filings every CMBS trust makes with the SEC and flags troubled apartment loans in your counties. Works for any US metro as shipped. |
| `tools/servicer_contacts.py` | Finds who to call on each CMBS loan: the trust's special servicer, with its public notice email and phone, from the trust's latest monthly report. |
| `tools/build_report.py` | Turns the finished list into the designed report, the same layout every time. |
| `tools/examples/harris_county_tx.py` | A complete foreclosure scraper for one county (Houston's). The pattern Claude copies for yours. |
| `tools/examples/other_county_patterns_tx.py` | Three more ways counties publish notices, with working code for each. |

## Limits

- **County foreclosure notices are different everywhere.** The SEC loan data works anywhere on day one. Foreclosure postings need a scraper per county, or Claude reading the county site in a browser. Some county sites refuse scripts; those are read by hand.
- **The SEC data covers CMBS loans**, which are mostly properties of 100+ units. Fannie Mae, Freddie Mac, bank and bridge loans are covered through news, court filings and lender reports, which is slower and less complete.
- **The official servicer watchlist is not public.** The watchlist bucket is built from the same triggers servicers use, applied to the public loan data.
- **Contacts are public notice addresses and general lines.** They get you to the right company, not always the right person. Expect to be routed.
- **Scanned notices are read by software and it makes mistakes.** Always open the source document before acting.

## Disclaimer

Built from public records. A foreclosure posting is not a sale; many are withdrawn or cured before the sale date. Nothing here is investment, legal or tax advice. Verify everything before you act on it.
