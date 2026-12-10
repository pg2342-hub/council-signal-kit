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


# Slugs that do not follow the name patterns, found on the jurisdiction's own site
EXTRA = {"San Francisco": ["sfgov"]}
EXTRA_SLUGS = {s for v in EXTRA.values() for s in v}


def slug_variants(name, kind):
    if kind == "city" and name in EXTRA:
        return EXTRA[name]
    base = re.sub(r"[^a-z0-9]", "", name.lower().replace("county", ""))
    if kind == "city":
        return [base, f"cityof{base}", f"{base}ca", f"{base}city"]
    return [f"{base}county", f"{base}-county", f"{base}countyca", f"countyof{base}", f"co{base}", base]


def county_board(events):
    """True if the meetings include a Board of Supervisors: the client is a county, whatever its slug says."""
    return any("supervisor" in (e.get("EventBodyName") or "").lower() for e in events)


def discover(juris, date):
    """Try each slug variant. Accept, in order: a slug whose meeting locations name California; else one whose
    locations name no state, when the slug ends in "ca", no other US state has a city of that name, or at least 3 of
    its last 300 matter titles cite California law or state agencies."""
    seen, clients = set(), []
    for j in juris:
        found = []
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
                # Legistar answers an unknown client with an "Access Denied" 403; log every other error
                if str(e) != "HTTP 403 (akamai)" or slug in EXTRA_SLUGS:
                    clients.append(dict(rec, status=f"skipped: {e}"))
                continue
            if ev and county_board(ev) != (j["kind"] == "county"):
                clients.append(
                    dict(rec, status=f"skipped: meetings are a {'county' if county_board(ev) else 'city'} body")
                )
                continue
            st = L.state_check(ev) if ev else "empty"
            sure = slug.endswith("ca") or j.get("name_only_in_ca") == "True"
            if st == "none" and not sure:
                n = L.matters_name_california(slug)
                if n >= 3:
                    found.append(dict(rec, status="ok", match=f"{n} of the last 300 matter titles cite California"))
                    continue
            if st == "ca":
                found.insert(0, dict(rec, status="ok", match="meeting location names California"))
            elif st == "none" and sure:
                why = "slug ends in ca" if slug.endswith("ca") else "no other US state has a city of this name"
                found.append(dict(rec, status="ok", match=f"no state in meeting locations; {why}"))
            elif st == "empty":
                clients.append(dict(rec, status="skipped: no meetings"))
            elif st == "other":
                clients.append(dict(rec, status="skipped: meeting locations name another state"))
            else:
                clients.append(dict(rec, status="skipped: no state in meeting locations and the name is not unique"))
        if found:
            clients.append(found[0])
            clients += [dict(f, status="skipped: duplicate slug for a jurisdiction already found") for f in found[1:]]
            print(f"found {found[0]['slug']} -> {j['name']} ({j['kind']}, {found[0]['match']})", flush=True)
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
                items = L.get_all(slug, f"events/{e['EventId']}/eventitems", {"AgendaNote": 1, "Attachments": 1})
                ev["items"] = [L.slim_item(i) for i in items if (i.get("EventItemTitle") or "").strip()]
            except L.Skip:
                errors += 1
        out.append(ev)
    return {"slug": slug, "fetched": date, "window": [start, end], "events": out}, errors


def recheck(cpath):
    """Apply the county-board rule to an earlier discovery without refetching: a client found as a city whose
    meetings include a Board of Supervisors is the county; the next slug found for that city takes its place."""
    clients = json.loads(cpath.read_text())
    juris = {(j["name"], j["kind"]): j for j in csv.DictReader((DATA / "ca_jurisdictions.csv").open())}
    for c in clients:
        if c["status"] != "ok" or c["kind"] != "city":
            continue
        path = DATA / "raw" / f"{c['slug']}.json.gz"
        if not path.exists():
            continue
        raw = json.loads(gzip.decompress(path.read_bytes()))
        if not county_board(raw["events"]):
            continue
        city = c["jurisdiction"]
        j = juris.get((f"{city} County", "county"))
        if not j or any(x["status"] == "ok" and x["jurisdiction"] == j["name"] for x in clients):
            c["status"] = "skipped: meetings are a county body"
            continue
        c.update(
            jurisdiction=j["name"],
            kind="county",
            county=j["county"],
            population=int(j["population"]),
            sb379_covered=j["sb379_covered"] == "True",
            match=c["match"] + "; meetings include a Board of Supervisors, so the county",
        )
        for x in clients:
            if x["jurisdiction"] == city and x["status"].startswith("skipped: duplicate"):
                x["status"], x["match"] = "ok", "next slug found for this city"
                print(f"{x['slug']} -> {city} (city)")
                break
        print(f"{c['slug']} -> {j['name']} (county)")
    cpath.write_text(json.dumps(clients, indent=1) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--discover-only", action="store_true")
    ap.add_argument("--clients", default="")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--recheck", action="store_true", help="apply the county-board rule to clients already fetched")
    ap.add_argument("--top", type=int, default=0, help="discover only the N largest jurisdictions (diagnostics)")
    a = ap.parse_args()

    cpath = DATA / "clients.json"
    if a.recheck:
        recheck(cpath)
        return
    if a.clients:
        known = json.loads(cpath.read_text())
        want = a.clients.split(",")
        juris = {j["name"]: j for j in csv.DictReader((DATA / "ca_jurisdictions.csv").open()) if j["kind"] == "city"}
        new = [n for n, slugs in EXTRA.items() if set(slugs) & set(want) and not any(c["slug"] in slugs for c in known)]
        if new:
            known += discover([juris[n] for n in new], a.date)
            cpath.write_text(json.dumps(known, indent=1) + "\n")
        clients = [c for c in known if c["slug"] in want]
    else:
        juris = list(csv.DictReader((DATA / "ca_jurisdictions.csv").open()))
        juris.sort(key=lambda j: -int(j["population"]))
        if a.top:
            juris = juris[: a.top]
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
