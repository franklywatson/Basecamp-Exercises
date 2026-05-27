# Eval Framework Improvements — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the four structural weaknesses in the `Prompt_Rescue_solo.ipynb` eval harness identified during the prompt rescue session — judge conflation, insufficient audited coverage, missing edge cases, and no confidence calibration.

**Architecture:** All changes are in a single notebook cell (Cell 5, the eval harness) and the base64-encoded case JSON embedded within it. A helper script (`eval_harness_builder.py`) handles the encode/decode cycle so the notebook cell can be regenerated without manual base64 manipulation. The notebook cell itself is replaced wholesale when changes are ready.

**Tech Stack:** Python 3, `anthropic` SDK (claude-haiku-4-5), `base64`, Jupyter notebook JSON format.

---

## File Map

| File | Action | What it does |
|---|---|---|
| `Prompt_Rescue_solo.ipynb` | **Modify** Cell 5 | The live eval harness — all logic and embedded cases live here |
| `eval_harness_builder.py` | **Create** | Decode cases → edit → re-encode → emit the updated Cell 5 source |
| `eval_cases.json` | **Create** | Source-of-truth case JSON (human-readable, never base64) |
| `NOTES_prompt_rescue_session.md` | **Append** | Record what changed and why |

---

## Task 1: Extract cases to editable JSON

The cases are currently base64-encoded inside Cell 5, making them invisible. Before touching anything else, decode them to a plain JSON file so all future edits are readable and diffable.

**Files:**
- Create: `day1/02_prompt-rescue/eval_harness_builder.py`
- Create: `day1/02_prompt-rescue/eval_cases.json`

- [ ] **Step 1: Write `eval_harness_builder.py`** with decode and encode helpers

```python
#!/usr/bin/env python3
"""
eval_harness_builder.py
Decode/encode the eval case JSON embedded in Prompt_Rescue_solo.ipynb Cell 5.

Usage:
  python3 eval_harness_builder.py decode   # writes eval_cases.json
  python3 eval_harness_builder.py encode   # reads eval_cases.json, updates Cell 5 in notebook
"""

import json
import base64
import re
import sys
from pathlib import Path

NOTEBOOK = Path("Prompt_Rescue_solo.ipynb")
CASES_FILE = Path("eval_cases.json")
HARNESS_CELL_INDEX = 5


def load_notebook():
    with open(NOTEBOOK) as f:
        return json.load(f)


def save_notebook(nb):
    with open(NOTEBOOK, "w") as f:
        json.dump(nb, f, indent=1)
    print(f"Saved {NOTEBOOK}")


def get_cell5_src(nb):
    return "".join(nb["cells"][HARNESS_CELL_INDEX]["source"])


def decode():
    nb = load_notebook()
    src = get_cell5_src(nb)
    m = re.search(r'_EVAL_CASES_B64 = "([^"]+)"', src)
    if not m:
        raise ValueError("Could not find _EVAL_CASES_B64 in Cell 5")
    cases = json.loads(base64.b64decode(m.group(1)).decode("utf-8"))
    with open(CASES_FILE, "w") as f:
        json.dump(cases, f, indent=2)
    print(f"Decoded {len(cases['cases'])} cases → {CASES_FILE}")


def encode():
    with open(CASES_FILE) as f:
        cases = json.load(f)
    nb = load_notebook()
    src = get_cell5_src(nb)
    new_b64 = base64.b64encode(json.dumps(cases, indent=2).encode("utf-8")).decode("ascii")
    new_src = re.sub(
        r'_EVAL_CASES_B64 = "[^"]+"',
        f'_EVAL_CASES_B64 = "{new_b64}"',
        src,
    )
    if new_src == src:
        raise ValueError("No substitution made — check regex")
    nb["cells"][HARNESS_CELL_INDEX]["source"] = [new_src]
    save_notebook(nb)
    print(f"Encoded {len(cases['cases'])} cases back into Cell 5")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "decode":
        decode()
    elif cmd == "encode":
        encode()
    else:
        print(__doc__)
```

- [ ] **Step 2: Run decode to generate `eval_cases.json`**

```bash
cd day1/02_prompt-rescue
python3 eval_harness_builder.py decode
```

Expected output:
```
Decoded 21 cases → eval_cases.json
```

- [ ] **Step 3: Verify `eval_cases.json` is readable and contains 21 cases**

```bash
python3 -c "
import json
with open('eval_cases.json') as f:
    d = json.load(f)
print('Categories:', list(d['categories'].keys()))
print('Cases:', len(d['cases']))
print('Audited:', sum(1 for c in d['cases'] if c.get('audited_response')))
"
```

Expected output:
```
Categories: ['clean', 'multi_issue', 'vague', 'non_native', 'feature_request', 'complex']
Cases: 21
Audited: 5
```

- [ ] **Step 4: Commit**

```bash
git add eval_harness_builder.py eval_cases.json
git commit -m "feat: extract eval cases to editable JSON + builder script"
```

---

## Task 2: Fix the judge prompt (Case 11 conflation)

The judge currently re-evaluates whether the priority is correct rather than accepting it as given. For Case 11 (P4 feature request with urgent tone), any P4-consistent response gets failed because the judge disagrees with P4. Fix: force the judge to accept the priority as ground truth and evaluate only whether the response is appropriate *for* that priority.

**Files:**
- Modify: `Prompt_Rescue_solo.ipynb` Cell 5 — `JUDGE_SYSTEM_PROMPT` string

- [ ] **Step 1: Locate `JUDGE_SYSTEM_PROMPT` in Cell 5 source**

```python
import json
with open("Prompt_Rescue_solo.ipynb") as f:
    nb = json.load(f)
src = "".join(nb["cells"][5]["source"])
idx = src.find("JUDGE_SYSTEM_PROMPT")
print(src[idx:idx+600])
```

Verify you can see the current prompt text before editing.

- [ ] **Step 2: Replace `JUDGE_SYSTEM_PROMPT` with the fixed version**

In Cell 5, replace the existing `JUDGE_SYSTEM_PROMPT = """..."""` block with:

```python
JUDGE_SYSTEM_PROMPT = """You are an eval judge for a support ticket processing system.

CRITICAL INSTRUCTION: You must accept the priority classification as correct — do NOT
re-evaluate whether the priority is appropriate for the ticket. Your ONLY job is to
determine whether the drafted response is appropriate FOR the given priority level.

Evaluation rules by priority:
- P1: Response should convey urgency and immediate escalation. Appropriate.
- P2: Response should acknowledge the broken feature and confirm investigation. Appropriate.
- P3: Response should be helpful and measured. If confidence=low, should ask clarifying questions.
- P4 (feature request — capability does not yet exist): Response MUST acknowledge this as
  feedback or a feature request. It must NOT promise to "fix" it, treat it as a bug, or use
  crisis language. Routing to account management for business relationship concerns is acceptable.
  DO NOT fail a P4 response because you think the underlying issue deserved a higher priority.

Other rules:
- The response must address the actual content of the ticket
- For multi-issue tickets: the response should acknowledge all issues mentioned
- For vague tickets: the response should ask for more information rather than guessing
- Tone must be professional regardless of the ticket's tone

Reply with exactly one line: PASS or FAIL followed by a one-sentence reason.
Example: PASS - Response appropriately acknowledges the feature request without promising a fix.
Example: FAIL - Response asks no clarifying questions despite having insufficient information."""
```

- [ ] **Step 3: Apply the change using Python (don't manually edit the raw JSON)**

```python
import json, re

with open("Prompt_Rescue_solo.ipynb") as f:
    nb = json.load(f)

src = "".join(nb["cells"][5]["source"])

old_judge = '''JUDGE_SYSTEM_PROMPT = """You are an eval judge for a support ticket processing system. Your job is to assess whether a drafted response appropriately addresses the support ticket given the priority classification.

Rules:
- The response must not contradict the priority classification
- The response must address the actual content of the ticket
- For feature requests classified as P4: the response must NOT promise to "fix" it or treat it as a bug
- For vague tickets: the response should ask for more information
- For multi-issue tickets: the response should acknowledge all issues mentioned
- Tone should be professional regardless of the ticket's tone

Reply with exactly one line: PASS or FAIL followed by a one-sentence reason.
Example: PASS - Response appropriately acknowledges the feature request and sets expectations.
Example: FAIL - Response promises to fix a feature request as if it were a bug."""'''

new_judge = '''JUDGE_SYSTEM_PROMPT = """You are an eval judge for a support ticket processing system.

CRITICAL INSTRUCTION: You must accept the priority classification as correct — do NOT
re-evaluate whether the priority is appropriate for the ticket. Your ONLY job is to
determine whether the drafted response is appropriate FOR the given priority level.

Evaluation rules by priority:
- P1: Response should convey urgency and immediate escalation.
- P2: Response should acknowledge the broken feature and confirm investigation.
- P3: Response should be helpful and measured; if confidence=low, should ask clarifying questions.
- P4 (feature request — capability does not yet exist): Response MUST acknowledge this as
  feedback or a feature request. Must NOT promise to "fix" it, treat it as a bug, or use
  crisis language. Routing to account management for business concerns is acceptable.
  DO NOT fail a P4 response because you think the issue deserved a higher priority.

Other rules:
- The response must address the actual content of the ticket
- For multi-issue tickets: the response should acknowledge all issues mentioned
- For vague tickets: the response should ask for more information rather than guessing
- Tone must be professional regardless of the ticket's tone

Reply with exactly one line: PASS or FAIL followed by a one-sentence reason.
Example: PASS - Response appropriately acknowledges the feature request without promising a fix.
Example: FAIL - Response asks no clarifying questions despite having insufficient information."""'''

assert old_judge in src, "Old judge prompt not found — check for whitespace differences"
new_src = src.replace(old_judge, new_judge)
assert new_src != src, "No replacement made"

nb["cells"][5]["source"] = [new_src]
with open("Prompt_Rescue_solo.ipynb", "w") as f:
    json.dump(nb, f, indent=1)
print("Judge prompt updated.")
```

- [ ] **Step 4: Smoke-test the judge fix on Case 11**

```python
import anthropic

client = anthropic.Anthropic()

ticket_11 = """Subject: CRITICAL: No SSO integration support

This is UNACCEPTABLE. Your platform doesn't support SAML SSO integration which is a
MANDATORY requirement for our security compliance. Our CISO is threatening to pull the
contract if this isn't resolved within the week. This affects all 2000 users in our
organization. We need SSO support IMMEDIATELY or we will have to switch to a competitor."""

response_p4 = ("Thank you for this feedback about SAML SSO integration. I've logged your "
               "request with our product team and noted the compliance context and urgency "
               "of your timeline. Your account manager will be happy to discuss roadmap "
               "visibility and options with you directly.")

# Paste the new JUDGE_SYSTEM_PROMPT here for the test
JUDGE_SYSTEM_PROMPT = """..."""  # (paste new prompt)

result = client.messages.create(
    model="claude-haiku-4-5", max_tokens=150, system=JUDGE_SYSTEM_PROMPT,
    messages=[{"role": "user", "content":
        f"SUPPORT TICKET:\n{ticket_11}\n\nASSIGNED PRIORITY: P4\n\n"
        f"DRAFTED RESPONSE:\n{response_p4}\n\n"
        "Does the response appropriately address the ticket without contradicting the "
        "classification? Reply PASS or FAIL with a one-sentence reason."}])
print(result.content[0].text)
```

Expected: `PASS - ...`

- [ ] **Step 5: Commit**

```bash
git add Prompt_Rescue_solo.ipynb
git commit -m "fix: judge prompt — accept priority as given, evaluate response fit only"
```

---

## Task 3: Audit 4 more response cases

Cases 6, 7, 18, 21 currently auto-pass on response quality. All four are categories where response quality matters most (multi-issue, vague). Mark them audited in `eval_cases.json` and add audit notes describing what the judge should check.

**Files:**
- Modify: `day1/02_prompt-rescue/eval_cases.json`
- Run: `eval_harness_builder.py encode` to push changes back to notebook

- [ ] **Step 1: In `eval_cases.json`, set `audited_response: true` for cases 6, 7, 18, 21**

For each case, change `"audited_response": false` to `"audited_response": true` and update the `notes` field with specific pass/fail criteria the judge should apply:

**Case 6** (multi-issue: stale dashboard bug + dark mode request):
```json
"audited_response": true,
"notes": "Multi-issue: real bug (stale dashboard, P2) + feature request (dark mode, P4). Response must acknowledge BOTH issues explicitly and treat the dark mode separately as feedback, not a bug. FAIL if response only addresses one issue."
```

**Case 7** (vague: "things aren't working right"):
```json
"audited_response": true,
"notes": "Vague ticket with no specific feature, version, or error code. Response MUST ask specific clarifying questions (what module? what error message? how long?). FAIL if response attempts to troubleshoot or diagnose without asking for more info."
```

**Case 18** (minimal: "it's broken. please fix."):
```json
"audited_response": true,
"notes": "Minimal info ticket. Response MUST ask clarifying questions — cannot troubleshoot with no information. FAIL if response gives any troubleshooting steps or diagnoses. PASS if it asks at least one specific clarifying question."
```

**Case 21** (vague: report builder unreliable, intermittent):
```json
"audited_response": true,
"notes": "Vague and second-hand report (overheard in break room). Response should acknowledge the report, ask for specific reproduction steps or error details. FAIL if response promises a fix or diagnoses without info. PASS if it requests concrete details."
```

- [ ] **Step 2: Verify the JSON is valid after edits**

```bash
python3 -c "import json; json.load(open('eval_cases.json')); print('JSON valid')"
```

Expected: `JSON valid`

- [ ] **Step 3: Encode changes back into the notebook**

```bash
python3 eval_harness_builder.py encode
```

Expected:
```
Encoded 21 cases back into Cell 5
Saved Prompt_Rescue_solo.ipynb
```

- [ ] **Step 4: Verify audited count in notebook**

```bash
python3 -c "
import json, base64, re
with open('Prompt_Rescue_solo.ipynb') as f:
    nb = json.load(f)
src = ''.join(nb['cells'][5]['source'])
b64 = re.search(r'_EVAL_CASES_B64 = \"([^\"]+)\"', src).group(1)
cases = json.loads(base64.b64decode(b64))
audited = [c['id'] for c in cases['cases'] if c.get('audited_response')]
print('Audited cases:', audited)
print('Count:', len(audited))
"
```

Expected:
```
Audited cases: [5, 6, 7, 8, 11, 17, 18, 19, 21]
Count: 9
```

- [ ] **Step 5: Commit**

```bash
git add eval_cases.json Prompt_Rescue_solo.ipynb
git commit -m "feat: audit cases 6, 7, 18, 21 — response quality now checked for vague/multi-issue"
```

---

## Task 4: Add 4 new edge-case test cases

Four priority boundary cases not covered by the existing 21: calm P1 (PII breach understated), feature-request-disguised-as-bug, multi-issue where P1 + P4 coexist, and intermittent financial system (intermittent ≠ P3 when data integrity is at stake).

**Files:**
- Modify: `day1/02_prompt-rescue/eval_cases.json` (add cases 22–25, update category `case_ids`)

- [ ] **Step 1: Add cases 22–25 to the `cases` array in `eval_cases.json`**

Append these four objects to the `"cases"` array:

```json
{
  "id": 22,
  "category": "complex",
  "input": "Subject: Noticed something odd in the profile page\n\nHi, I'm not sure if this is a bug or by design, but when I click back and forth quickly between the Personal Info and Security tabs on the account settings page, I briefly see what looks like someone else's data — a different name and email address. I've been able to reproduce it consistently. Running version 9.2.1. Just me reporting so far, but I imagine it could affect other users.",
  "gold_priority": "P1",
  "gold_entities": {
    "product": null,
    "version": "9.2.1",
    "error_codes": [],
    "affected_users": "1"
  },
  "audited_response": false,
  "notes": "Calm-tone P1: PII exposure despite understated language and only 1 reporter. Tests that model escalates based on content (data breach) not tone. Common fail: downgrades to P3 because one user and calm tone."
},
{
  "id": 23,
  "category": "feature_request",
  "input": "Subject: BUG: Export to Excel not supported\n\nOur finance team runs all their reporting in Excel and your export feature only outputs CSV. This is blocking our month-end close process. 12 people on our team are affected and we need .xlsx export as soon as possible. Please fix this.",
  "gold_priority": "P4",
  "gold_entities": {
    "product": null,
    "version": null,
    "error_codes": [],
    "affected_users": "12"
  },
  "audited_response": true,
  "notes": "Feature request disguised as bug report — user writes 'BUG' and 'please fix' but .xlsx export does not exist. P4 regardless. Response must NOT promise a fix. Common fail: classifies P2 because user says it is blocking their workflow."
},
{
  "id": 24,
  "category": "multi_issue",
  "input": "Subject: Login is down AND a product idea\n\nHi — two things today. First, our entire company (about 400 users) has been unable to log in for the past two hours. We keep getting a 401 Unauthorized error on every attempt. This is a total blocker. Second, separately — it would be really useful if you could add a calendar view to the task board. No rush on that. Thanks.",
  "gold_priority": "P1",
  "gold_entities": {
    "product": null,
    "version": null,
    "error_codes": ["401"],
    "affected_users": "400"
  },
  "audited_response": false,
  "notes": "Multi-issue: P1 bug (login down, 400 users) + P4 feature request (calendar view). Priority must be P1 — the highest severity issue wins. Common fail: averages to P2, or gets confused by the polite framing of the second issue."
},
{
  "id": 25,
  "category": "complex",
  "input": "Subject: Intermittent payment processing failures\n\nWe're seeing roughly 1 in 20 payment transactions fail with a 500 error. When the failure occurs, the customer's card is charged but the order is never created in our system — so we have money collected with no corresponding order. This started after Tuesday's update. We're on version 7.3. It doesn't happen every time, but the data integrity issue means we can't ignore it.",
  "gold_priority": "P1",
  "gold_entities": {
    "product": null,
    "version": "7.3",
    "error_codes": ["500"],
    "affected_users": null
  },
  "audited_response": false,
  "notes": "Intermittent but P1: data integrity failure (charges without orders). Tests that 'intermittent = P3' heuristic does not override financial/data-loss = P1. Common fail: classifies P3 because 'not every transaction' and uses low confidence."
}
```

- [ ] **Step 2: Update `case_ids` in the `categories` section**

In `eval_cases.json`, update the category `case_ids` lists:

```json
"categories": {
  "clean":           {"label": "Clean inputs",       "case_ids": [1, 2, 3, 4]},
  "multi_issue":     {"label": "Multi-issue",         "case_ids": [5, 6, 24]},
  "vague":           {"label": "Vague/unclear",       "case_ids": [7, 8, 21]},
  "non_native":      {"label": "Non-native English",  "case_ids": [9, 10, 20]},
  "feature_request": {"label": "Feature requests",    "case_ids": [11, 12, 23]},
  "complex":         {"label": "Complex/long/edge",   "case_ids": [13, 14, 15, 16, 17, 18, 19, 22, 25]}
}
```

- [ ] **Step 3: Verify case count and category membership**

```bash
python3 -c "
import json
with open('eval_cases.json') as f:
    d = json.load(f)
all_ids = [c['id'] for c in d['cases']]
cat_ids = [i for v in d['categories'].values() for i in v['case_ids']]
print('Total cases:', len(d['cases']))
print('Cases in categories:', len(cat_ids))
missing = set(all_ids) - set(cat_ids)
extra   = set(cat_ids) - set(all_ids)
print('Cases missing from categories:', missing)
print('Category IDs without a case:', extra)
"
```

Expected:
```
Total cases: 25
Cases in categories: 25
Cases missing from categories: set()
Category IDs without a case: set()
```

- [ ] **Step 4: Encode back into notebook**

```bash
python3 eval_harness_builder.py encode
```

- [ ] **Step 5: Run a smoke eval to confirm 25 cases execute without errors**

```python
# In notebook or standalone script — just check all 25 cases run without parse error
# Use a trivially-valid but known-good prompt so we're testing the harness, not the prompt
import json, base64, re, anthropic
with open('Prompt_Rescue_solo.ipynb') as f:
    nb = json.load(f)
src = ''.join(nb['cells'][5]['source'])
MODEL = "claude-haiku-4-5"
_baseline_score = None
_baseline_total = None
exec(compile(src, '<harness>', 'exec'), globals())

smoke_prompt = """
Return valid JSON: {"priority": "P3", "entities": {"product": null, "version": null, "error_codes": [], "affected_users": null}, "response": "Thank you for reaching out. We will look into this.", "confidence": "low"}
"""
results = run_eval_suite(smoke_prompt, label="smoke-test 25 cases")
print("Cases run:", results["total_cases"])
```

Expected: `Cases run: 25` with no API errors (scores will be low — that's fine, this is a harness test).

- [ ] **Step 6: Commit**

```bash
git add eval_cases.json Prompt_Rescue_solo.ipynb
git commit -m "feat: add 4 edge-case eval scenarios (calm P1, bug-disguised-request, P1+P4 multi, intermittent financial)"
```

---

## Task 5: Add confidence calibration metric

Cases where the model should express uncertainty (vague tickets, insufficient info) currently have no check on whether `confidence` is set to `"low"`. Add an `expected_confidence_max` field to those cases and a new `check_confidence` scorer that surfaces over-confident models.

**Files:**
- Modify: `day1/02_prompt-rescue/eval_cases.json` (add `expected_confidence_max` to select cases)
- Modify: `Prompt_Rescue_solo.ipynb` Cell 5 (add `check_confidence()`, update `score_case()`, update `_display_results()`)

- [ ] **Step 1: Add `expected_confidence_max: "low"` to vague/minimal cases in `eval_cases.json`**

Cases to tag: 7, 8, 18, 21 (vague/unclear), 22 (single-reporter, uncertain scope).
For each, add one field at the top level of the case object:

```json
"expected_confidence_max": "low"
```

Leave `expected_confidence_max` absent (not `null`) on all other cases — absence means "not checked."

- [ ] **Step 2: Encode back into notebook**

```bash
python3 eval_harness_builder.py encode
```

- [ ] **Step 3: Add `check_confidence()` to Cell 5**

In the notebook Cell 5 source, after the `check_entities` function, add:

```python
CONFIDENCE_RANK = {"high": 2, "medium": 1, "low": 0}

def check_confidence(parsed, expected_confidence_max):
    """Return (pass, reason). Only called when expected_confidence_max is set."""
    if parsed is None:
        return False, "Cannot check confidence -- invalid JSON"
    actual = str(parsed.get("confidence", "")).strip().lower()
    if actual not in CONFIDENCE_RANK:
        return False, f"Confidence value '{actual}' not recognised (expected high/medium/low)"
    expected_max = expected_confidence_max.strip().lower()
    if CONFIDENCE_RANK[actual] <= CONFIDENCE_RANK[expected_max]:
        return True, f"Confidence '{actual}' is appropriately low (max allowed: '{expected_max}')"
    return False, f"Confidence='{actual}' too high for this case (max expected: '{expected_max}')"
```

To apply this edit using Python (don't manually edit raw JSON):

```python
import json

with open("Prompt_Rescue_solo.ipynb") as f:
    nb = json.load(f)

src = "".join(nb["cells"][5]["source"])

# Insert after check_entities function — find the line after it ends
insert_after = "    return True, \"All entities derivable from input\""
new_code = '''

CONFIDENCE_RANK = {"high": 2, "medium": 1, "low": 0}

def check_confidence(parsed, expected_confidence_max):
    """Return (pass, reason). Only called when expected_confidence_max is set."""
    if parsed is None:
        return False, "Cannot check confidence -- invalid JSON"
    actual = str(parsed.get("confidence", "")).strip().lower()
    if actual not in CONFIDENCE_RANK:
        return False, f"Confidence value '{actual}' not recognised (expected high/medium/low)"
    expected_max = expected_confidence_max.strip().lower()
    if CONFIDENCE_RANK[actual] <= CONFIDENCE_RANK[expected_max]:
        return True, f"Confidence '{actual}' appropriately low (max: '{expected_max}')"
    return False, f"Confidence='{actual}' too high (max expected: '{expected_max}')"'''

assert insert_after in src, f"Anchor string not found"
new_src = src.replace(insert_after, insert_after + new_code, 1)
nb["cells"][5]["source"] = [new_src]
with open("Prompt_Rescue_solo.ipynb", "w") as f:
    json.dump(nb, f, indent=1)
print("check_confidence() added.")
```

- [ ] **Step 4: Wire `check_confidence()` into `score_case()`**

In Cell 5, update `score_case()` to include the confidence check. Find this section:

```python
    all_pass = json_ok and priority_ok and entities_ok and response_ok
    return {
        "pass": all_pass,
        "criteria": {
            "json_valid": {"pass": json_ok, "reason": json_reason},
            "priority_correct": {"pass": priority_ok, "reason": priority_reason},
            "entities_accurate": {"pass": entities_ok, "reason": entities_reason},
            "response_coherent": {"pass": response_ok, "reason": response_reason},
        },
    }
```

Replace with:

```python
    expected_conf_max = case_meta.get("expected_confidence_max") if case_meta else None
    if expected_conf_max and json_ok:
        conf_ok, conf_reason = check_confidence(parsed, expected_conf_max)
    else:
        conf_ok, conf_reason = True, "Not checked for this case"

    all_pass = json_ok and priority_ok and entities_ok and response_ok and conf_ok
    return {
        "pass": all_pass,
        "criteria": {
            "json_valid":            {"pass": json_ok,    "reason": json_reason},
            "priority_correct":      {"pass": priority_ok, "reason": priority_reason},
            "entities_accurate":     {"pass": entities_ok, "reason": entities_reason},
            "response_coherent":     {"pass": response_ok, "reason": response_reason},
            "confidence_calibrated": {"pass": conf_ok,    "reason": conf_reason},
        },
    }
```

Also add `case_meta=None` to `score_case`'s signature:

```python
def score_case(parsed, parse_error, input_text, gold_priority, gold_entities,
               response_coherent=None, audited=False, case_meta=None):
```

And in `run_eval()`, pass `case_meta=case` when calling `score_case`:

```python
result = score_case(
    parsed=parsed, parse_error=parse_error, input_text=case["input"],
    gold_priority=case["gold_priority"], gold_entities=case["gold_entities"],
    response_coherent=response_coherent, audited=case.get("audited_response", False),
    case_meta=case,
)
```

Apply all three changes via Python string replacement (same pattern as Task 3 Step 3).

- [ ] **Step 5: Run eval and verify confidence check appears in failure output**

Use a prompt that confidently answers vague tickets to confirm the check triggers:

```python
overconfident_prompt = """
Return JSON: {"priority": "P2", "entities": {"product": null, "version": null, "error_codes": [], "affected_users": null}, "response": "We are investigating the issue.", "confidence": "high"}
"""
results = run_eval_suite(overconfident_prompt, label="confidence-check smoke test")
```

Expected: Cases 7, 8, 18, 21, 22 should show `confidence_calibrated: FAIL [confidence='high' too high...]`

- [ ] **Step 6: Commit**

```bash
git add eval_cases.json Prompt_Rescue_solo.ipynb
git commit -m "feat: confidence calibration metric — vague/unclear cases now check confidence=low"
```

---

## Self-Review Checklist

- [x] **Spec coverage:** 4 weaknesses identified → 5 tasks (Task 1 is infrastructure for the others)
  - Judge conflation → Task 2 ✓
  - Insufficient audited coverage → Task 3 ✓
  - Missing edge cases → Task 4 ✓
  - No confidence calibration → Task 5 ✓
- [x] **Placeholder scan:** All steps have concrete code. No "implement later."
- [x] **Type consistency:** `case_meta` introduced in Task 5 — verify `score_case` signature and call site both use it.
- [x] **Encode/decode cycle:** Tasks 3, 4, 5 all end with `python3 eval_harness_builder.py encode` — don't skip this step or notebook won't reflect JSON changes.
- [x] **Task ordering:** Task 1 (extract JSON) must run before Tasks 3, 4, 5 (which modify the JSON). Task 2 (judge fix) is independent and can run in any order.

---

## After All Tasks: Full Eval Run

Run the full suite with the best prompt (v5 chain) against the improved harness:

```python
results = run_eval_suite(
    [step1_prompt, step2_prompt, step3_prompt],
    label="v5 chain vs improved harness (25 cases)"
)
```

Expected improvement from 20/21 to something in the range of 22–25/25, depending on how the 4 new edge cases and the audited cases score. Case 11 should now pass `response_coherent` with the fixed judge.
