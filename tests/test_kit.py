import gzip
import json
import math
from pathlib import Path

import pytest

from signalkit import items as I
from signalkit import legistar as L
from signalkit import pipeline as P
from signalkit import reader as R

ROOT = Path(__file__).resolve().parents[1]
SPEC, CUSTOMER = P.load_config(ROOT)


def row(text, i="x:1", **kw):
    base = {
        "id": i,
        "slug": "x",
        "jurisdiction": "Test",
        "kind": "city",
        "county": "Test County",
        "body": "City Council",
    }
    base.update({"date": "2026-11-01", "agenda_number": "1", "matter_id": None, "url": "u", "text": text})
    base.update(kw)
    return base


# ---------- prefilter ----------
@pytest.mark.parametrize(
    "text,want",
    [
        ("Adopt a resolution to comply with SB 379 by implementing SolarAPP+", "online_permit_mandate"),
        ("Approve amendment No. 3 to the agreement with Accela, Inc. for permit software", "permit_system_contract"),
        ("Award on-call plan check services to three firms", "building_capacity"),
        ("Introduce an ordinance adopting the 2025 California Building Standards Code", "energy_permit_rule"),
        (
            "Accept a Local Early Action Planning (LEAP) grant to streamline permit processing",
            "permit_modernization_funding",
        ),
    ],
)
def test_prefilter_finds_each_signal(text, want):
    assert want in I.Prefilter(SPEC).match(text)


def test_prefilter_skips_plain_items():
    pf = I.Prefilter(SPEC)
    assert pf.match("Approve minutes of the October 14 meeting") == []
    assert pf.match("Proclamation recognizing Veterans Day") == []


def test_exclude_drops_weak_hits_but_never_strong_ones():
    pf = I.Prefilter(SPEC)
    assert pf.match("Appeal of conditional use permit for a solar fee waiver at 12 Main St") == []
    assert "permit_system_contract" in pf.match("Conditional use permit fees in Accela")


def test_every_signal_has_rules_and_weight():
    ids = [s["id"] for s in SPEC["signals"]]
    assert 4 <= len(ids) <= 6 and len(set(ids)) == len(ids)
    for s in SPEC["signals"]:
        assert s["definition"] and s["include"] and s["exclude"] and s["prefilter"] and s["weight"] > 0


# ---------- quote check ----------
def test_quote_must_be_in_text():
    t = "Approve the First Amendment to the Agreement with Tyler Technologies for EnerGov"
    assert R.quote_ok("agreement with Tyler Technologies for", t)
    assert R.quote_ok("Agreement  with\nTyler Technologies for", t)
    assert not R.quote_ok("agreement with Accela for permits", t)
    assert not R.quote_ok("Tyler", t)  # under 4 words


def test_check_drops_bad_quotes_and_unknown_signals_and_honors_zero_weight():
    r = row("Approve agreement with Accela Inc for the land management system replacement")
    ans = {
        "hits": [
            {"signal": "permit_system_contract", "quote": "agreement with Accela Inc for", "confidence": "high"},
            {"signal": "building_capacity", "quote": "hire ten plan checkers now", "confidence": "high"},
            {"signal": "energy_permit_rule", "quote": "the land management system replacement", "confidence": "low"},
            {"signal": "made_up", "quote": "agreement with Accela Inc for", "confidence": "high"},
        ],
        "why_now": "x",
    }
    hits, notes = R.check(ans, r, SPEC, SPEC["confidence_multiplier"])
    assert [h["signal"] for h in hits] == ["permit_system_contract", "energy_permit_rule"]
    assert len(notes) == 2
    hits, notes = R.check(ans, r, SPEC, {"high": 1.0, "medium": 0.6, "low": 0.0})
    assert [h["signal"] for h in hits] == ["permit_system_contract"] and len(notes) == 3


def test_schema_enums_match_spec():
    s = R.schema(SPEC)
    assert s["properties"]["hits"]["items"]["properties"]["signal"]["enum"] == [x["id"] for x in SPEC["signals"]]


# ---------- accounts ----------
def test_score_counts_a_matter_once_and_decays_with_age():
    rows = {
        "a:1": row("t1", "a:1", slug="a", matter_id=7, date="2026-10-01", body="Planning Commission"),
        "a:2": row("t1", "a:2", slug="a", matter_id=7, date="2026-11-01", body="City Council"),
        "b:1": row("t2", "b:1", slug="b", matter_id=9, date="2026-08-03"),
    }
    hit = [{"signal": "permit_system_contract", "quote": "q", "confidence": "high"}]
    checks = {i: {"hits": hit, "notes": [], "why_now": "w"} for i in rows}
    clients = [
        {
            "slug": s,
            "jurisdiction": s.upper(),
            "kind": "city",
            "county": "C",
            "population": 1,
            "sb379_covered": True,
            "status": "ok",
        }
        for s in "ab"
    ]
    upcoming = {"a": [{"date": "2026-12-15", "body": "City Council"}]}
    acc = P.accounts(checks, rows, SPEC, clients, upcoming, "2026-11-01")
    assert [a["slug"] for a in acc] == ["a", "b"]
    a = acc[0]
    assert len(a["evidence"]) == 1 and a["evidence"][0]["id"] == "a:2"
    assert a["score"] == 4.0 and a["next_meeting"] == "2026-12-15"
    assert math.isclose(acc[1]["score"], 2.0, abs_tol=0.01)  # 90 days old = half


def test_repeat_items_on_one_signal_add_less():
    rows = {f"a:{n}": row("t", f"a:{n}", slug="a", matter_id=n, date="2026-11-01") for n in range(3)}
    hit = [{"signal": "building_capacity", "quote": "q", "confidence": "high"}]
    checks = {i: {"hits": hit, "notes": [], "why_now": ""} for i in rows}
    clients = [
        {
            "slug": "a",
            "jurisdiction": "A",
            "kind": "city",
            "county": "C",
            "population": 1,
            "sb379_covered": True,
            "status": "ok",
        }
    ]
    acc = P.accounts(checks, rows, SPEC, clients, {}, "2026-11-01")
    assert acc[0]["score"] == 3.5  # 2 + 1 + 0.5


def test_prf_item_and_pair_levels():
    truth = {"1": {"a"}, "2": set(), "3": {"b"}, "4": {"a", "b"}}
    pred = {"1": {"a"}, "2": {"a"}, "3": set(), "4": {"a"}}
    m = P.prf(pred, truth)
    assert m["item"] == {"tp": 2, "fp": 1, "fn": 1, "precision": 0.6667, "recall": 0.6667}
    assert m["pair"]["tp"] == 2 and m["pair"]["fn"] == 2


# ---------- legistar helpers ----------
def test_item_url_prefers_legislation_page():
    it = {"EventItemMatterId": 5, "EventItemMatterGuid": "G"}
    # the API's MatterId is not the web page's ID; gateway.aspx maps it
    assert L.item_url("sanjose", it, {}) == "https://sanjose.legistar.com/gateway.aspx?M=L&ID=5"
    assert L.item_url("sanjose", {}, {"EventInSiteURL": "m"}) == "m"


def test_california_check_reads_locations():
    assert L.looks_californian([{"EventLocation": "200 E Santa Clara St, San Jose, CA 95113"}])
    assert not L.looks_californian([{"EventLocation": "5850 W Glendale Ave, Glendale, AZ 85301"}])


def test_build_items_splits_past_and_upcoming(tmp_path):
    raw = {
        "slug": "t",
        "fetched": "2026-12-01",
        "events": [
            {
                "EventDate": "2026-11-01T00:00:00",
                "EventBodyName": "City Council",
                "EventInSiteURL": "m",
                "items": [
                    {"EventItemId": 1, "EventItemTitle": "Approve Accela renewal", "Attachments": ["Staff Report"]}
                ],
            },
            {"EventDate": "2026-12-09T00:00:00", "EventBodyName": "City Council", "items": []},
        ],
    }
    (tmp_path / "t.json.gz").write_bytes(gzip.compress(json.dumps(raw).encode(), mtime=0))
    clients = [{"slug": "t", "jurisdiction": "T", "kind": "city", "county": "C", "status": "ok"}]
    rows, up = I.build_items(tmp_path, clients)
    assert len(rows) == 1 and "Attachments: Staff Report" in rows[0]["text"]
    assert up == {"t": [{"date": "2026-12-09", "body": "City Council"}]}


def test_archive_dump_events_are_dropped():
    def ev(i, n, day="2026-10-01"):
        return {"EventId": i, "EventDate": day + "T00:00:00", "items": [{}] * n}

    events = [ev(1, 20), ev(2, 25), ev(3, 30), ev(4, 1000), ev(5, 250, "2026-12-20")]
    assert I.archive_events(events, "2026-12-01") == {4}  # future events are never dropped
    assert I.archive_events([ev(1, 150), ev(2, 300)], "2026-12-01") == set()  # big but not 5x the median


def test_item_with_two_signals_counts_once_at_its_strongest():
    rows = {"a:1": row("t", "a:1", slug="a", matter_id=1, date="2026-11-01")}
    hits = [
        {"signal": "building_capacity", "quote": "q", "confidence": "high"},
        {"signal": "permit_system_contract", "quote": "q", "confidence": "high"},
    ]
    checks = {"a:1": {"hits": hits, "notes": [], "why_now": ""}}
    clients = [
        {
            "slug": "a",
            "jurisdiction": "A",
            "kind": "city",
            "county": "C",
            "population": 1,
            "sb379_covered": True,
            "status": "ok",
        }
    ]
    up = {"a": [{"date": "2026-12-15", "body": "Arts Commission"}]}
    acc = P.accounts(checks, rows, SPEC, clients, up, "2026-11-01")[0]
    assert acc["score"] == 4.0 and acc["top_signal"] == "permit_system_contract"
    assert acc["evidence"][0]["also_signals"] == ["building_capacity"]
    assert acc["next_meeting"] == ""  # another body's meeting is not a next step


# ---------- committed outputs ----------
def test_labels_have_url_and_rule():
    for x in P.load_labels(ROOT):
        assert x["url"].startswith("https://") and x["rule"]
        assert set(x["signals"]) <= {s["id"] for s in SPEC["signals"]}


def test_crm_rows_are_approved_accounts_only():
    p = ROOT / "out" / "accounts.json"
    if not p.exists():
        pytest.skip("no outputs yet")
    accts = json.loads(p.read_text())
    crm = (ROOT / "out" / "crm_import.csv").read_text().splitlines()[1:]
    assert len(crm) == sum(1 for a in accts if a["status"] != "pending review")
