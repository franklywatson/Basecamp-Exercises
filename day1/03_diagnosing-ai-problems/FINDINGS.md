# Meridian Diagnostic Findings
**Client:** Priya R. (Meridian)
**Date:** 2026-05-26
**Artifacts reviewed:** system prompts (coordinator + 3 subagents), tool schemas (coordinator + 3 subagents), execution traces (T-4471 coordinator + account subagent)

---

## Executive Summary

Three root causes, all fixable without architectural changes:

1. **Single-spawn rule silently drops second issues** — the coordinator is instructed to pick one category when a ticket has two. Billing was never delegated.
2. **Tool descriptions give the model no signal for live-data tools** — `fetch_customer_v2_databricks` looks identical to four other customer-lookup tools. It doesn't get called.
3. **Prompt caching produces zero savings** — dynamic fields (timestamp, request ID) are injected at the top of the cached block, poisoning the cache key on every request. Subagents have no cache pointer at all.

A fourth structural gap — no machine-readable escalation path from subagent to coordinator — amplifies problem 1.

---

## Hypothesis Verdicts

| # | Hypothesis | Verdict | Root Evidence |
|---|---|---|---|
| H1 | Coordinator can only handle single-category tickets | ✅ Confirmed (by design) | Prompt: *"If a ticket could fit two categories, pick the one the customer seems most blocked by."* `spawn_specialist` schema: single enum, no array form. |
| H2 | Metrics tool has a description/targeting problem | ✅ Confirmed (worse than expected) | 5 near-identical customer tools. `fetch_customer_v2_databricks` description: *"Queries the Databricks warehouse. v2 endpoint, use this not the old one."* — no mention of live data, metrics, or rate limits. T-4471 trace: coordinator cycled through 3 other tools and never called it. |
| H3 | Coordinator accepts incomplete resolutions without coverage check | ✅ Confirmed (compounded by misleading subagent summary) | Account subagent returned *"Both issues handled"* then immediately stated billing was out of scope. Coordinator: *"Specialist covered both. Synthesizing."* No coverage check in coordinator prompt. |
| H4 | Caching configured but misplaced or stripped | ✅ Confirmed | `cache_creation_input_tokens: 0` and `cache_read_input_tokens: 0` in both traces. Coordinator system block starts with per-request dynamic fields before `cache_control`. Subagents: no `cache_control` present at all. |

### Additional Issues Found in Artifacts

- **Tool namespace pollution**: Coordinator has 17 tools including `helper` ("General helper function"), `process` ("Process a request"), `tool_3_v2` ("Updated version of tool_3"). Noise that degrades tool selection on every ticket.
- **`resolution_status: "resolved"` is factually incorrect**: `write_response` schema offers `"escalated"`. T-4471 was closed as `resolved` with a confirmed $1,200 unresolved overcharge.
- **`escalate_to_human` exists and was never called**: The coordinator has this tool with `reason: "customer_escalation"` — the exact scenario. Nothing in the prompt tells the coordinator when to use it.
- **Billing subagent has `issue_refund` and `adjust_invoice`**: The right tools and the right agent exist. Neither was invoked because the billing specialist was never spawned.

---

## Exact Failure Chain — Ticket T-4471

```
Turn 2 (toolu_02): Coordinator correctly identifies both issues in reasoning:
  "1. SSO/SAML failure — urgent, 40 people locked out (account)
   2. Billing overcharge — downgraded Feb 26, charged Scale price Mar 1 (billing)"
          ↓
Turn 5 (toolu_05): Coordinator spawns ONLY account specialist.
  Reasoning: "SSO failure with 40 people locked out is a security concern."
  Billing silently dropped. No second spawn. No note passed.
          ↓
Account subagent (toolu_s4): Confirms billing is out of scope.
  Opens return: "Both issues handled."
  Then: "The $1,200 overcharge is outside what I can action directly.
         Advised them to escalate to their account manager."
  (Subagent has no customer channel — this advisory never happened.)
          ↓
Turn 6 (toolu_06): Coordinator reads "Both issues handled."
  Writes: "Specialist covered both. Synthesizing into customer response."
  Calls write_response with resolution_status: "resolved"
  Response: "I wasn't able to look into the March charge. Contact your account manager."
  escalate_to_human: never called
  spawn_specialist(billing): never called
```

The billing subagent has `issue_refund`. The audit log (toolu_s4) confirmed the plan change. The refund was never processed or formally escalated — it was deflected to the customer with a closed ticket.

---

## Recommendations

### Priority 1 — Fix multi-issue dispatch (prompt only, no code)

**File:** `system-prompt-coordinator.txt`

**Replace** the single-pick rule:
```
BEFORE:
If a ticket could fit two categories, pick the one the customer seems most blocked by.

AFTER:
If a ticket contains issues from multiple categories, handle ALL of them:
1. Identify every distinct issue and its category.
2. Spawn specialists in order of urgency — most urgent first.
3. After each specialist returns, check the NEEDS_SPECIALIST field in their response.
   If any categories are listed, spawn those specialists before continuing.
4. Do not call write_response until all specialists have returned.
5. Your response must address every issue the customer raised. If any issue could not be
   resolved, call escalate_to_human with reason: "customer_escalation" — do not tell the
   customer to contact their account manager.
```

---

### Priority 2 — Structured subagent return format (prompt only, no code)

Prevents Priority 1 from breaking again when subagent summaries are ambiguous.

**Files:** `system-prompt-subagent-account.txt`, `system-prompt-subagent-billing.txt`, `system-prompt-subagent-technical.txt`

**Replace** the `WHAT TO RETURN` section in each:
```
BEFORE (account):
If the ticket asks about something outside account scope, note it so the coordinator knows.

AFTER (all subagents):
Structure your return exactly as:

RESOLVED: [what you investigated and fixed]
UNRESOLVED: [issues you found but cannot action — with category and one-sentence description]
NEEDS_SPECIALIST: [comma-separated categories needing a follow-up spawn, e.g. "billing" — blank if none]

The coordinator reads NEEDS_SPECIALIST and spawns follow-up agents before writing the response.
Do not guess at resolutions outside your scope — flag them here.
```

**Add** to coordinator `=== YOUR PROCESS ===`, replacing Step 6:
```
6. CHECK NEEDS_SPECIALIST. After each specialist returns, read the NEEDS_SPECIALIST field.
   If any categories are listed, spawn those specialists now before continuing.
7. SYNTHESIZE. Only after all specialists have returned, call write_response. If any issue
   was escalated rather than resolved, use resolution_status: "escalated".
```

---

### Priority 3 — Rewrite tool descriptions for live-data tools (prompt only, no code)

**File:** `coordinator-tools.json`

**`fetch_customer_v2_databricks`** — replace description:
```
BEFORE:
"Queries the Databricks warehouse. v2 endpoint, use this not the old one."

AFTER:
"Returns live usage metrics: current-period API call counts, rate limit consumption by
endpoint, overage exposure, and usage trends. REQUIRED for any question about rate limiting,
usage overages, or 'am I hitting my limits'. Other customer tools return static plan config
only — this is the only tool with live data."
```

**File:** `subagent-technical-tools.json`

**`get_rate_limit_status`** — replace description:
```
BEFORE:
"Rate limit status"

AFTER:
"Live rate limit consumption: requests made vs limit per endpoint in the last hour, current
throttle state, and whether the customer is actively being rate-limited now. Call this FIRST
for any rate limiting question — live consumption takes precedence over static plan config."
```

**Add** to `system-prompt-subagent-technical.txt` tools section:
```
IMPORTANT: For any rate limiting question, always call get_rate_limit_status before anything
else. Do not answer based on plan config alone — the customer's live consumption is what matters.
```

---

### Priority 4 — Fix prompt caching (one code change + prompt changes)

**The problem:** `Current timestamp` and `Request ID` are injected at the top of the coordinator's system prompt block, before the `cache_control` marker. These fields change every request, making the cache key unique every call. `cache_creation_input_tokens: 0` confirms no cache was ever written. Subagent system prompts have no `cache_control` at all.

**Code change** — move dynamic fields out of the system block into the first user message:

```json
// BEFORE — coordinator system block
"system": [
  {
    "type": "text",
    "text": "Current timestamp: {{ current_timestamp }}\nRequest ID: {{ request_id }}\n\nYou are the Meridian Support Coordinator...",
    "cache_control": { "type": "ephemeral" }
  }
]

// AFTER — static content cached; dynamic fields in user turn
"system": [
  {
    "type": "text",
    "text": "You are the Meridian Support Coordinator...",
    "cache_control": { "type": "ephemeral" }
  }
]

"messages": [
  {
    "role": "user",
    "content": "Current timestamp: {{ current_timestamp }}\nRequest ID: {{ request_id }}\n\nNew ticket: T-4471"
  }
]
```

**Prompt change** — add `cache_control` to all subagent system prompts:

```json
// BEFORE — no cache_control
"system": [
  {
    "type": "text",
    "text": "You are the Meridian account specialist..."
  }
]

// AFTER
"system": [
  {
    "type": "text",
    "text": "You are the Meridian account specialist...",
    "cache_control": { "type": "ephemeral" }
  }
]
```

Apply to all three subagents (account, billing, technical). The subagent system prompts are the highest-value cache targets — identical content across every ticket for that specialist type.

---

## What to Tell Priya

| Her Ask | Answer |
|---|---|
| *"Did adding examples to the coordinator prompt help?"* | No for both reported incidents. The root causes are structural (single-spawn architecture, Priority 1) and in tool descriptions (Priority 3). Few-shot examples in the coordinator don't address either. |
| *"Will these come back?"* | Yes — every multi-issue ticket is at risk until Priority 1 + Priority 2 are in place. The pattern is systemic, not a one-off. |
| *"Why isn't caching working?"* | Dynamic timestamp and request ID injected into the cached block make the cache key unique on every call. Fix is small: move those two fields to the user message turn, and add `cache_control` to the three subagent system prompts. |
| *"Do you want to jump on a call?"* | Worth a 30-min call to walk through Priority 1 and Priority 2 together — they interact, and the `spawn_specialist` tool schema may also need a `context` field added so spawned specialists don't redundantly re-fetch customer data the coordinator already has. |

---

## What Priya's Team Did Right

Worth acknowledging on the call:
- The coordinator correctly identified both issues in its reasoning text at turn 2 — the model is working. The problem is the instruction that follows, not the model's understanding.
- The account subagent correctly identified its own scope boundary and checked the audit log to verify the billing claim before flagging it. The failure was in *how* it reported back, not *what* it found.
- The `escalate_to_human` tool exists with the right enum values. The infrastructure for correct behavior is already there — just not wired up.
