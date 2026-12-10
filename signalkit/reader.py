"""Claude reads one agenda item against the signal spec. Code checks the answer before it counts."""

import json
import re

import yaml

MODEL = "claude-opus-5-5"
EFFORT = "low"
PROMPT_VERSION = "v1"

INSTRUCTIONS = """You read one agenda item from a California city council, county board or committee meeting.
You work for a permitting software vendor. Decide whether the item shows any of the buying signals in the spec below.

Rules:
- Use only the item text. Do not use outside knowledge about the jurisdiction.
- A signal counts only if the item itself is about it, as the definition and include/exclude rules say. A word
  match is not enough: "solar" on a park lighting contract is not a signal.
- For each signal you return, copy one quote from the item text that shows it: an exact, contiguous span of at
  least 4 words, copied character for character. Code checks that the quote is in the text.
- confidence: high = the text plainly shows the signal; medium = likely but the text is thin (for example a title
  only); low = possible.
- why_now: one plain sentence a sales rep could use, saying what is happening at this jurisdiction and when, from
  the item only. Empty string if no signal.
- Return no hits if nothing in the spec fits. Most items have none.
"""


def spec_text(spec, customer):
    keep = [{k: s[k] for k in ("id", "name", "definition", "include", "exclude")} for s in spec["signals"]]
    return (
        INSTRUCTIONS
        + "\nWhat the vendor sells:\n"
        + customer["customer"]["sells"]
        + "\n\nSignal spec:\n"
        + yaml.safe_dump(keep, sort_keys=False, width=110)
    )


def schema(spec):
    ids = [s["id"] for s in spec["signals"]]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["hits", "why_now"],
        "properties": {
            "hits": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["signal", "quote", "confidence"],
                    "properties": {
                        "signal": {"type": "string", "enum": ids},
                        "quote": {"type": "string"},
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    },
                },
            },
            "why_now": {"type": "string"},
        },
    }


def item_prompt(row):
    return (
        f"Jurisdiction: {row['jurisdiction']} ({row['kind']}, {row['county']})\n"
        f"Meeting: {row['body']}, {row['date']}\n"
        f"Agenda item {row.get('agenda_number') or ''}:\n{row['text']}"
    )


def _squash(s):
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_ok(quote, text):
    q = _squash(quote or "")
    return len(q.split()) >= 4 and q in _squash(text)


def check(answer, row, spec, conf_mult):
    """Apply code checks to one answer. Returns (kept hits, notes)."""
    if not answer or "error" in answer:
        return [], [f"model error: {answer.get('error') if answer else 'missing'}"]
    ids = {s["id"] for s in spec["signals"]}
    kept, notes = [], []
    for h in answer.get("hits", []):
        if h.get("signal") not in ids:
            notes.append(f"unknown signal {h.get('signal')}")
        elif not quote_ok(h.get("quote"), row["text"]):
            notes.append(f"{h['signal']}: quote not in item text")
        elif conf_mult.get(h.get("confidence"), 0) <= 0:
            notes.append(f"{h['signal']}: low confidence, not counted")
        else:
            kept.append(h)
    seen, out = set(), []
    for h in kept:
        if h["signal"] not in seen:
            seen.add(h["signal"])
            out.append(h)
    return out, notes


def fingerprint(spec, customer):
    return json.dumps([PROMPT_VERSION, MODEL, EFFORT, spec_text(spec, customer), schema(spec)], sort_keys=True)
