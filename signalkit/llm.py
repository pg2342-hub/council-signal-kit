"""One place for Message Batches calls: cached system prompt, JSON schema output, cost."""

import json
import time

PRICE_IN, PRICE_OUT, PRICE_CACHE_READ, PRICE_CACHE_WRITE = 4.0, 20.0, 0.20, 5.0  # $/M, Opus 5.5 list
BATCH_DISCOUNT = 0.5
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def params(model, effort, system, schema, text, max_tokens=4000):
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming

    return MessageCreateParamsNonStreaming(
        model=model,
        max_tokens=max_tokens,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": text}],
    )


def run_batch(client, items):
    """items: list of (custom_id, params). Returns (results by id, usage, cost in dollars)."""
    from anthropic.types.messages.batch_create_params import Request

    b = client.messages.batches.create(requests=[Request(custom_id=i, params=p) for i, p in items])
    print(f"batch {b.id}: {len(items)} requests", flush=True)
    while True:
        b = client.messages.batches.retrieve(b.id)
        if b.processing_status == "ended":
            break
        time.sleep(20)
    out, usage = {}, {k: 0 for k in USAGE_KEYS}
    for r in client.messages.batches.results(b.id):
        if r.result.type != "succeeded":
            out[r.custom_id] = {"error": r.result.type}
            continue
        msg = r.result.message
        for k in usage:
            usage[k] += getattr(msg.usage, k, 0) or 0
        if msg.stop_reason == "refusal":
            out[r.custom_id] = {"error": "refusal"}
            continue
        text = next((x.text for x in msg.content if x.type == "text"), "")
        try:
            out[r.custom_id] = json.loads(text)
        except json.JSONDecodeError:
            out[r.custom_id] = {"error": "bad json"}
    cost = (
        BATCH_DISCOUNT
        * (
            usage["input_tokens"] * PRICE_IN
            + usage["output_tokens"] * PRICE_OUT
            + usage["cache_read_input_tokens"] * PRICE_CACHE_READ
            + usage["cache_creation_input_tokens"] * PRICE_CACHE_WRITE
        )
        / 1e6
    )
    return out, usage, round(cost, 4)
