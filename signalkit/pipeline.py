"""Shared steps: load config and data, apply checks, score accounts, evaluate against hand labels, health metrics."""

import datetime as dt
import json
import math
from collections import defaultdict
from pathlib import Path

import yaml

from . import items as I
from . import reader as R

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


# ---------- loading ----------
def load_config(root=ROOT):
    spec = yaml.safe_load((root / "config" / "signals.yml").read_text())
    customer = yaml.safe_load((root / "config" / "customer.yml").read_text())
    return spec, customer


def load_clients(root=ROOT):
    return json.loads((root / "data" / "clients.json").read_text())


_cache = {}


def load_items(root=ROOT):
    if root not in _cache:
        _cache[root] = I.build_items(root / "data" / "raw", load_clients(root))
    return _cache[root][0]


def load_upcoming(root=ROOT):
    load_items(root)
    return _cache[root][1]


def load_labels(root=ROOT):
    p = root / "data" / "labels.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def prefilter_hits(rows, spec):
    pf = I.Prefilter(spec)
    out = {}
    for r in rows:
        h = pf.match(r["text"])
        if h:
            out[r["id"]] = h
    return out


# ---------- spend ----------
def log_spend(runs_dir, name, n_items, usage, cost):
    p = Path(runs_dir) / "ledger.jsonl"
    rec = {"run": name, "items": n_items, "usage": usage, "cost_usd": round(cost, 4)}
    with p.open("a") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")


def ledger(runs_dir):
    p = Path(runs_dir) / "ledger.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def total_spend(runs_dir):
    return math.fsum(x["cost_usd"] for x in ledger(runs_dir))


# ---------- checks ----------
def checked(run, rows, spec):
    """Apply code checks to every answer in a run. Returns {id: {"hits": [...], "notes": [...], "why_now": str}}."""
    mult = spec["confidence_multiplier"]
    out = {}
    for i, ans in run["results"].items():
        hits, notes = R.check(ans, rows[i], spec, mult)
        out[i] = {"hits": hits, "notes": notes, "why_now": (ans or {}).get("why_now", "") if hits else ""}
    return out


# ---------- accounts ----------
def days_between(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def next_meeting(upcoming, slug, body):
    ups = upcoming.get(slug, [])
    same = [u for u in ups if u["body"] == body]
    pick = (same or ups or [None])[0]
    return pick


def accounts(checks, rows, spec, clients, upcoming, as_of):
    w = {s["id"]: s["weight"] for s in spec["signals"]}
    half = spec["recency_half_life_days"]
    mult = spec["confidence_multiplier"]
    meta = {c["slug"]: c for c in clients if c["status"] == "ok"}
    # one evidence row per (jurisdiction, matter or item, signal): a matter heard at two meetings counts once (latest)
    best = {}
    for i, c in checks.items():
        r = rows[i]
        for h in c["hits"]:
            key = (r["slug"], r["matter_id"] or i, h["signal"])
            if key not in best or r["date"] > rows[best[key][0]]["date"]:
                best[key] = (i, h)
    acc = defaultdict(list)
    for (slug, _m, sig), (i, h) in best.items():
        r = rows[i]
        age = max(days_between(r["date"], as_of), 0)
        pts = w[sig] * mult[h["confidence"]] * 0.5 ** (age / half)
        nm = next_meeting(upcoming, slug, r["body"])
        acc[slug].append(
            {
                "id": i,
                "signal": sig,
                "confidence": h["confidence"],
                "quote": h["quote"],
                "why_now": checks[i]["why_now"],
                "date": r["date"],
                "body": r["body"],
                "url": r["url"],
                "points": round(pts, 4),
                "next_meeting": nm["date"] if nm and nm["body"] == r["body"] else "",
            }
        )
    out = []
    for slug, ev in acc.items():
        ev.sort(key=lambda e: (-e["points"], e["id"]))
        by_sig = defaultdict(list)
        for e in ev:
            by_sig[e["signal"]].append(e["points"])
        top = max(sorted(by_sig), key=lambda s: math.fsum(by_sig[s]))
        # more items on the same signal add less: the k-th strongest counts 0.5^k
        score = math.fsum(p * 0.5**k for pts in by_sig.values() for k, p in enumerate(sorted(pts, reverse=True)))
        c = meta[slug]
        nm = next_meeting(upcoming, slug, ev[0]["body"])
        out.append(
            {
                "slug": slug,
                "name": c["jurisdiction"] if c["kind"] == "county" else f"City of {c['jurisdiction']}",
                "jurisdiction": c["jurisdiction"],
                "kind": c["kind"],
                "county": c["county"],
                "population": c["population"],
                "sb379_covered": c["sb379_covered"],
                "score": round(score, 2),
                "signals": sorted(by_sig),
                "top_signal": top,
                "next_meeting": nm["date"] if nm else "",
                "next_meeting_body": nm["body"] if nm else "",
                "evidence": ev,
            }
        )
    out.sort(key=lambda a: (-a["score"], a["slug"]))
    return out


# ---------- evaluation ----------
def prf(pred, truth):
    """pred, truth: {id: set(signals)}. Item level (any signal) and pair level (item, signal)."""
    ids = sorted(truth)
    tp = sum(1 for i in ids if pred.get(i) and truth[i])
    fp = sum(1 for i in ids if pred.get(i) and not truth[i])
    fn = sum(1 for i in ids if not pred.get(i) and truth[i])
    ptp = sum(len(set(pred.get(i, ())) & set(truth[i])) for i in ids)
    pfp = sum(len(set(pred.get(i, ())) - set(truth[i])) for i in ids)
    pfn = sum(len(set(truth[i]) - set(pred.get(i, ()))) for i in ids)

    def ratio(a, b):
        return round(a / b, 4) if b else None

    return {
        "items": len(ids),
        "item": {"tp": tp, "fp": fp, "fn": fn, "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn)},
        "pair": {"tp": ptp, "fp": pfp, "fn": pfn, "precision": ratio(ptp, ptp + pfp), "recall": ratio(ptp, ptp + pfn)},
    }


def week_of(day):
    d = dt.date.fromisoformat(day)
    return (d - dt.timedelta(days=d.weekday())).isoformat()
