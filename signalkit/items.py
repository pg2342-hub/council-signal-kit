"""Turn raw Legistar meetings into one row per agenda item, and run the code prefilter."""

import gzip
import json
import re
import statistics
from pathlib import Path

import yaml

from . import legistar as L

ROOT = Path(__file__).resolve().parents[1]


def load_signals(path=ROOT / "config" / "signals.yml"):
    return yaml.safe_load(Path(path).read_text())


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace(" ", " ")).strip()


def item_text(it):
    parts = [norm(it.get("EventItemTitle"))]
    if it.get("EventItemMatterName") and norm(it["EventItemMatterName"]) not in parts[0]:
        parts.append("Matter: " + norm(it["EventItemMatterName"]))
    if it.get("EventItemMatterType"):
        parts.append("Type: " + norm(it["EventItemMatterType"]))
    if it.get("EventItemActionText"):
        parts.append("Action: " + norm(it["EventItemActionText"]))
    if it.get("Attachments"):
        parts.append("Attachments: " + "; ".join(norm(a) for a in it["Attachments"]))
    return "\n".join(p for p in parts if p)


# A Legistar "meeting" far bigger than the client's usual one is an archive dump, not an agenda: Murrieta has two
# removed City Council placeholders (1,000 and 707 items, mostly 2023-2024 matters) and Chino one parks commission
# event with 251 items, 157 of them repeated titles. Their items carry the placeholder's date, so they would score
# as recent. Rule: drop an event with at least ARCHIVE_MIN items and more than ARCHIVE_X times the client's median.
ARCHIVE_MIN = 200
ARCHIVE_X = 5


def archive_events(events, fetched):
    past = [len(e["items"]) for e in events if (e.get("EventDate") or "")[:10] <= fetched and e["items"]]
    if not past:
        return set()
    med = statistics.median(past)
    return {
        e["EventId"]
        for e in events
        if (e.get("EventDate") or "")[:10] <= fetched
        and len(e["items"]) >= ARCHIVE_MIN
        and len(e["items"]) > ARCHIVE_X * med
    }


def build_items(raw_dir, clients, dropped=None):
    """Rows sorted by id. Upcoming meetings are kept per client for the next-meeting date.
    Archive-dump events are skipped and, if `dropped` is a list, recorded there."""
    meta = {c["slug"]: c for c in clients if c["status"] == "ok"}
    rows, upcoming = [], {}
    for path in sorted(Path(raw_dir).glob("*.json.gz")):
        raw = json.loads(gzip.decompress(path.read_bytes()))
        slug, fetched = raw["slug"], raw["fetched"]
        c = meta.get(slug)
        if not c:
            continue
        skip = archive_events(raw["events"], fetched)
        for e in raw["events"]:
            day = (e.get("EventDate") or "")[:10]
            if e.get("EventId") in skip:
                if dropped is not None:
                    dropped.append(
                        {
                            "slug": slug,
                            "event_id": e.get("EventId"),
                            "body": e.get("EventBodyName"),
                            "date": day,
                            "items": len(e["items"]),
                        }
                    )
                continue
            if day > fetched:
                upcoming.setdefault(slug, []).append({"date": day, "body": e.get("EventBodyName")})
                continue
            for it in e["items"]:
                rows.append(
                    {
                        "id": f"{slug}:{it['EventItemId']}",
                        "slug": slug,
                        "jurisdiction": c["jurisdiction"],
                        "kind": c["kind"],
                        "county": c["county"],
                        "body": e.get("EventBodyName"),
                        "event_id": e.get("EventId"),
                        "date": day,
                        "agenda_number": it.get("EventItemAgendaNumber"),
                        "matter_id": it.get("EventItemMatterId"),
                        "matter_file": it.get("EventItemMatterFile"),
                        "url": L.item_url(slug, it, e),
                        "text": item_text(it),
                    }
                )
    rows.sort(key=lambda r: r["id"])
    for v in upcoming.values():
        v.sort(key=lambda x: x["date"])
    return rows, upcoming


class Prefilter:
    def __init__(self, spec):
        self.pats = {s["id"]: [re.compile(p, re.IGNORECASE) for p in s["prefilter"]] for s in spec["signals"]}
        self.excl = [re.compile(p, re.IGNORECASE) for p in spec.get("prefilter_exclude", [])]
        self.strong = {s["id"] for s in spec["signals"] if s["weight"] >= 4}

    def match(self, text):
        """Signal ids whose patterns match, after excludes. Excludes never drop an item that hits a strong signal."""
        hits = [sid for sid, ps in self.pats.items() if any(p.search(text) for p in ps)]
        if hits and not (set(hits) & self.strong) and any(p.search(text) for p in self.excl):
            return []
        return hits
