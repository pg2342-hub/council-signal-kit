"""Build every output from committed files (no API calls): accounts, review queue, CRM file, eval, health, spend.

    python scripts/assemble.py

Reads data/raw, data/clients.json, data/labels.jsonl, config/*.yml, runs/. Writes out/.
"""

import csv
import datetime as dt
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from signalkit import pipeline as P

OUT = ROOT / "out"
CRM_FIELDS = [
    "Company name",
    "Company Domain Name",
    "City",
    "County",
    "State/Region",
    "Signal score",
    "Top signal",
    "Signals",
    "Evidence URL",
    "Next meeting date",
    "Lifecycle Stage",
]


def dump(name, obj):
    (OUT / name).write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")


def as_of_date(root=ROOT):
    log = json.loads((root / "data" / "fetch_log.json").read_text())
    return max(v["fetched"] for v in log.values() if v.get("status") == "ok")


def load_run(path):
    return json.loads(path.read_text()) if path.exists() else None


def approvals(accts, labels, root=ROOT):
    """Approved accounts. Production: config/approvals.yml, written by a person reviewing the queue. This build has no
    human review, so an account is marked label-confirmed when one of its evidence items is a positive for the same
    signal in the labeled sample (data/labels.jsonl). That is a stand-in, not an approval."""
    p = root / "config" / "approvals.yml"
    manual = (yaml.safe_load(p.read_text()) or {}).get("approved", []) if p.exists() else []
    lab = {x["id"]: set(x["signals"]) for x in labels}
    out = {}
    for a in accts:
        if a["slug"] in {m["slug"] for m in manual}:
            out[a["slug"]] = "approved (config/approvals.yml)"
            continue
        for e in a["evidence"]:
            if ({e["signal"], *e.get("also_signals", [])}) & lab.get(e["id"], set()):
                out[a["slug"]] = f"label-confirmed: sample label {e['id']}"
                break
    return out


def main():
    OUT.mkdir(exist_ok=True)
    spec, _ = P.load_config()
    names = {s["id"]: s["name"] for s in spec["signals"]}
    clients = P.load_clients()
    rows = {r["id"]: r for r in P.load_items()}
    upcoming = P.load_upcoming()
    labels = P.load_labels()
    as_of = as_of_date()
    pf = P.prefilter_hits(rows.values(), spec)
    log = json.loads((ROOT / "data" / "fetch_log.json").read_text())

    # ---------- data summary ----------
    ok = [c for c in clients if c["status"] == "ok"]
    fetched_ok = {s for s, v in log.items() if v.get("status") == "ok"}
    data = {
        "as_of": as_of,
        "clients_found": len(ok),
        "clients_fetched": len(fetched_ok),
        "clients_skipped": sorted(
            [
                {"slug": c["slug"], "jurisdiction": c["jurisdiction"], "why": c["status"]}
                for c in clients
                if c["status"] != "ok"
            ]
            + [{"slug": s, "jurisdiction": s, "why": v["status"]} for s, v in log.items() if v.get("status") != "ok"],
            key=lambda x: x["slug"],
        ),
        "clients_with_meetings": sum(1 for v in log.values() if v.get("meetings")),
        "clients_no_meetings_in_window": sorted(
            s for s, v in log.items() if v.get("status") == "ok" and not v.get("meetings")
        ),
        "meetings": len({(r["slug"], r["event_id"]) for r in rows.values()}),
        "meetings_upcoming": sum(len(v) for v in upcoming.values()),
        "archive_events_dropped": P.load_dropped(),
        "archive_items_dropped": sum(d["items"] for d in P.load_dropped()),
        "items": len(rows),
        "prefilter_hits": len(pf),
        "prefilter_by_signal": dict(sorted(Counter(s for h in pf.values() for s in h).items())),
        "covered_clients": sum(1 for c in ok if c["sb379_covered"] and c["slug"] in fetched_ok),
    }

    # ---------- full run ----------
    run_all = load_run(ROOT / "runs" / "all" / "run1.json")
    checks = P.checked(run_all, rows, spec) if run_all else {}
    accts = P.accounts(checks, rows, spec, clients, upcoming, as_of) if checks else []
    notes = Counter(n.split(": ", 1)[-1] for c in checks.values() for n in c["notes"])
    data["claude_read"] = len(checks)
    data["claude_hits"] = sum(1 for c in checks.values() if c["hits"])
    data["check_notes"] = dict(sorted(notes.items()))

    # ---------- eval on the hand-labeled sample ----------
    # labeled items that fell out of the data (archive-dump events) leave the eval; the labels file itself is unchanged
    gone = sorted(x["id"] for x in labels if x["id"] not in rows)
    labels = [x for x in labels if x["id"] in rows]
    truth = {x["id"]: set(x["signals"]) for x in labels}
    ev = {
        "labeled": len(labels),
        "labeled_dropped_with_archive_events": gone,
        "strata": dict(sorted(Counter(x["stratum"] for x in labels).items())),
    }
    if labels:
        ev["keyword_only"] = P.prf({i: set(pf.get(i, ())) for i in truth}, truth)
        runs = []
        for k in (1, 2, 3):
            r = load_run(ROOT / "runs" / "labeled" / f"run{k}.json")
            if not r:
                continue
            c = P.checked(r, rows, spec)
            pred = {i: {h["signal"] for h in c[i]["hits"]} if i in c else set() for i in truth}
            runs.append(pred)
            ev.setdefault("keyword_claude_runs", []).append(dict(P.prf(pred, truth), run=k))
        if runs:
            keys = ("precision", "recall")
            ev["keyword_claude_mean"] = {
                lvl: {
                    m: round(math.fsum(x[lvl][m] for x in ev["keyword_claude_runs"]) / len(runs), 4)
                    for m in keys
                    if all(x[lvl][m] is not None for x in ev["keyword_claude_runs"])
                }
                for lvl in ("item", "pair")
            }
            read = [i for i in truth if pf.get(i)]  # Claude only reads prefilter hits; the rest agree trivially
            same = [i for i in read if all(r[i] == runs[0][i] for r in runs)]
            ev["agreement"] = {"same_on_all_runs": len(same), "of": len(read), "runs": len(runs)}
            ev["cases"] = [
                {
                    "id": i,
                    "jurisdiction": rows[i]["jurisdiction"],
                    "url": rows[i]["url"],
                    "truth": sorted(truth[i]),
                    "keyword": sorted(pf.get(i, ())),
                    "runs": [sorted(r[i]) for r in runs],
                }
                for i in sorted(truth)
            ]
    dump("eval.json", ev)

    # ---------- review queue and CRM file ----------
    appr = approvals(accts, labels)
    with (OUT / "review_queue.csv").open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["rank", "account", "county", "score", "top_signal", "signals", "evidence", "status"])
        for n, a in enumerate(accts, 1):
            w.writerow(
                [
                    n,
                    a["name"],
                    a["county"],
                    f"{a['score']:.2f}",
                    a["top_signal"],
                    " ".join(a["signals"]),
                    len(a["evidence"]),
                    appr.get(a["slug"], "pending review"),
                ]
            )
    with (OUT / "crm_import.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CRM_FIELDS, lineterminator="\n")
        w.writeheader()
        for a in accts:
            if a["slug"] not in appr:
                continue
            w.writerow(
                {
                    "Company name": a["name"],
                    "Company Domain Name": "",
                    "City": a["jurisdiction"] if a["kind"] == "city" else "",
                    "County": a["county"],
                    "State/Region": "California",
                    "Signal score": f"{a['score']:.2f}",
                    "Top signal": names[a["top_signal"]],
                    "Signals": "; ".join(names[s] for s in a["signals"]),
                    "Evidence URL": a["evidence"][0]["url"],
                    "Next meeting date": a["next_meeting"],
                    "Lifecycle Stage": "lead",
                }
            )
    dump("accounts.json", [dict(a, status=appr.get(a["slug"], "pending review")) for a in accts])

    # ---------- health ----------
    ev_rows = [e for a in accts for e in a["evidence"]]
    weeks = Counter(P.week_of(e["date"]) for e in ev_rows)
    if weeks:  # every week in the window, zero weeks included, so the chart is to scale in time
        d, end = dt.date.fromisoformat(min(weeks)), dt.date.fromisoformat(P.week_of(as_of))
        while d <= end:
            weeks.setdefault(d.isoformat(), 0)
            d += dt.timedelta(days=7)
    led = P.ledger(ROOT / "runs")
    by_run = defaultdict(float)
    for x in led:
        by_run[x["run"]] += x["cost_usd"]
    health = {
        "as_of": as_of,
        "signals_per_week": dict(sorted(weeks.items())),
        "evidence_items": len(ev_rows),
        "accounts_with_signal": len(accts),
        "accounts_approved": len(appr),
        "clients_fetched": data["clients_fetched"],
        "precision_on_sample": ev.get("keyword_claude_mean", {}).get("item", {}).get("precision"),
        "dated_next_step_share": round(sum(1 for e in ev_rows if e["next_meeting"]) / len(ev_rows), 4)
        if ev_rows
        else None,
        "spend_by_run": {k: round(v, 4) for k, v in sorted(by_run.items())},
    }
    dump("health.json", health)
    dump("data_summary.json", data)
    total = math.fsum(x["cost_usd"] for x in led)
    dump(
        "spend.json",
        {
            "model": "claude-opus-5-5",
            "api": "Message Batches (50% price), spec in a cached system prompt",
            "batches": led,
            "total_usd": round(total, 4),
        },
    )
    print(
        f"{data['items']} items, {data['prefilter_hits']} prefilter hits, {len(accts)} accounts, "
        f"{len(appr)} approved, spend ${total:.2f}"
    )


if __name__ == "__main__":
    main()
