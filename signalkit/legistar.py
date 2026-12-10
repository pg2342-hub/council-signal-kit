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


def norm_body(b):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", b)).strip()[:120]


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
            try:
                body = e.read(400).decode("utf-8", "replace")
            except OSError:
                body = ""
            kind = "akamai" if "Access Denied" in body else ("token" if "token" in body.lower() else "")
            last = (
                f"HTTP {e.code}"
                + (f" ({kind})" if kind else "")
                + (f": {norm_body(body)}" if body and not kind else "")
            )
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
STATES = (
    "AL AK AZ AR CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA "
    "RI SC SD TN TX UT VT VA WA WV WI WY DC"
)
OTHER_STATE = re.compile(
    r",\s*(" + "|".join(STATES.split()) + r")\b\.?\s*\d{5}|,\s*(" + "|".join(STATES.split()) + r")\s*$"
)


def state_check(events):
    """'ca' if a meeting location names California, 'other' if one names another state, else 'none'."""
    locs = [e.get("EventLocation") or "" for e in events]
    if any(CA_HINT.search(x) for x in locs):
        return "ca"
    if any(OTHER_STATE.search(x.strip()) for x in locs):
        return "other"
    return "none"


CA_LAW = re.compile(r"\b(California|CEQA|Caltrans|CalPERS|CalRecycle|Brown Act|Cal ?OES)\b")


def matters_name_california(client):
    """Fallback evidence: recent matter titles cite California law or state agencies (CEQA, CalPERS, Caltrans...)."""
    try:
        ms = get(client, "matters", {"$top": 300, "$orderby": "MatterId desc"})
    except Skip:
        return 0
    return sum(1 for m in ms if CA_LAW.search(f"{m.get('MatterTitle') or ''} {m.get('MatterName') or ''}"))


def looks_californian(events):
    return state_check(events) == "ca"


def item_url(client, item, event):
    """Best public link for an agenda item: the legislation page if the item has a matter, else the meeting page.
    The API's MatterId is not the web page's ID, so LegislationDetail.aspx?ID=<MatterId> fails; gateway.aspx maps it."""
    mid = item.get("EventItemMatterId")
    if mid:
        return f"https://{client}.legistar.com/gateway.aspx?M=L&ID={mid}"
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
