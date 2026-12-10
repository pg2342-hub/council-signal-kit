"""Legistar Web API client: discover California clients, fetch meetings and agenda items.

API docs: https://webapi.legistar.com/Help . No token is needed for most clients; a client that answers with an
error or asks for a token is skipped and logged, never worked around.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://webapi.legistar.com/v1"
UA = "council-signal-kit (public research build)"
PAGE = 1000


class Skip(Exception):
    """A client that cannot be read (error, token required, not California)."""


def get(client, path, params=None, tries=3, pause=0.25):
    q = ("?" + urllib.parse.urlencode(params, safe="$ '():,")) if params else ""
    url = f"{BASE}/{client}/{path}{q}".replace(" ", "%20")
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read().decode("utf-8")
            time.sleep(pause)
            return json.loads(body)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in (400, 401, 403, 404, 500):
                break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = type(e).__name__
        time.sleep(2 * (i + 1))
    raise Skip(last or "error")


def get_all(client, path, params):
    out, skip = [], 0
    while True:
        p = dict(params, **{"$top": PAGE, "$skip": skip})
        rows = get(client, path, p)
        if not isinstance(rows, list):
            raise Skip("not a list")
        out += rows
        if len(rows) < PAGE:
            return out
        skip += PAGE


def window_filter(start, end):
    return f"EventDate ge datetime'{start}' and EventDate lt datetime'{end}'"


CA_HINT = re.compile(r"\b(CA|Calif\.?|California)\b[ ,]*9[0-6]\d{3}|\bCalifornia\b|,\s*CA\b")


def looks_californian(events):
    """True if any meeting location names California or a CA ZIP code."""
    return any(CA_HINT.search(e.get("EventLocation") or "") for e in events)


def item_url(client, item, event):
    """Best public link for an agenda item: the legislation page if the item has a matter, else the meeting page."""
    mid, guid = item.get("EventItemMatterId"), item.get("EventItemMatterGuid")
    if mid and guid:
        return f"https://{client}.legistar.com/LegislationDetail.aspx?ID={mid}&GUID={guid}"
    return event.get("EventInSiteURL") or f"https://{client}.legistar.com/Calendar.aspx"


def slim_event(e):
    keep = ("EventId", "EventGuid", "EventBodyId", "EventBodyName", "EventDate", "EventTime", "EventLocation")
    d = {k: e.get(k) for k in keep}
    d["EventInSiteURL"] = e.get("EventInSiteURL")
    return d


def slim_item(it):
    keep = (
        "EventItemId",
        "EventItemAgendaNumber",
        "EventItemTitle",
        "EventItemActionText",
        "EventItemMatterId",
        "EventItemMatterGuid",
        "EventItemMatterFile",
        "EventItemMatterName",
        "EventItemMatterType",
        "EventItemMatterStatus",
    )
    d = {k: it.get(k) for k in keep}
    att = it.get("EventItemMatterAttachments") or []
    d["Attachments"] = [a.get("MatterAttachmentName") for a in att if a.get("MatterAttachmentName")]
    return d
