"""California cities and counties with 2024 population, from the Census Bureau's Vintage 2024 estimates.

Writes data/ca_jurisdictions.csv: name, kind (city or county), county, population, sb379_covered, name_only_in_ca
(no incorporated place in another state has the same name).
SB 379 coverage rule (CEC summary, see config/customer.yml): a city of 5,000+ people is covered unless its
county has under 150,000 people (the CEC's clarified reading); a county of 150,000+ is covered.
"""

import csv
import io
import sys
import urllib.request
from pathlib import Path

SRC = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/cities/totals/sub-est2024.csv"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "ca_jurisdictions.csv"


def load(path=None):
    if path:
        text = Path(path).read_text(encoding="latin-1")
    else:
        text = urllib.request.urlopen(SRC, timeout=60).read().decode("latin-1")
    rows = list(csv.DictReader(io.StringIO(text)))
    # how many US states have an incorporated place with this name (to tell apart same-name cities)
    states = {}
    for r in rows:
        if r["SUMLEV"] == "162":
            states.setdefault(clean(r["NAME"]), set()).add(r["STATE"])
    return [r for r in rows if r["STATE"] == "06"], states


def clean(name):
    for suf in (" city", " town", " village", " borough", " municipality"):
        name = name.removesuffix(suf)
    return name


def build(rows, states):
    counties = {r["COUNTY"]: r for r in rows if r["SUMLEV"] == "050"}
    # 157 = place part within a county; the part with the most people names the city's county
    county_of = {}
    for r in rows:
        if r["SUMLEV"] == "157":
            best = county_of.get(r["PLACE"])
            if best is None or int(r["POPESTIMATE2024"]) > int(best["POPESTIMATE2024"]):
                county_of[r["PLACE"]] = r
    out = []
    for r in rows:
        if r["SUMLEV"] == "050":
            pop = int(r["POPESTIMATE2024"])
            out.append(
                {
                    "name": r["NAME"],
                    "kind": "county",
                    "county": r["NAME"],
                    "population": pop,
                    "sb379_covered": pop >= 150000,
                    "name_only_in_ca": False,
                }
            )
        elif r["SUMLEV"] == "162" and r["FUNCSTAT"] == "A":
            pop = int(r["POPESTIMATE2024"])
            c = county_of.get(r["PLACE"])
            cname = counties[c["COUNTY"]]["NAME"] if c else ""
            cpop = int(counties[c["COUNTY"]]["POPESTIMATE2024"]) if c else 0
            name = clean(r["NAME"])
            out.append(
                {
                    "name": name,
                    "kind": "city",
                    "county": cname,
                    "population": pop,
                    "sb379_covered": pop >= 5000 and cpop >= 150000,
                    "name_only_in_ca": states.get(name) == {"06"},
                }
            )
    out.sort(key=lambda x: (x["kind"], x["name"]))
    return out


def main():
    rows = build(*load(sys.argv[1] if len(sys.argv) > 1 else None))
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["name", "kind", "county", "population", "sb379_covered", "name_only_in_ca"],
            lineterminator="\n",
        )
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} jurisdictions -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
