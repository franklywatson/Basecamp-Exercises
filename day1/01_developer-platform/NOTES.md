# Developer Platform Build-Along — Notes

## Status
- [x] Setup (cell 2) — API key: paste directly into the `os.environ["ANTHROPIC_API_KEY"] = ""` line
- [x] Mock data loaded (cell 4)
- [x] Tool schemas defined (cell 6)
- [x] Agentic loop working (cell 8)
- [x] Structured output (cell 10)
- [x] Adaptive thinking / effort control (cell 14)
- [ ] Streaming (cell 20)

---

## Key concepts

### Agentic loop pattern
```python
while response.stop_reason == "tool_use":
    tool_results = []
    for block in response.content:
        if block.type == "tool_use":
            result = execute_tool(block.name, block.input)
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": block.id,   # links result back to the call
                "content": str(result)
            })
    messages.append({"role": "assistant", "content": response.content})  # pass ALL blocks, including thinking
    messages.append({"role": "user", "content": tool_results})
    response = client.messages.create(...)  # same params, updated messages
```

### Claude API stop_reason values
| stop_reason | means |
|-------------|-------|
| `"tool_use"` | Claude wants to call a tool — keep looping |
| `"end_turn"` | Final answer ready — exit loop |
| `"max_tokens"` | Hit token limit |
| `"stop_sequence"` | Hit a stop sequence |

### Tool schema structure
```python
{
    "name": "tool_name",
    "description": "...",   # critical — this is how Claude decides WHEN to call the tool
    "input_schema": {
        "type": "object",
        "properties": {
            "param": {"type": "string", "description": "..."}
        },
        "required": ["param"]
    }
}
```

### resolve_ticket status enum
`"resolved"` | `"escalated"` | `"pending"`

### Important details
- Pass `response.content` (ALL blocks) back as the assistant turn — not just text blocks. Thinking blocks must be included or Claude loses context.
- `block.id` on a `tool_use` block is what links the tool result back to the call via `tool_use_id`.
- `thinking={"type": "adaptive"}` goes on every API call in the loop.
- `output_config` with `format` constraint goes on the **final** call only — it breaks tool use if added during the loop.

---

## Structured output (cell 10)

Two blanks in the final call after the tool loop:
```python
output_config={"format": RESOLUTION_SCHEMA}   # constrains text output to JSON schema
tool_choice={"type": "none"}                  # prevents Claude calling more tools
```

Pattern: run tool loop normally → append `"Provide your structured resolution as JSON."` → one final call with both.

---

## Adaptive thinking / effort control (cell 14)

### output_config across calls
| call | output_config |
|------|--------------|
| loop calls | `{"effort": effort}` |
| final call | `{"effort": effort, "format": RESOLUTION_SCHEMA}` |

### Displaying thinking blocks
```python
for block in response.content:
    if block.type == "thinking":
        print(f"💭 Thinking:\n{block.thinking}\n")
```

### effort="high" vs effort="low" — TKT-1046 (intermittent 500 errors)
- Both correctly escalated (`escalation_needed: true`, `confidence: low`)
- `high`: ~9 solution steps, slower — deeper reasoning, infers 2am timing = likely deployment event
- `low`: ~4 solution steps, faster — still correct decision, less nuanced
- **Production routing rule**: simple/clear tickets → `low`, ambiguous/critical → `high`

### What good adaptive thinking looks like (TKT-1046 example)
- Correctly identified server-side cause (500s = TechFlow's problem, not client)
- Low confidence was honest — KB has troubleshooting steps but can't confirm root cause without server logs
- Cross-referenced KB-005 (retry backoff) as a workaround even though primary article was KB-007
- Flagged >10% error rate >1hr escalation criteria from system prompt

---

## Gotchas
- **API key**: the notebook cell sets `os.environ["ANTHROPIC_API_KEY"] = ""` which overwrites the env var — paste the key directly into that string, don't rely on the shell env.
- Retrieve key from keychain: `security find-generic-password -s anthropic-opus -w`
