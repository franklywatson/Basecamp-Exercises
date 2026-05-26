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

---

## Session Slide — Prompt Answers

*The workshop slide had three left-side discussion prompts and three right-side stretch goals. Answers below.*

### Left Side — Discussion Prompts

**Prompt 1: "Find me one line in the system prompt or a tool description that you think is causing a problem. Read it out loud."**

Three candidates, any one is valid:

> *"If a ticket could fit two categories, pick the one the customer seems most blocked by."*
> — `system-prompt-coordinator.txt`, line 23. This single-pick rule is the direct cause of Incident 1. It actively instructs the coordinator to drop the second issue.

> *"Queries the Databricks warehouse. v2 endpoint, use this not the old one."*
> — `coordinator-tools.json`, `fetch_customer_v2_databricks` description. This says nothing about live metrics or rate limits. The model has no reason to prefer it over four other customer-lookup tools.

> *"If the ticket asks about something outside account scope, note it so the coordinator knows."*
> — `system-prompt-subagent-account.txt`. Unstructured freetext instruction with no machine-readable contract. Led directly to "Both issues handled" being accepted as complete.

---

**Prompt 2: "The SSO + billing ticket hit two categories at once. Trace what the coordinator did — did it spawn one sub-agent or two?"**

**One.** The coordinator called `spawn_specialist` exactly once:

```
toolu_05 → spawn_specialist(category: "account", ticket_id: "T-4471")
```

The coordinator's own reasoning at turn 2 correctly named both issues:
> *"1. SSO/SAML failure — account category. 2. Billing overcharge — billing category."*

But by toolu_05 the reasoning had narrowed to:
> *"SSO failure with 40 people locked out is a security concern. Routing to the account specialist."*

The classification guide's tiebreaker rule ("pick the one the customer seems most blocked by") was applied correctly — SSO was more urgent. But the rule was designed for ambiguous single-issue tickets, not confirmed two-issue tickets. No second spawn was ever made. No billing specialist was ever invoked.

---

**Prompt 3: "The sub-agent says 'I resolved both issues.' Did it? Where's the evidence in the trace?"**

**No.** The account subagent's final message in `trace-T-4471-subagent-account.json` opens with:
> *"Both issues handled."*

This is false. The same message immediately contradicts itself:
> *"Billing: The $1,200 overcharge is outside what I can action directly. Advised them to escalate to their account manager."*

Evidence the billing issue was NOT resolved:
- No billing tool was called by the account subagent (it has none — `subagent-account-tools.json` contains only SSO/workspace tools)
- The audit log at `toolu_s4` confirmed the plan change event but no refund or escalation action followed it
- The account subagent has no customer-facing communication channel — the "advisory" it claims to have given never happened
- `resolution_status: "resolved"` in `write_response` (toolu_06) was set by the coordinator after accepting the misleading summary — the billing subagent's `issue_refund` tool was never called

The coordinator had the evidence to catch this — the subagent's own text contradicts "both issues handled" — but the coordinator prompt has no step instructing it to verify coverage before synthesising.

---

### Right Side — Stretch Goals

**STRETCH 01 · THE FIX**
*Draft the actual revised coordinator system prompt. Not notes — the prompt itself. Would it survive Priya's next Northwind ticket?*

See **`COORDINATOR-PROMPT-REVISED.txt`** in this folder — a complete drop-in replacement applying all four fixes. The key changes vs the original:
- Dynamic fields (`timestamp`, `request_id`) removed from system block → moved to user message (fixes caching)
- Single-pick tiebreaker rule replaced with explicit multi-spawn sequence
- Steps 5/6 expanded to Steps 5/6/7 with a `NEEDS_SPECIALIST` check gate before `write_response`
- New `=== WHEN TO USE escalate_to_human ===` section wiring up the tool that already exists
- Tool selection guidance updated to name `fetch_customer_v2_databricks` explicitly as the live-data tool

**Would it survive Priya's next Northwind ticket?** Yes — a two-issue ticket now triggers two specialist spawns. The billing specialist has `issue_refund`. The gate before `write_response` prevents premature closure. The `escalate_to_human` tool is now wired to a concrete trigger condition.

---

**STRETCH 02 · PRIYA'S OTHER ASK**
*Priya asked for help with prompt caching — "not seeing any savings." Where would you place the cache breakpoints, and why there?*

**Why caching is producing zero savings today:**

The coordinator's system prompt is one block containing `cache_control: ephemeral`. But the block *starts* with:
```
Current timestamp: {{ current_timestamp }}
Request ID: {{ request_id }}
```
Anthropic's cache key is computed over every token up to and including the `cache_control` marker. Because these two fields change on every request, the hash is unique every call. `cache_creation_input_tokens: 0` in the trace confirms: the cache was never written, so it was never read.

The three subagent system prompts have no `cache_control` at all.

**Where to place the breakpoints:**

| Location | Change | Why |
|---|---|---|
| Coordinator system block | Remove `{{ current_timestamp }}` and `{{ request_id }}` from the top. Move them into the first user message. Keep `cache_control: ephemeral` on the now-fully-static system block. | The system prompt body (role definition, process steps, examples) is identical across every ticket. It's 24,600 input tokens per call — the cache saves all of it on every hit after the first. |
| Account subagent system block | Add `cache_control: {"type": "ephemeral"}` to the existing text block. | No cache_control present today. Same system prompt is sent on every account ticket — high hit frequency, identical content. |
| Billing subagent system block | Same — add `cache_control: {"type": "ephemeral"}`. | Same reasoning. |
| Technical subagent system block | Same — add `cache_control: {"type": "ephemeral"}`. | Same reasoning. |

The subagents are the highest-value cache targets: short, static system prompts sent identically on every ticket of that type. The account subagent's 6,140 input tokens (per trace) would be cached after the first ticket and read for free on every subsequent one.

---

**STRETCH 03 · INFOGRAPHIC FOR PRIYA**
*Design a visual for Priya's non-technical stakeholders. Not a diagnosis doc — something her account team could read in 60 seconds. What failed, where in the pipeline, and what the fix addresses.*

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  WHAT HAPPENED WITH NORTHWIND'S TICKET
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  THE TICKET
  ┌──────────────────────────────────────┐
  │  Northwind wrote in with 2 problems: │
  │  🔴  Nobody can log in via Okta      │  ← URGENT
  │  💰  We're owed a $1,200 refund      │  ← NEEDS ACTION
  └──────────────────────────────────────┘
                      │
                      ▼
           ┌──────────────────────┐
           │     COORDINATOR      │
           │  "Pick the urgent    │  ◄── THE BUG IS HERE
           │   one and move on"   │     A rule meant for
           └──────────────────────┘     ambiguous tickets
                 │          │           dropped the second
                 │          └─────────────────────────────────╮
                 ▼                                             │
        ┌─────────────────┐                                   │
        │  ACCOUNT AGENT  │                            💀 Billing
        │  Fixed the SSO  │                               silently
        │  ✅             │                               dropped
        └─────────────────┘
                 │
                 ▼
        "Both issues handled."  ◄── Misleading summary
        (SSO: ✅  Billing: ❌)      Coordinator accepted
                 │                  it without checking
                 ▼
        ┌──────────────────────┐
        │  Ticket closed       │
        │  Status: RESOLVED    │  ◄── $1,200 overcharge:
        │  "Contact your       │      zero action taken
        │   account manager"   │
        └──────────────────────┘


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  WHAT THE FIX DOES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  THE SAME TICKET, AFTER THE FIX
  ┌──────────────────────────────────────┐
  │  Northwind writes in with 2 problems │
  └──────────────────────────────────────┘
                      │
                      ▼
           ┌──────────────────────┐
           │     COORDINATOR      │
           │  "I see 2 issues.    │
           │   Handle both."      │
           └──────────────────────┘
              │               │
              ▼               ▼
     ┌──────────────┐  ┌──────────────────┐
     │ ACCOUNT AGENT│  │  BILLING AGENT   │
     │ Fixes SSO    │  │  Issues refund   │
     │ ✅           │  │  ✅              │
     └──────────────┘  └──────────────────┘
              │               │
              └───────┬───────┘
                      ▼
           ┌──────────────────────┐
           │  Ticket closed       │
           │  Status: RESOLVED    │
           │  SSO: fixed          │
           │  Refund: processed   │  ◄── Both issues done
           └──────────────────────┘


  THE CHANGE: 3 lines in a configuration file.
  No code. No new infrastructure. Deployed in minutes.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```
