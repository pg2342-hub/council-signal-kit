"""Claude reads each prefilter hit against the signal spec (Message Batches, cached spec, claude-opus-5-5).

    python scripts/classify.py --set all                  # runs/all/run1.json: every prefilter hit
    python scripts/classify.py --set labeled --runs 3     # runs/labeled/run1..3.json: labeled items that pass the prefilter
    python scripts/classify.py --set labeled --only ID,ID --runs 3   # fix loop on chosen items

Code checks happen before any model call: an item reaches Claude only if the prefilter matched. An item whose
prompt and text are unchanged keeps its recorded answer and is never paid for twice.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from signalkit import llm
from signalkit import pipeline as P
from signalkit import reader as R

STOP_AT_USD = 18.0


def spent_so_far():
    return P.total_spend(ROOT / "runs")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["all", "labeled"], required=True)
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--dry", action="store_true", help="count requests and estimate cost, no calls")
    a = ap.parse_args()

    spec, customer = P.load_config()
    rows = {r["id"]: r for r in P.load_items()}
    hits = P.prefilter_hits(rows.values(), spec)
    todo = sorted(hits)
    if a.set == "labeled":
        labeled = {x["id"] for x in P.load_labels()}
        todo = [i for i in todo if i in labeled]
    if a.only:
        keep = set(a.only.split(","))
        todo = [i for i in todo if i in keep]

    fp = R.fingerprint(spec, customer)
    system, sch = R.spec_text(spec, customer), R.schema(spec)
    prompts = {i: R.item_prompt(rows[i]) for i in todo}
    item_hash = {i: hashlib.sha256((fp + prompts[i]).encode()).hexdigest()[:12] for i in todo}
    print(f"{len(rows)} items, {len(hits)} pass the prefilter, {len(todo)} in this set")
    if a.dry:
        est = len(todo) * (900 * 4 + 160 * 20) / 1e6 * 0.5
        print(f"estimate ${est:.2f} per run (900 input + 160 output tokens per item, batch price)")
        return

    out_dir = ROOT / "runs" / a.set
    out_dir.mkdir(parents=True, exist_ok=True)
    client = None
    for k in range(1, a.runs + 1):
        path = out_dir / (f"fix{k}.json" if a.only else f"run{k}.json")
        old = json.loads(path.read_text()) if path.exists() else {}
        same = {i for i in todo if old.get("item_hash", {}).get(i) == item_hash[i] and i in old.get("results", {})}
        new = [i for i in todo if i not in same]
        if not new and len(same) == len(old.get("results", {})):
            print(f"{a.set} {path.name}: all {len(same)} reused")
            continue
        if spent_so_far() > STOP_AT_USD:
            sys.exit(f"stopping: spend is past ${STOP_AT_USD}")
        res, usage, cost = {}, {u: 0 for u in llm.USAGE_KEYS}, 0.0
        if new:
            if client is None:
                import anthropic

                client = anthropic.Anthropic()
            key = {i: hashlib.sha256(i.encode()).hexdigest()[:24] for i in new}
            back = {v: i for i, v in key.items()}
            out, usage, cost = llm.run_batch(
                client,
                [(key[i], llm.params(R.MODEL, R.EFFORT, system, sch, prompts[i], max_tokens=1200)) for i in new],
            )
            res = {back[x]: v for x, v in out.items()}
            P.log_spend(ROOT / "runs", f"{a.set}/{path.name}", len(new), usage, cost)
        for i in same:
            res[i] = old["results"][i]
        prev = old.get("usage", {}) if same else {}
        record = {
            "model": R.MODEL,
            "effort": R.EFFORT,
            "prompt_version": R.PROMPT_VERSION,
            "usage": {u: usage[u] + prev.get(u, 0) for u in usage},
            "cost_usd": round(cost + (old.get("cost_usd", 0.0) if same else 0.0), 4),
            "paid_items": len(new) + (old.get("paid_items", 0) if same else 0),
            "item_hash": {i: item_hash[i] for i in todo},
            "results": {i: res[i] for i in todo},
        }
        path.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
        print(f"{a.set} {path.name}: {len(new)} new items for ${cost:.2f}, {len(same)} reused")


if __name__ == "__main__":
    main()
