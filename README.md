# Council signal kit

[![ci](https://github.com/pg2342-hub/council-signal-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/pg2342-hub/council-signal-kit/actions/workflows/ci.yml)

Demo page: https://pranavgudise.dev/council-signal-kit/

The first engagement for one customer, done end to end on public data. The customer is a permitting software vendor that sells instant permits for residential solar and storage to California building departments and plugs into their permit tracking systems (Accela, Tyler, CentralSquare). The kit reads six months of city council and county board agendas, finds the items that show that customer's buying signals, scores each city or county, and hands approved accounts to the CRM with an evidence link for every one.

## Results (as of 2026-12-10)

- **Data:** 57 California cities and counties found on the Legistar Web API, 51 with meetings in the window: 3,719 meetings and 75,286 agenda items from 2026-06-10 to 2026-12-10, plus upcoming meetings to 2027-02-08.
- **Funnel:** code keyword prefilter keeps 822 items; Claude finds a quoted, checked signal in 95; 33 accounts score above zero; 7 are approved into `out/crm_import.csv`, the rest wait in `out/review_queue.csv`.
- **Accuracy on 121 hand-labeled items** (labeled from the raw text before any model run, `data/labels.jsonl`):

| Setup | Precision | Recall | Right / false hits / missed |
|---|---|---|---|
| Keywords only | 15% | 100% | 12 / 67 / 0 |
| Keywords + Claude, runs 1, 2, 3 | 92% each | 100% each | 12 / 1 / 0 each |

  Same answer on all 3 runs for 121 of 121 items. The one false hit is a county budget hearing where the Building & Safety budget was contested; I labeled it no signal.
- **Spend:** $2.35 of Claude (claude-opus-5-5, Message Batches, spec in a cached system prompt), every batch in `runs/ledger.jsonl` and `out/spend.json`.

## How it works

```
Legistar API  ->  items  ->  keyword prefilter (code)  ->  Claude reads item vs spec  ->  code checks  ->  accounts  ->  review  ->  CRM file
```

1. **Customer brief** (`config/customer.yml`): what the customer sells, who buys, and why now, every fact with its source: SB 379 (automated solar permits), AB 2234 (online post-entitlement permits, with two-year extensions running out), and the CalAPP grant (funds expire June 30, 2027; invoices by April 30, 2027).
2. **Signal spec** (`config/signals.yml`): five signals, each with a definition, include and exclude rules, a weight and prefilter patterns.

   | Signal | Weight |
   |---|---|
   | State online permitting mandate (SB 379, AB 2234) | 5 |
   | Permit tracking system contract | 4 |
   | Solar, storage or electrification permit rule or fee | 3 |
   | Funding for permit modernization | 3 |
   | Building department capacity or backlog | 2 |

3. **Data** (`scripts/fetch_legistar.py`): finds Legistar clients by trying slug patterns for every California city and county in the Census Bureau's 2024 estimates (`data/ca_jurisdictions.csv`), keeps a slug only with evidence it is that California jurisdiction (a meeting location naming California, a name no other state uses, a slug ending in "ca", or matter titles citing California law), and treats any client with a Board of Supervisors as the county. Every slug tried and why it was skipped is in `data/clients.json`; raw meetings and items are in `data/raw/*.json.gz` with the fetch date. A client that errors is skipped and logged (San Francisco's API answers with a settings error).
4. **Prefilter and reader** (`signalkit/items.py`, `signalkit/reader.py`): code sends only keyword hits to Claude. Claude returns the signal(s), a quote from the item, a confidence and a one-line why-now. Code drops any quote that is not in the item text and any signal not in the spec.
5. **Accounts** (`signalkit/pipeline.py`): each evidence item scores weight x confidence (high 1, medium 0.6, low 0.3) x 0.5^(age / 90 days); a matter heard at two meetings counts once; within one signal the k-th strongest item counts 0.5^k. The next meeting of the same body comes from Legistar's calendar.
6. **Review, then hand-off**: nothing reaches `out/crm_import.csv` until approved in `config/approvals.yml`. For this build nobody reviewed; an account counts as approved when a hand label confirms one of its evidence items, which shows the gate working.
7. **Health** (`out/health.json`): signal items per week, accounts with a signal, precision on the labeled sample, share of signal items with a dated next step (52%: that body meets again on Legistar), spend per run.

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

- **Approve accounts:** read `out/review_queue.csv`, open the evidence links, add approved accounts to `config/approvals.yml` (`approved: [{slug: murrieta, by: name, on: 2026-12-10}]`), run `python scripts/assemble.py`, import `out/crm_import.csv`.
- **Read the health page:** signals per week should not drop to zero (a fetch or a client broke: check `data/fetch_log.json`); precision on the labeled sample should stay near the last run (if it drops, the spec or the model changed: read the false hits in `out/eval.json`); a falling share of dated next steps means more evidence is old; spend per run should stay near $2.

## Limits

- 57 Legistar clients, not every California jurisdiction: many use other agenda systems (Granicus, PrimeGov, CivicPlus) and some Legistar clients were not found by the slug patterns. Six found clients had no meetings in the window. Four slugs that look like cities turned out to be counties; the county rule fixed them.
- The sample has 12 positives, so precision rests on 13 flags. Item text is the agenda title, action text and attachment names, not the staff report PDFs.
- The vendor publishes no full list of jurisdictions it already serves, so accounts are not marked as already live.
- Upcoming meeting dates come from Legistar as posted (one is December 25).

## Tests and CI

`pytest` covers the prefilter, quote check, scoring, metrics and Legistar helpers. CI runs the tests and ruff, then rebuilds every output and the page from the recorded runs (no API calls) and fails if anything differs from the commit.
