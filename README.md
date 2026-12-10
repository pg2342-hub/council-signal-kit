# Council signal kit

[![ci](https://github.com/pg2342-hub/council-signal-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/pg2342-hub/council-signal-kit/actions/workflows/ci.yml)

Demo page: https://pranavgudise.dev/council-signal-kit/

The first engagement for one customer, done end to end on public data. The customer is a permitting software vendor that sells instant permits for residential solar and storage to California building departments and plugs into their permit tracking systems (Accela, Tyler, CentralSquare). The kit reads six months of city council and county board agendas, finds the items that show that customer's buying signals, scores each city or county, and hands approved accounts to the CRM with an evidence link for every one.

## Results (as of 2026-12-10)

- **Data:** 57 California cities and counties found on the Legistar Web API, 51 with meetings in the window: 73,328 agenda items in 2,966 meetings with posted items, 2026-06-10 to 2026-12-10, plus 135 upcoming meetings to 2027-02-06. Three archive-dump "meetings" are dropped (two removed Murrieta City Council placeholders with 1,000 and 707 items, one Chino commission event with 251): they hold 1,958 old matters, mostly from 2023-2024, filed under a recent date, so they would have scored as fresh.
- **Funnel:** code keyword prefilter keeps 741 items; Claude finds a quoted, checked signal in 55; 32 accounts score above zero; 6 are label-confirmed (see step 6), the rest wait in `out/review_queue.csv`.
- **Accuracy on 115 labeled items** (`data/labels.jsonl`, labeled from the raw text before any model run, by Claude as the build agent; no person has reviewed them. 121 were labeled; 6 fell out with the Murrieta archive dump):

| Setup | Right / false hits / missed | Precision | Recall |
|---|---|---|---|
| Keywords only | 7 / 66 / 0 | 10% | 7 of 7 |
| Keywords + Claude, runs 1, 2, 3 | 7 / 1 / 0 each | 7 of 8 each | 7 of 7 each |

  Only 7 positives, so read these as counts, not rates. All 7 positives are keyword hits, so the recall says nothing about what the prefilter misses. The 3 runs gave the same answer on all 73 labeled items Claude read (the other 42 never reach Claude). The one false hit is a county budget hearing where the Building & Safety budget was contested; it is labeled no signal.
- **Spend:** $2.35 of Claude (claude-opus-5-5 at low effort, Message Batches, spec in a cached system prompt), every batch in `runs/ledger.jsonl` and `out/spend.json`.

## How it works

```
Legistar API  ->  items  ->  keyword prefilter (code)  ->  Claude reads item vs spec  ->  code checks  ->  accounts  ->  review  ->  CRM file
```

1. **Customer brief** (`config/customer.yml`): what the customer sells, who buys, and why now, every fact with its source: SB 379 (automated solar permits), AB 2234 (online post-entitlement permits; the large-agency two-year extensions ran out on January 1, 2026, smaller agencies are due January 1, 2028), and the CalAPP grant (funds expire June 30, 2027; invoices by April 30, 2027).
2. **Signal spec** (`config/signals.yml`): five signals, each with a definition, include and exclude rules, a weight and prefilter patterns.

   | Signal | Weight |
   |---|---|
   | State online permitting mandate (SB 379, AB 2234) | 5 |
   | Permit tracking system contract | 4 |
   | Solar, storage or electrification permit rule or fee | 3 |
   | Funding for permit modernization | 3 |
   | Building department capacity or backlog | 2 |

3. **Data** (`scripts/fetch_legistar.py`): finds Legistar clients by trying slug patterns for every California city and county in the Census Bureau's 2024 estimates (`data/ca_jurisdictions.csv`), keeps a slug only with evidence it is that California jurisdiction (a meeting location naming California, a name no other state uses, a slug ending in "ca", or matter titles citing California law), and treats any client with a Board of Supervisors as the county. Legistar's API answers an unknown client with an Akamai 403, and discovery reads every 403 as "no such client", so a real client that is rate-limited or blocked is missed (San Leandro is one). Slugs tried and their status are in `data/clients.json`; a few base slugs were not logged. A meeting with at least 200 items and more than 5 times the client's median is treated as an archive dump and dropped (`signalkit/items.py`). raw meetings and items are in `data/raw/*.json.gz` with the fetch date. A client that errors is skipped and logged (San Francisco's API answers with a settings error).
4. **Prefilter and reader** (`signalkit/items.py`, `signalkit/reader.py`): code sends only keyword hits to Claude. Claude returns the signal(s), a quote from the item, a confidence and a one-line why-now. Code drops any quote that is not in the item text and any signal not in the spec.
5. **Accounts** (`signalkit/pipeline.py`): each evidence item scores weight x confidence (high 1, medium 0.6, low 0.3) x 0.5^(age / 90 days); a matter heard at two meetings counts once; an item with two signals counts once, at its strongest (the other is listed); within one signal the k-th strongest item counts 0.5^k. The next meeting of the same body comes from Legistar's calendar; if that body has none posted, the field is blank.
6. **Review, then hand-off**: nothing reaches `out/crm_import.csv` until approved in `config/approvals.yml`. For this build nobody reviewed, so an account is marked label-confirmed when one of its evidence items is a positive in the labeled sample. That stands in for review to show the gate working; it is not an approval.
7. **Health** (`out/health.json`): signal items per week, accounts with a signal, precision on the labeled sample, share of signal items with a dated next step (41%: the same body has a meeting posted on Legistar; this does not check that the matter is on that agenda), spend per run.

## Hand-off: CRM fields

`out/crm_import.csv` uses HubSpot's company import format (create the custom properties Signal score, Top signal, Signals, Evidence URL, Next meeting date and County first). For Salesforce, map:

| HubSpot column | Salesforce Account field |
|---|---|
| Company name | Account Name |
| Company Domain Name | Website (blank: Legistar does not give it) |
| City / State/Region | Billing City / Billing State/Province |
| County | County__c (text) |
| Signal score | Signal_Score__c (number, 2 decimals) |
| Top signal / Signals | Top_Signal__c (picklist) / Signals__c (multi-select picklist) |
| Evidence URL | Evidence_URL__c (URL) |
| Next meeting date | Next_Meeting_Date__c (date) |
| Lifecycle Stage = lead | Type = Prospect |

## Runbook for the customer's admin

- **Add a signal:** copy a block in `config/signals.yml`, give it a new `id`, a definition, include and exclude rules, a weight and prefilter patterns. Add a test case for its patterns in `tests/test_kit.py`. Then rerun.
- **Rerun:** Actions, `fetch` workflow (pulls the last 6 months again), then `record` with set `all` (Claude reads new or changed items only; unchanged items reuse their recorded answer). Or locally:

  ```bash
  pip install -r requirements.txt
  python scripts/fetch_legistar.py           # discovery + fetch
  python scripts/classify.py --set all       # needs ANTHROPIC_API_KEY
  python scripts/assemble.py
  python scripts/build_demo.py
  ```

- **Approve accounts:** read `out/review_queue.csv`, open the evidence links, add approved accounts to `config/approvals.yml` (`approved: [{slug: mountainview, by: name, on: 2026-12-10}]`), run `python scripts/assemble.py`, import `out/crm_import.csv`.
- **Read the health page:** signals per week should not drop to zero (a fetch or a client broke: check `data/fetch_log.json`); precision on the labeled sample should stay near the last run (if it drops, the spec or the model changed: read the false hits in `out/eval.json`); a falling share of dated next steps means more evidence is old; spend per run should stay near $2.

## Limits

- 57 Legistar clients, not every California jurisdiction: many use other agenda systems (Granicus, PrimeGov, CivicPlus) and some Legistar clients were not found by the slug patterns. Six found clients had no meetings in the window. Four slugs that look like cities turned out to be counties; the county rule fixed them.
- The labeled sample has 7 positives, so precision rests on 8 flags, and the labels were written by Claude as the build agent, not by a person. Item text is the agenda title, action text and attachment names, not the staff report PDFs.
- The vendor publishes no full list of jurisdictions it already serves, so accounts are not marked as already live.
- Upcoming meeting dates come from Legistar as posted; some are placeholders (several are on December 25).
- Legistar evidence links use `gateway.aspx?M=L&ID=<matter id>`, which redirects to the item's page; items with no matter link to the meeting page.

## Tests and CI

`pytest` covers the prefilter, quote check, scoring, metrics and Legistar helpers. CI runs the tests and ruff, then rebuilds every output and the page from the recorded runs (no API calls) and fails if anything differs from the commit.
