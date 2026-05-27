# Inference Optimization Lab — Session Notes
*Date: 2026-05-27 | Models: claude-haiku-4-5, claude-sonnet-4-5, claude-opus-4-5*

---

## What This Lab Covers

Six progressively deeper sections on measuring, understanding, and optimizing Claude API performance:

1. **Metrics** — TTFT, TTC, OTPS, cost
2. **Compare Models** — benchmarking Haiku vs Sonnet vs Opus
3. **Tool Use** — round-trip latency for function calling
4. **Prompt Caching** — single-turn and multi-turn cache mechanics
5. *(Agent Metrics — extended section)*

The central thesis: **you can't optimize what you don't measure.** Every section builds a metric primitive, then uses it to make a design decision.

---

## Key Metrics

| Metric | Formula | What it tells you |
|---|---|---|
| **TTFT** | `time_at_first_token - request_start` | Perceived responsiveness — how fast the UI can start rendering |
| **TTC** | `time_at_stream_end - request_start` | Total wall-clock cost of the request |
| **OTPS** | `output_tokens / (TTC - TTFT)` | Generation throughput — tokens produced per second *after* streaming starts |
| **Cost** | `input_tokens × input_rate + output_tokens × output_rate` | Dollars per call; input and output priced separately |

### Why OTPS subtracts TTFT

TTFT is pure waiting time — network latency, model scheduling, KV cache lookup. Generation only
starts after the first token arrives. Including TTFT in the denominator conflates network speed
with model throughput and produces misleading comparisons across regions or network conditions.

```
generation_time = TTC - TTFT
OTPS = output_tokens / generation_time
```

### Why input and output tokens cost differently

Output tokens require autoregressive generation (one forward pass per token). Input tokens are
processed in a single parallel forward pass. Output is ~5–60× more expensive depending on model.
Always track both separately — a prompt that generates many tokens is fundamentally more expensive
than one with a long system prompt.

---

## Part 1: Metrics — Implementation Notes

### `_stream_request(prompt, model, max_tokens)`

The foundation helper. Uses `client.messages.stream()` as a context manager, iterating over
SSE events to capture TTFT at the `content_block_start` event, then calls
`stream.get_final_message()` after the loop to get usage stats.

**Key insight:** `get_final_message()` must be called *inside* the `with` block — the stream
connection closes on `__exit__`.

### `compute_otps(ttft, total_time, output_tokens)`

```python
gen_time = total_time - ttft
otps = output_tokens / gen_time
return otps, gen_time
```

Guard `gen_time <= 0` handles single-token or clock-skew edge cases without crashing.

### `calculate_cost(model, input_tokens, output_tokens)`

```python
input_cost  = input_tokens  * prices["input"]  / 1_000_000
output_cost = output_tokens * prices["output"] / 1_000_000
total_cost  = input_cost + output_cost
```

Pricing is per million tokens in the PRICING dict. Divide by 1,000,000 to get per-token rate.
Returns the split (not just total) so callers can see the input/output breakdown.

### `measure_streaming_latency` — composition pattern

This function does no new logic — it composes the three primitives above into a single call that
returns a `BenchmarkResult`. This is the pattern to follow when building measurement tooling:
build small, testable primitives first; compose them into higher-level functions second.

---

## Part 2: Model Comparison — What to Expect

Running 5 iterations each of Haiku, Sonnet, Opus on the same prompt produces a clear trade-off
profile:

| Model | TTFT | OTPS | Cost |
|---|---|---|---|
| Haiku | lowest | highest | lowest |
| Sonnet | mid | mid | mid |
| Opus | highest | lowest | highest |

**Haiku** is the right default for latency-sensitive or high-volume workloads (classification,
routing, summarization). **Opus** is for tasks where quality matters more than speed and cost.
**Sonnet** is the balance point for most production use cases.

The `percentile()` helper (p50, p95) is more honest than means — LLM latency has a long tail
and means are skewed by occasional slow calls.

---

## Part 3: Tool Use — Round-Trip Anatomy

### The two-call pattern

Tool use requires two API calls:

```
User prompt
    → [Call 1] Claude decides to use tool, returns tool_use block
    → [Local] Execute the tool, get result
    → [Call 2] Send tool_result back, Claude composes final answer
```

TTFT in `measure_tool_use_latency` is measured to the end of Call 1 only. Total time
covers both calls plus local execution.

### Tool schema design

```json
"operation": {
    "type": "string",
    "enum": ["add", "subtract", "multiply", "divide"]
}
"operands": {
    "type": "array",
    "items": {"type": "number"},
    "minItems": 2
}
```

**Use enums, not free text.** An enum-constrained `operation` means Claude can only emit
valid values — no fuzzy matching needed on the executor side. `minItems: 2` on operands
means the executor can safely index `[0]` and `[1]` without bounds checking.

### Tool result message format

The second call must replay the full conversation thread:

```python
messages=[
    {"role": "user", "content": original_prompt},
    {"role": "assistant", "content": first_response.content},  # includes tool_use block
    {"role": "user", "content": [{
        "type": "tool_result",
        "tool_use_id": tool_use_block.id,   # links result to specific tool call
        "content": str(result),
    }]},
]
```

`tool_use_id` is required — it links the result to the specific tool_use block. This matters
when Claude makes multiple parallel tool calls in one response.

### Tool use latency overhead

Expect tool use to add **~1.5–3× TTC** compared to a direct answer:
- Two network round-trips instead of one
- More tokens processed (tool schema in every request, tool result in second request)
- Claude's reasoning about when/whether to call the tool

**Design implication:** don't add tools to prompts that don't need them. Each tool in the
`tools` list adds tokens to every request whether it's called or not.

---

## Part 4: Prompt Caching

### How it works

```
First call  → cache WRITE: costs 1.25× normal input price, saves processed representation
Subsequent  → cache READ:  costs 0.10× normal input price (90% savings)
```

Cache TTL is 5 minutes (ephemeral). Cache key is an exact prefix of the conversation — any
change to the cached content invalidates it.

### Single-turn caching

Mark the system prompt with `cache_control`. The system must be passed as a **list of content
blocks**, not a plain string — this is what allows `cache_control` to be attached:

```python
system_block = [{
    "type": "text",
    "text": SYSTEM_PROMPT,
    "cache_control": {"type": "ephemeral"},
}]

response = client.messages.create(
    model=MODEL_SONNET,
    max_tokens=300,
    system=system_block,
    messages=[{"role": "user", "content": question}],
)
```

Call 1 (cold): `cache_creation_input_tokens` > 0, `cache_read_input_tokens` = 0 — cache written.
Call 2 (warm): `cache_creation_input_tokens` = 0, `cache_read_input_tokens` > 0 — cache hit.

The user question can differ between calls as long as the system prompt prefix is byte-identical.

**Minimum 1,024 tokens** must be in the cached block. Smaller content is processed normally.

### Multi-turn caching

In a conversation, cache grows as turns accumulate. The pattern: **before each API call**, mark
the *previous* assistant message with `cache_control`. This tells the API "cache everything up
to and including this message, so the next turn doesn't re-read it":

```python
if messages and messages[-1]["role"] == "assistant":
    messages[-1]["content"] = [{
        "type": "text",
        "text": messages[-1]["content"],   # plain string → content block
        "cache_control": {"type": "ephemeral"},
    }]
```

The cleanup loop at the start of `chat()` strips any previous `cache_control` blocks back to
plain strings first — only the *most recent* assistant turn needs the marker. Moving the
breakpoint forward each turn means the cache window grows to cover the entire conversation
history, and `cache_read_input_tokens` grows with each turn accordingly.

Watch `cache_read_input_tokens` grow across the 5-turn conversation — by Turn 3–4 the model is
reading the full prior conversation from cache and only paying for the new question.

**Design implication:** for long conversations or repeated system prompts, caching is the single
highest-ROI optimization available. A 50k-token system prompt that's cached costs $0.005/1M
tokens instead of $3/1M.

---

## Design Decisions Made in This Session

### TODOs filled in

| Cell | What | Why |
|---|---|---|
| `compute_otps` | `gen_time = total_time - ttft` | Isolates generation from network wait |
| `compute_otps` | `response.usage.output_tokens` | Token count from API, not estimated |
| `calculate_cost` | `tokens * price / 1_000_000` | Per-million pricing → per-token rate |
| `CALCULATOR_TOOL` | `enum` for operation, `array` + `minItems: 2` for operands | Constrained schema reduces executor complexity |
| `measure_tool_use_latency` | Two-call pattern with `tool_result` message | Required by Anthropic tool use API contract |
| `system_block` (Cell 34) | List with `cache_control: {"type": "ephemeral"}` | Must be a content block list, not a plain string, to attach cache_control |
| `cached_request` (Cell 34) | `client.messages.create(system=system_block, ...)` | Same system prompt prefix on each call triggers cache hit |
| `chat()` (Cell 36) | Wrap last assistant message in content block with `cache_control` | Applied before next call so API caches up to that point; stripped and re-applied each turn |

### All TODOs completed this session

---

## Key Lessons for Partner Conversations

### Metric primitives before optimization

Build the measurement layer first. You can't make an informed decision between streaming and
non-streaming, or Haiku and Sonnet, without numbers. The `BenchmarkResult` / `BenchmarkSuite`
pattern — small dataclass, `add_result`, `summary()` — is reusable across any Claude-powered
feature.

### OTPS is more useful than TTC for comparing models

TTC is sensitive to output length. If Haiku gives a shorter answer than Opus, TTC comparison
is unfair. OTPS normalizes by token count, giving a true apples-to-apples throughput comparison.

### Tool use is expensive — design for it

Every tool in the schema adds tokens to every request. Every tool call adds a round-trip.
Design tool schemas to be narrow (enum values, not open strings) and only include tools a
given prompt is likely to need. For workloads that require many tools, consider routing:
classify the intent first (cheap), then call the appropriate specialized agent with fewer tools.

### Prompt caching ROI is asymmetric

The write cost (25% premium) amortizes after 1–2 cache reads. Any system prompt over ~1k
tokens that's used more than once per 5 minutes should be cached. For batch workloads with
identical system prompts, caching can reduce input costs by 90%.

### Input vs output cost asymmetry shapes architecture

Output tokens are 5× (Haiku/Sonnet) to 5× (Opus) more expensive than input tokens.
This has architectural implications:
- Summarization (large input → small output) is cheap
- Open-ended generation (small input → large output) is expensive
- Structured JSON output with constrained schemas reduces output token count
- Ask for shorter answers when length doesn't add value

---

## Files

```
day2/02_inference-optimization/
├── Inference_Optimization.ipynb      # main lab notebook
└── NOTES_inference_optimization.md   # this file
```
