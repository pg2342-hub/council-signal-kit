"""Build docs/index.html from out/ (no model calls). Run after scripts/assemble.py.

python scripts/build_demo.py
"""

import csv
import html
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from signalkit import pipeline as P

REPO = "council-signal-kit"
SF_MAP = [
    ("Company name", "Account Name", "Standard"),
    ("Company Domain Name", "Website", "Standard"),
    ("City", "Billing City", "Standard"),
    ("County", "County__c", "Custom text"),
    ("State/Region", "Billing State/Province", "Standard"),
    ("Signal score", "Signal_Score__c", "Custom number (2 decimals)"),
    ("Top signal", "Top_Signal__c", "Custom picklist (one value per signal id)"),
    ("Signals", "Signals__c", "Custom multi-select picklist"),
    ("Evidence URL", "Evidence_URL__c", "Custom URL"),
    ("Next meeting date", "Next_Meeting_Date__c", "Custom date"),
    ("Lifecycle Stage", "Type = Prospect", "Standard"),
]


def esc(x):
    return html.escape(str(x), quote=True)


def pct(x):
    return "n/a" if x is None else f"{round(100 * x)}%"


def load(name):
    return json.loads((ROOT / "out" / name).read_text())


def week_chart(spw, sig_order):
    """Signature visual: evidence items per week, drawn to scale."""
    weeks = sorted(spw)
    if not weeks:
        return ""
    peak = max(spw.values())
    w, h, pad_l, pad_b, pad_t = 720, 220, 34, 28, 12
    bw = (w - pad_l) / len(weeks)
    step = max(1, -(-peak // 4))
    parts = []
    for t in range(0, peak + 1, step):
        y = h - pad_b - (h - pad_b - pad_t) * t / peak
        parts.append(
            f'<line x1="{pad_l}" x2="{w}" y1="{y:.1f}" y2="{y:.1f}" class="gl"/>'
            f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" class="ax">{t}</text>'
        )
    for k, wk in enumerate(weeks):
        v = spw[wk]
        bh = (h - pad_b - pad_t) * v / peak
        x = pad_l + k * bw + 2
        parts.append(
            f'<rect x="{x:.1f}" y="{h - pad_b - bh:.1f}" width="{bw - 4:.1f}" height="{bh:.1f}" rx="2" class="bar">'
            f"<title>Week of {wk}: {v} signal items</title></rect>"
        )
        if k % max(1, len(weeks) // 6) == 0:
            parts.append(f'<text x="{x:.1f}" y="{h - 8}" class="ax">{wk[5:]}</text>')
    return (
        f'<svg class="wk" viewBox="0 0 {w} {h}" role="img" aria-label="Signal items per week by meeting date">'
        + "".join(parts)
        + "</svg>"
    )


def main():
    spec, customer = P.load_config()
    sigs = [{"id": s["id"], "name": s["name"], "weight": s["weight"]} for s in spec["signals"]]
    names = {s["id"]: s["name"] for s in sigs}
    accts = load("accounts.json")
    ev = load("eval.json")
    health = load("health.json")
    data = load("data_summary.json")
    spend = load("spend.json")
    crm = list(csv.DictReader((ROOT / "out" / "crm_import.csv").open()))

    board = [
        {
            "slug": a["slug"],
            "name": a["name"],
            "county": a["county"],
            "pop": a["population"],
            "covered": a["sb379_covered"],
            "score": a["score"],
            "signals": a["signals"],
            "top": a["top_signal"],
            "status": a["status"],
            "next": a["next_meeting"],
            "nextBody": a["next_meeting_body"],
            "ev": [
                {k: e[k] for k in ("signal", "date", "body", "quote", "why_now", "url", "confidence", "points")}
                for e in a["evidence"]
            ],
        }
        for a in accts
    ]
    approved = sum(1 for a in accts if a["status"] != "pending review")
    kc = ev.get("keyword_claude_mean", {}).get("item", {})
    ko = ev.get("keyword_only", {}).get("item", {})
    runs = ev.get("keyword_claude_runs", [])
    agree = ev.get("agreement", {})
    r1 = runs[0]["item"] if runs else {}
    same_note = ", same on all 3 runs" if agree.get("same_on_all_runs") == agree.get("of") and len(runs) == 3 else ""
    positives = sum(1 for c in ev.get("cases", []) if c["truth"])
    dropped = data.get("archive_events_dropped", [])

    seg = (
        '<button type="button" role="radio" aria-checked="true" data-s="all">All&nbsp; <span>'
        f"{len(accts)}</span></button>"
        + "".join(
            f'<button type="button" role="radio" aria-checked="false" data-s="{s["id"]}">{esc(s["name"])}&nbsp; '
            f"<span>{sum(1 for a in accts if s['id'] in a['signals'])}</span></button>"
            for s in sigs
        )
    )

    # eval strip: one square per labeled item, run 1, correct = green
    cases = ev.get("cases", [])
    strip = "".join(
        f'<a class="cell {"pass" if bool(c["runs"][0]) == bool(c["truth"]) else "fail"}" href="{esc(c["url"])}" '
        f'target="_blank" rel="noopener" title="{esc(c["jurisdiction"])}: labeled '
        f'{esc(", ".join(c["truth"]) or "no signal")}; Claude {esc(", ".join(c["runs"][0]) or "no signal")}"></a>'
        for c in cases
        if c["runs"]
    )
    kstrip = "".join(
        f'<a class="cell {"pass" if bool(c["keyword"]) == bool(c["truth"]) else "fail"}" href="{esc(c["url"])}" '
        f'target="_blank" rel="noopener" title="{esc(c["jurisdiction"])}: labeled '
        f'{esc(", ".join(c["truth"]) or "no signal")}; keywords {esc(", ".join(c["keyword"]) or "no match")}"></a>'
        for c in cases
        if c["runs"]
    )
    run_rows = "".join(
        f"<tr><td>Keyword + Claude, run {r['run']}</td><td class=n>{pct(r['item']['precision'])}</td>"
        f"<td class=n>{pct(r['item']['recall'])}</td><td class=n>{r['item']['tp']} / {r['item']['fp']} / "
        f"{r['item']['fn']}</td></tr>"
        for r in runs
    )
    why_now = "".join(f'<li>{esc(w["fact"])} <a href="{esc(w["source"])}">Source</a></li>' for w in customer["why_now"])
    crm_rows = "".join(
        "<tr>"
        + "".join(
            f"<td>{esc(r[k])}</td>"
            for k in ("Company name", "County", "Signal score", "Top signal", "Next meeting date")
        )
        + f'<td><a href="{esc(r["Evidence URL"])}">Item</a></td></tr>'
        for r in crm
    )
    sf_rows = "".join(f"<tr><td>{esc(a)}</td><td class=n>{esc(b)}</td><td>{esc(c)}</td></tr>" for a, b, c in SF_MAP)
    spend_rows = "".join(
        f"<tr><td class=n>{esc(k)}</td><td class=n>${v:.2f}</td></tr>" for k, v in health["spend_by_run"].items()
    )
    sig_rows = "".join(
        f"<tr><td>{esc(s['name'])}</td><td class=n>{s['weight']}</td><td>{esc(next(x['definition'] for x in spec['signals'] if x['id'] == s['id']))}</td></tr>"
        for s in sigs
    )
    first_score = board[0]["score"] if board else 0

    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Council signal kit</title>
<meta name="description" content="Six months of California council and board agendas read for a permitting software vendor: {len(accts)} accounts with a buying signal, each with evidence links, {r1.get("tp", 0)} of {r1.get("tp", 0) + r1.get("fp", 0)} flags right on a labeled sample.">
<style>
.head{{padding:8px 0 0}}
.head h1{{margin:40px 0 14px}}
.head .lead{{max-width:40em}}
.card{{margin:36px 0 0;padding:0;border:1px solid var(--rule);border-radius:16px;background:#f7f7f5;overflow:hidden}}
.chead{{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:8px 24px;padding:18px 24px;border-bottom:1px solid var(--rule)}}
.chead h2{{all:unset;font:300 22px/1.2 var(--serif)}}
.chead p{{margin:0;color:var(--ink-2);font-size:15px}}
.sum{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border-bottom:1px solid var(--rule)}}
.sum div{{padding:16px 24px}}
.sum div+div{{border-left:1px solid var(--rule-soft)}}
.sum b{{display:block;font:300 36px/1 var(--serif);font-variant-numeric:tabular-nums}}
.sum span{{display:block;color:var(--ink-2);font-size:13px;line-height:1.35;margin-top:6px}}
.filt{{padding:16px 24px 0}}
.seg{{display:flex;width:fit-content;max-width:100%;flex-wrap:wrap;gap:2px;padding:3px;border:1px solid var(--rule);border-radius:22px;margin:0 0 16px;background:var(--paper)}}
.seg button{{min-height:34px;padding:0 14px;border:0;border-radius:999px;background:transparent;color:var(--ink-2);font:500 14px/1 var(--sans);cursor:pointer}}
.seg button span{{font-weight:400;opacity:.8}}
.seg button[aria-checked=true]{{background:var(--ink);color:var(--paper)}}
.board{{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;padding:0 24px 20px;max-height:520px;overflow:auto}}
.tile{{all:unset;box-sizing:border-box;display:grid;gap:6px;padding:14px 16px;border:1px solid var(--rule);border-radius:12px;background:var(--paper);cursor:pointer;min-width:0}}
.tile:hover,.tile:focus-visible{{border-color:var(--ink)}}
.tile[aria-pressed=true]{{border-color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink);background:var(--paper);color:var(--ink)}}
.tile b{{font:400 16px/1.25 var(--sans)}}
.tile .sc{{display:flex;align-items:baseline;gap:6px;font-size:13px;color:var(--ink-2)}}
.tile .sc strong{{font:300 26px/1 var(--serif);color:var(--ink);font-variant-numeric:tabular-nums}}
.meter{{height:4px;border-radius:2px;background:var(--rule-soft);overflow:hidden}}
.meter i{{display:block;height:100%;background:var(--green)}}
.st{{font:400 11px/1.2 var(--mono);color:var(--ink-2)}}
.st.ok{{color:var(--green-deep)}}
.detail{{border-top:1px solid var(--rule);padding:18px 24px 22px;background:var(--paper)}}
.detail h3{{margin:0 0 4px;font:300 24px/1.2 var(--serif)}}
.detail .meta{{color:var(--ink-2);font-size:14px;margin:0 0 12px}}
.evi{{display:grid;gap:10px;margin:0;padding:0;list-style:none;max-height:430px;overflow:auto}}
.evi li{{border:1px solid var(--rule-soft);border-radius:10px;padding:12px 14px;min-width:0;overflow-wrap:anywhere}}
.evi .tag{{white-space:normal;line-height:1.3}}
.evi .top{{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:baseline;font-size:13px;color:var(--ink-2)}}
.evi q{{display:block;margin:8px 0 4px;font:400 15px/1.45 var(--serif)}}
.evi p{{margin:0;font-size:14px}}
.tag{{font:400 12px/1 var(--mono);border:1px solid var(--rule);border-radius:999px;padding:4px 8px;white-space:nowrap}}
.tag.ok{{background:var(--green-wash);color:var(--green-deep);border-color:transparent}}
.layout{{display:grid;grid-template-columns:minmax(0,1fr) 270px;gap:56px;align-items:start;margin-top:8px}}
.side{{position:sticky;top:24px;margin-top:64px;display:grid;gap:22px;font-size:14px;color:var(--ink-2)}}
.side h3{{margin:0 0 6px;font:500 13px/1.3 var(--sans);color:var(--ink)}}
.side p{{margin:0}}
.side nav a{{display:block;padding:5px 0;color:var(--ink-2);text-decoration:none;border-bottom:1px solid var(--rule-soft)}}
.side nav a:hover{{color:var(--ink)}}
.side pre{{font-size:12px;margin:6px 0 0;white-space:pre-wrap}}
.point{{font-size:17px;max-width:40em}}
.n{{font-family:var(--mono);font-size:13px;font-variant-numeric:tabular-nums}}
.flow{{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px;margin:18px 0}}
.flow div{{border:1px solid var(--rule);border-radius:12px;padding:12px 14px;background:#f7f7f5}}
.flow b{{display:block;font:300 26px/1 var(--serif);font-variant-numeric:tabular-nums}}
.flow span{{display:block;font-size:13px;color:var(--ink-2);margin-top:6px;line-height:1.35}}
.erow{{display:grid;grid-template-columns:minmax(0,11em) minmax(0,1fr) 6em;gap:16px;align-items:center;padding:16px 0}}
.erow+.erow{{border-top:1px solid var(--rule-soft)}}
.erow b{{font:300 18px/1.2 var(--serif)}}
.erow .big{{font:300 30px/1 var(--serif);text-align:right}}
.erow .big span{{display:block;font:400 12px/1.3 var(--sans);color:var(--ink-2)}}
.strip{{display:grid;grid-template-columns:repeat(30,minmax(0,1fr));gap:3px}}
.cell{{display:block;aspect-ratio:1;border-radius:3px;border:1.5px solid transparent}}
.cell.pass{{background:var(--green)}}
.cell.fail{{background:var(--paper);border-color:var(--ink)}}
.legend{{display:flex;flex-wrap:wrap;gap:6px 20px;color:var(--ink-2);font-size:13px;margin-top:6px}}
.legend span{{display:inline-flex;align-items:center;gap:8px}}
.legend i{{width:12px;height:12px;border-radius:3px;border:1.5px solid transparent}}
.legend .pass{{background:var(--green)}}.legend .fail{{border-color:var(--ink)}}
.wk{{width:100%;height:auto;display:block;margin:12px 0 4px}}
.wk .bar{{fill:var(--green)}}
.wk .gl{{stroke:var(--rule-soft)}}
.wk .ax{{font:400 11px var(--mono);fill:var(--ink-2)}}
.tiles{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:16px 0}}
.tiles div{{border:1px solid var(--rule);border-radius:12px;padding:14px 16px;background:#f7f7f5}}
.tiles b{{display:block;font:300 28px/1 var(--serif);font-variant-numeric:tabular-nums}}
.tiles span{{display:block;font-size:13px;color:var(--ink-2);margin-top:6px}}
.scroll{{overflow-x:auto}}
.why li{{margin-bottom:6px}}
@media (max-width:1000px){{.layout{{grid-template-columns:minmax(0,1fr);gap:0}}.side{{position:static;margin-top:48px}}}}
@media (max-width:640px){{.sum{{grid-template-columns:1fr 1fr}}.sum div:nth-child(3){{border-left:0}}.sum div{{padding:14px 18px}}
.chead,.filt,.detail{{padding-left:18px;padding-right:18px}}.board{{padding:0 18px 18px}}.flow,.tiles{{grid-template-columns:1fr 1fr}}
.erow{{grid-template-columns:1fr auto}}.erow .strip{{grid-column:1/-1;grid-row:2}}.strip{{grid-template-columns:repeat(20,minmax(0,1fr))}}}}
</style></head><body><main>

<div class="head">
<h1>Council signal kit</h1>
<p class="lead">The first engagement for one customer, a permitting software vendor that sells instant solar permits to California building departments: six months of city council and county board agendas, read against the signals that customer buys on, turned into scored accounts with evidence links and a CRM import file.</p>
</div>

<section class="card" aria-labelledby="res-h">
  <div class="chead"><h2 id="res-h">Accounts with a buying signal</h2><p>As of <b>{esc(data["as_of"])}</b>, {data["clients_with_meetings"]} California cities and counties on Legistar</p></div>
  <div class="sum">
    <div><b>{len(accts)}</b><span>accounts with at least one signal</span></div>
    <div><b>{data.get("claude_hits", 0)}</b><span>agenda items with a signal, of {data["items"]:,} scanned</span></div>
    <div><b>{r1.get("tp", 0)} of {r1.get("tp", 0) + r1.get("fp", 0)}</b><span>flags right on {ev.get("labeled", 0)} labeled items{same_note}; only {positives} positives, so a small test</span></div>
    <div><b>{approved}</b><span>label-confirmed; every account still waits for a person's review</span></div>
  </div>
  <div class="filt"><div class="seg" role="radiogroup" aria-label="Filter accounts by signal">{seg}</div></div>
  <div class="board" id="board" aria-label="Accounts, highest score first"></div>
  <div class="detail" id="detail" aria-live="polite"></div>
</section>

<div class="layout">
<div class="content">
  <h2 id="how">How it works</h2>
  <p class="point">Code reads every agenda item first and sends only the ones that match a signal's keywords to Claude. Claude reads each one against the signal spec and must quote the item to back every signal; code drops any quote that is not in the text. Claude here is claude-opus-5-5 at low effort through the Message Batches API. Accounts are scored by signal weight and how recent the meeting was; an item counts once, at its strongest signal. In use, nothing reaches the CRM file until a person approves it.</p>
  <div class="flow">
    <div><b>{data["items"]:,}</b><span>agenda items in {data["meetings"]:,} meetings with posted items</span></div>
    <div><b>{data["prefilter_hits"]:,}</b><span>match a signal's keywords</span></div>
    <div><b>{data.get("claude_hits", 0):,}</b><span>Claude finds a signal, quote checked</span></div>
    <div><b>{len(accts)}</b><span>accounts scored</span></div>
    <div><b>{approved}</b><span>label-confirmed</span></div>
  </div>
  <div class="scroll"><table class="t"><thead><tr><th>Signal</th><th>Weight</th><th>What counts</th></tr></thead><tbody>{sig_rows}</tbody></table></div>

  <h2 id="eval">Is it right?</h2>
  <p class="point">{ev.get("labeled", 0)} agenda items labeled from the raw text before any model output existed: keyword hits for every signal, near misses and plain misses, across cities. Claude, the build agent, wrote the labels; no person has reviewed them yet. Keywords alone flag too much; Claude reading the item keeps the real ones. With only {positives} positives, read the results as counts, not rates.</p>
  <div class="erow"><div><b>Keywords only</b></div><div class="strip" aria-label="Keywords only, one square per labeled item">{kstrip}</div><div class="big">{pct(ko.get("precision"))}<span>precision</span></div></div>
  <div class="erow"><div><b>Keywords + Claude</b></div><div class="strip" aria-label="Keywords plus Claude, run 1, one square per labeled item">{strip}</div><div class="big">{pct(kc.get("precision"))}<span>precision, mean</span></div></div>
  <div class="legend"><span><i class="pass"></i>Agrees with the label</span><span><i class="fail"></i>Disagrees</span><span>One square per labeled item (run 1). Select one to open the agenda item.</span></div>
  <div class="scroll"><table class="t"><thead><tr><th>Setup</th><th>Precision</th><th>Recall</th><th>Right / false hits / missed</th></tr></thead><tbody>
  <tr><td>Keywords only</td><td class=n>{pct(ko.get("precision"))}</td><td class=n>{pct(ko.get("recall"))}</td><td class=n>{ko.get("tp", 0)} / {ko.get("fp", 0)} / {ko.get("fn", 0)}</td></tr>{run_rows}
  </tbody></table></div>
  <p class="note">Same answer on all {agree.get("runs", 0)} runs for {agree.get("same_on_all_runs", 0)} of the {agree.get("of", 0)} items Claude read. Item level: an item counts as right when it has a signal and its label has one too. Recall is measured only on these {positives} positives, all of them keyword hits; what the keyword prefilter misses is not measured. {len(ev.get("labeled_dropped_with_archive_events", []))} labeled items left the test with the archive dumps described under Data.</p>

  <h2 id="health">Health page</h2>
  <p class="point">What the engagement owner watches each week: are signals still coming in, how many accounts they touch, whether the reader is still right, and what a run costs.</p>
  <div class="tiles">
    <div><b>{health["accounts_with_signal"]}</b><span>accounts with at least one signal</span></div>
    <div><b>{pct(health["dated_next_step_share"])}</b><span>of signal items have a dated next step (the same body meets again on Legistar)</span></div>
    <div><b>${spend["total_usd"]:.2f}</b><span>total Claude spend for this build</span></div>
  </div>
  {week_chart(health["signals_per_week"], [s["id"] for s in sigs])}
  <p class="note">Signal items per week, by meeting date. Hover a bar for the count.</p>
  <div class="scroll"><table class="t"><thead><tr><th>Run</th><th>Spend</th></tr></thead><tbody>{spend_rows}</tbody></table></div>

  <h2 id="handoff">Hand-off</h2>
  <p class="point">Approved accounts go to <code>out/crm_import.csv</code> in HubSpot's company import format; in this build that means label-confirmed ones, since no person has reviewed yet. For Salesforce, the same columns map to Account fields as below.</p>
  <div class="scroll"><table class="t"><thead><tr><th>Account</th><th>County</th><th>Score</th><th>Top signal</th><th>Next meeting</th><th>Evidence</th></tr></thead><tbody>{crm_rows}</tbody></table></div>
  <div class="scroll"><table class="t"><thead><tr><th>HubSpot column</th><th>Salesforce field</th><th>Type</th></tr></thead><tbody>{sf_rows}</tbody></table></div>

  <h2 id="whynow">Why now for this customer</h2>
  <ul class="why">{why_now}</ul>
</div>

<aside class="side" aria-label="About this build">
  <nav aria-label="On this page"><a href="#res-h">Accounts</a><a href="#how">How it works</a><a href="#eval">Is it right?</a><a href="#health">Health page</a><a href="#handoff">Hand-off</a><a href="#whynow">Why now</a></nav>
  <div><h3>Data</h3><p>Public meeting records from the Legistar Web API for every California city and county I could find on it ({data["clients_fetched"]}; {data["clients_with_meetings"]} had meetings in the window), meetings from the 6 months before {esc(data["as_of"])}; population from the Census Bureau's 2024 estimates; law facts from the California Energy Commission. Dropped: {len(dropped)} archive-dump "meetings" ({", ".join(sorted({d["slug"].title() for d in dropped}))}) holding {data.get("archive_items_dropped", 0):,} old items under a recent date. The customer is described, not named. Labels were written by Claude, the build agent. Nothing is synthetic.</p></div>
  <div><h3>Run it yourself</h3><p>Python 3.12. Rebuilds every number from the recorded runs, no API key needed.</p><pre>pip install -r requirements.txt
python scripts/assemble.py
python scripts/build_demo.py</pre></div>
  <div><a class="pill" href="https://github.com/pg2342-hub/{REPO}">Code on GitHub</a></div>
</aside>
</div>
</main>
<script>
const SIGS={json.dumps(names, sort_keys=True)};
const A={json.dumps(board, sort_keys=True, separators=(",", ":"))};
const TOP={first_score};
const board=document.getElementById('board'),detail=document.getElementById('detail');
const e=s=>String(s).replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}})[c]);
let filt='all',sel=A.length?A[0].slug:null;
function show(slug){{
 sel=slug;const a=A.find(x=>x.slug===slug);
 board.querySelectorAll('.tile').forEach(t=>t.setAttribute('aria-pressed',String(t.dataset.slug===slug)));
 if(!a){{detail.innerHTML='';return}}
 const ev=a.ev.filter(x=>filt==='all'||x.signal===filt);
 detail.innerHTML=`<h3>${{e(a.name)}}</h3><p class="meta">${{e(a.county)}}, population ${{a.pop.toLocaleString('en-US')}}${{a.covered?', covered by SB 379':''}} · score ${{a.score.toFixed(2)}} · ${{a.status==='pending review'?'pending review':'label-confirmed: one item matches a sample label, no person has reviewed it'}}${{a.next?` · next ${{e(a.nextBody)}} meeting ${{e(a.next)}}`:''}}</p><ul class="evi">`+
 ev.map(x=>`<li><div class="top"><span class="tag">${{e(SIGS[x.signal])}}</span><span>${{e(x.date)}}, ${{e(x.body)}}</span><span>${{e(x.confidence)}} confidence</span><a href="${{e(x.url)}}" target="_blank" rel="noopener">${{x.url.includes('MeetingDetail')?'Open meeting on Legistar':'Open item on Legistar'}}</a></div><q>${{e(x.quote)}}</q><p>${{e(x.why_now)}}</p></li>`).join('')+'</ul>';
}}
function draw(){{
 const list=A.filter(a=>filt==='all'||a.signals.includes(filt));
 board.innerHTML=list.map(a=>`<button type="button" class="tile" data-slug="${{a.slug}}" aria-pressed="false"><b>${{e(a.name)}}</b><span class="sc"><strong>${{a.score.toFixed(1)}}</strong>score · ${{a.ev.length}} item${{a.ev.length>1?'s':''}}</span><span class="meter"><i style="width:${{Math.max(3,100*a.score/TOP).toFixed(1)}}%"></i></span><span class="st${{a.status==='pending review'?'':' ok'}}">${{a.status==='pending review'?'Pending review':'Label-confirmed'}}</span></button>`).join('');
 board.querySelectorAll('.tile').forEach(t=>t.addEventListener('click',()=>show(t.dataset.slug)));
 show(list.some(a=>a.slug===sel)?sel:(list[0]||{{}}).slug);
}}
document.querySelectorAll('.seg button').forEach(b=>b.addEventListener('click',()=>{{
 document.querySelectorAll('.seg button').forEach(x=>x.setAttribute('aria-checked',String(x===b)));filt=b.dataset.s;draw();
}}));
draw();
</script></body></html>
"""
    out = ROOT / "docs" / "index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding="utf-8")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "demo_chrome.py"), str(out), "--repo", REPO], check=True)
    print("docs/index.html", out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
