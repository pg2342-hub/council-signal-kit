"""Pick the stratified sample to hand-label, before any model output exists.

Strata (seeded, reproducible):
  - prefilter hits: up to 19 per signal, at most 2 per jurisdiction per signal
  - near misses: items that mention solar, permit, building or software but fail the prefilter (30)
  - plain misses: other items (12)
Writes data/label_sample.jsonl (id, jurisdiction, date, url, text, stratum). Labels go in data/labels.jsonl.
"""

import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from signalkit import pipeline as P

PER_SIGNAL, NEAR, PLAIN, SEED = 19, 30, 12, 20261210
NEAR_RE = re.compile(r"\b(solar|permit\w*|building|software)\b", re.IGNORECASE)


def main():
    spec, _ = P.load_config()
    rows = P.load_items()
    hits = P.prefilter_hits(rows, spec)
    rng = random.Random(SEED)
    picked, strata = [], {}
    for s in spec["signals"]:
        pool = sorted(i for i, h in hits.items() if s["id"] in h and i not in strata)
        rng.shuffle(pool)
        per_j = Counter()
        n = 0
        for i in pool:
            j = i.split(":")[0]
            if per_j[j] >= 2:
                continue
            per_j[j] += 1
            strata[i] = f"prefilter:{s['id']}"
            picked.append(i)
            n += 1
            if n == PER_SIGNAL:
                break
    misses = [r for r in rows if r["id"] not in hits]
    near = sorted(r["id"] for r in misses if NEAR_RE.search(r["text"]))
    plain = sorted(r["id"] for r in misses if not NEAR_RE.search(r["text"]))
    for pool, n, name in ((near, NEAR, "near_miss"), (plain, PLAIN, "plain_miss")):
        rng.shuffle(pool)
        for i in pool[:n]:
            strata[i] = name
            picked.append(i)
    by_id = {r["id"]: r for r in rows}
    out = ROOT / "data" / "label_sample.jsonl"
    with out.open("w") as f:
        for i in sorted(picked):
            r = by_id[i]
            rec = {k: r[k] for k in ("id", "jurisdiction", "body", "date", "url", "text")}
            f.write(json.dumps(dict(rec, stratum=strata[i])) + "\n")
    print(f"{len(picked)} items -> {out.relative_to(ROOT)}", Counter(strata.values()))


if __name__ == "__main__":
    main()
