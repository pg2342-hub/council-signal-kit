"""Discover California Legistar clients and fetch ~6 months of meetings and agenda items.

1. Discover: for every California city and county in data/ca_jurisdictions.csv, try the slugs Legistar sites use
   (<name>, cityof<name>, <name>county, ...). A slug counts when the API answers with meetings whose location names
   California or a CA ZIP code. Writes data/clients.json (slug, jurisdiction, source URL, status).
2. Fetch: for each client, meetings from 183 days before the fetch date to 60 days after (upcoming meetings give the
   "next meeting" date), and agenda items for the past meetings. Writes data/raw/<slug>.json and data/fetch_log.json.

Usage: python scripts/fetch_legistar.py [--discover-only] [--clients a,b] [--date YYYY-MM-DD]
"""

import argparse
import csv
import datetime as dt
import gzip
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from signalkit import legistar as L

DATA = ROOT / "data"


def slug_variants(name, kind):
    base = re.sub(r"[^a-z0-9]", "", name.lower().replace("county", ""))
    if kind == "city":
        return [base, f"cityof{base}", f"{base}ca", f"{base}city"]
    return [f"{base}county", f"{base}-county", f"{base}countyca", f"countyof{base}", f"co{base}"]


def discover(juris, date):
    seen, clients = set(), []
    for j in juris:
        for slug in slug_variants(j["name"], j["kind"]):
            if slug in seen:
                continue
            seen.add(slug)
            rec = {"slug": slug, "jurisdiction": j["name"], "kind": j["kind"], "county": j["county"]}
            rec["population"] = int(j["population"])
            rec["sb379_covered"] = j["sb379_covered"] == "True"
            rec["source"] = f"https://{slug}.legistar.com/Calendar.aspx"
            rec["checked"] = date
            try:
                ev = L.get(slug, "events", {"$top": 40, "$orderby": "EventDate desc"})
            except L.Skip as e:
                if str(e) not in ("HTTP 400", "HTTP 404", "HTTP 500"):
                    clients.append(dict(rec, status=f"skipped: {e}"))
                continue
            if not ev:
                clients.append(dict(rec, status="skipped: no meetings"))
            elif not L.looks_californian(ev):
                clients.append(dict(rec, status="skipped: meeting locations do not name California"))
            else:
                clients.append(dict(rec, status="ok"))
                print(f"found {slug} -> {j['name']} ({j['kind']})", flush=True)
                break
    return clients


def fetch_client(slug, date):
    d = dt.date.fromisoformat(date)
    start, end = (d - dt.timedelta(days=183)).isoformat(), (d + dt.timedelta(days=60)).isoformat()
    events = L.get_all(slug, "events", {"$filter": L.window_filter(start, end), "$orderby": "EventDate"})
    out, errors = [], 0
    for e in events:
        ev = L.slim_event(e)
        ev["items"] = []
        if (e.get("EventDate") or "")[:10] <= date:
            try:
                items = L.get(slug, f"events/{e['EventId']}/eventitems", {"AgendaNote": 1, "Attachments": 1})
                ev["items"] = [L.slim_item(i) for i in items if (i.get("EventItemTitle") or "").strip()]
            except L.Skip:
                errors += 1
        out.append(ev)
    return {"slug": slug, "fetched": date, "window": [start, end], "events": out}, errors


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--discover-only", action="store_true")
    ap.add_argument("--clients", default="")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    a = ap.parse_args()

    cpath = DATA / "clients.json"
    if a.clients:
        clients = [c for c in json.loads(cpath.read_text()) if c["slug"] in a.clients.split(",")]
    else:
        juris = list(csv.DictReader((DATA / "ca_jurisdictions.csv").open()))
        juris.sort(key=lambda j: -int(j["population"]))
        clients = discover(juris, a.date)
        cpath.write_text(json.dumps(clients, indent=1) + "\n")
        print(f"{sum(c['status'] == 'ok' for c in clients)} California clients found", flush=True)
    if a.discover_only:
        return

    (DATA / "raw").mkdir(exist_ok=True)
    log_path = DATA / "fetch_log.json"
    log = json.loads(log_path.read_text()) if log_path.exists() else {}
    for c in clients:
        if c["status"] != "ok":
            continue
        try:
            raw, errors = fetch_client(c["slug"], a.date)
        except L.Skip as e:
            log[c["slug"]] = {"fetched": a.date, "status": f"skipped: {e}"}
            print(f"skip {c['slug']}: {e}", flush=True)
            continue
        body = (json.dumps(raw, indent=1, sort_keys=True) + "\n").encode()
        with open(DATA / "raw" / f"{c['slug']}.json.gz", "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as g:
            g.write(body)
        n_items = sum(len(e["items"]) for e in raw["events"])
        log[c["slug"]] = {
            "fetched": a.date,
            "status": "ok",
            "meetings": len(raw["events"]),
            "items": n_items,
            "item_errors": errors,
        }
        print(f"{c['slug']}: {len(raw['events'])} meetings, {n_items} items", flush=True)
    log_path.write_text(json.dumps(dict(sorted(log.items())), indent=1) + "\n")


if __name__ == "__main__":
    main()
