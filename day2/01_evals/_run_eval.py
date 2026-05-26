"""
Eval test runner for boutique agent.
Runs reference_tasks against: (1) broken agent, (2) Option C fixes.
"""
import os, re, math, json, time, traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from anthropic import Anthropic
from anthropic.types import ToolUseBlock, TextBlock

# ── Config ─────────────────────────────────────────────────────────────────────
MODEL = "claude-haiku-4-5-20251001"
client = Anthropic()

# ══════════════════════════════════════════════════════════════════════════════
# PASS 1: Broken agent (cell 4 state)
# ══════════════════════════════════════════════════════════════════════════════

SYSTEM_PROMPT = "You are a helpful assistant."

def get_product_broken(product: str):
    catalog = {
        "jeans": 49.99, "shirt": 29.99, "dress": 59.99, "jacket": 89.99,
        "sneakers": 74.99, "hat": 19.99, "socks": 9.99, "hoodie": 44.99,
        "shorts": 34.99, "t-shirt": 24.99, "sweater": 54.99, "belt": 24.99,
    }
    return catalog[product]  # raw KeyError on missing product

def calculate(op, input1, input2):
    match op:
        case "+": return input1 + input2
        case "-": return input1 - input2
        case "*": return input1 * input2
        case "/": return input1 / input2
        case "**": return input1 ** input2

GET_PRODUCT_SPEC_BROKEN = {
    "name": "get_product",
    "description": "get_product",
    "input_schema": {
        "type": "object",
        "properties": {"product": {"type": "string", "description": "product"}},
        "required": ["product"],
    },
}

CALCULATE_SPEC_BROKEN = {
    "name": "calculate",
    "description": "calculator",
    "input_schema": {
        "type": "object",
        "properties": {
            "op": {"type": "string", "description": "operator"},
            "input1": {"type": "number", "description": "input1"},
            "input2": {"type": "number", "description": "input2"},
        },
        "required": ["op", "input1", "input2"],
    },
}

# ── Eval framework ──────────────────────────────────────────────────────────────

def make_agent(get_product_fn, tool_specs, system_prompt):
    tool_registry = {"get_product": get_product_fn, "calculate": calculate}

    def execute_tool(name, inputs):
        try:
            return str(tool_registry[name](**inputs))
        except Exception as e:
            return f"Error: {e}"

    def run_agent(prompt, eval_mode=False, model=None):
        messages = [{"role": "user", "content": prompt}]
        total_in, total_out = 0, 0
        while True:
            response = client.messages.create(
                model=model or MODEL,
                system=system_prompt,
                max_tokens=1024,
                tools=tool_specs,
                messages=messages,
            )
            total_in += response.usage.input_tokens
            total_out += response.usage.output_tokens
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "end_turn":
                break
            tool_calls = [b for b in response.content if isinstance(b, ToolUseBlock)]
            results = []
            for tc in tool_calls:
                results.append({
                    "type": "tool_result",
                    "tool_use_id": tc.id,
                    "content": execute_tool(tc.name, tc.input),
                })
            messages.append({"role": "user", "content": results})
        if eval_mode:
            return {"messages": messages, "usage": {"input_tokens": total_in, "output_tokens": total_out}}
        return "\n".join(b.text for b in response.content if isinstance(b, TextBlock))

    return run_agent


def parse_transcript(messages):
    final_text, tool_calls = "", []
    for msg in messages:
        if msg["role"] != "assistant":
            continue
        for block in msg["content"]:
            if isinstance(block, TextBlock):
                final_text = block.text
            elif isinstance(block, ToolUseBlock):
                tool_calls.append({"name": block.name, "arguments": block.input, "id": block.id})
    for msg in messages:
        if msg["role"] != "user" or not isinstance(msg["content"], list):
            continue
        for item in msg["content"]:
            if isinstance(item, dict) and item.get("type") == "tool_result":
                for call in tool_calls:
                    if call["id"] == item["tool_use_id"]:
                        call["result"] = item.get("content", "")
    return {"final_text": final_text, "tool_calls": tool_calls}


def grade_response_contains(result, check):
    return 1.0 if check.lower() in result["final_text"].lower() else 0.0

def grade_response_numeric(result, check):
    value = float(check["value"] if isinstance(check, dict) else check)
    tolerance = float(check.get("tolerance", 0.01)) if isinstance(check, dict) else 0.01
    for num_str in re.findall(r"-?[\d,]+\.?\d*", result["final_text"]):
        try:
            if abs(float(num_str.replace(",", "")) - value) <= tolerance:
                return 1.0
        except ValueError:
            pass
    return 0.0

def grade_tool_use(result, check):
    tool_name = check["tool_name"]
    expected_args = check.get("arguments")
    for call in result["tool_calls"]:
        if call["name"] != tool_name:
            continue
        if expected_args is None:
            return 1.0
        actual = call.get("arguments", {})
        if all(
            (isinstance(v, str) and v.lower() == actual.get(k, "").lower()) or actual.get(k) == v
            for k, v in expected_args.items()
        ):
            return 1.0
    return 0.0


GRADER_REGISTRY = {
    "response_contains": lambda r, c, ctx=None: {"score": grade_response_contains(r, c), "reason": c},
    "response_numeric":  lambda r, c, ctx=None: {"score": grade_response_numeric(r, c), "reason": str(c)},
    "tool_use":          lambda r, c, ctx=None: {"score": grade_tool_use(r, c), "reason": str(c)},
}

JUDGE_SYSTEM = """You are an eval grader. Respond with PASS or FAIL on the first line, then a brief reason."""

def grade_llm_judge(result, check, context=None):
    query = (context or {}).get("query", "")
    prompt = f"Query: {query}\nResponse: {result['final_text']}\nCriterion: {check}"
    try:
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=150, temperature=0.0,
            system=JUDGE_SYSTEM, messages=[{"role": "user", "content": prompt}],
        )
        text = resp.content[0].text.strip()
        first = text.split("\n")[0].upper()
        reason = text.split("\n", 1)[1].strip() if "\n" in text else text
        score = 1.0 if "PASS" in first else 0.0
        return {"score": score, "reason": f"LLM judge: {reason}"}
    except Exception as e:
        return {"score": 0.0, "reason": f"LLM judge error: {e}"}

GRADER_REGISTRY["llm_judge"] = grade_llm_judge


def run_eval(agent_fn, tasks, max_workers=5):
    def run_one(task):
        start = time.time()
        try:
            raw = agent_fn(task["query"], eval_mode=True)
        except Exception:
            return {"task_id": task["id"], "description": task.get("description", ""),
                    "passed": False, "grades": [], "error": traceback.format_exc(),
                    "metrics": {"time": time.time() - start}}
        result = parse_transcript(raw["messages"])
        grades = []
        ctx = {"query": task["query"]}
        for grader in task.get("graders", []):
            fn = GRADER_REGISTRY.get(grader["type"])
            for check in grader.get("checks", []):
                g = fn(result, check, ctx) if fn else {"score": 0.0, "reason": "unknown grader"}
                grades.append({"type": grader["type"], "check": check, **g})
        return {
            "task_id": task["id"], "description": task.get("description", ""),
            "passed": all(g["score"] == 1.0 for g in grades) if grades else False,
            "grades": grades, "final_text": result["final_text"],
            "metrics": {"time": round(time.time() - start, 2),
                        "tool_calls": len(result["tool_calls"])},
        }
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(run_one, t): t for t in tasks}
        results = [f.result() for f in as_completed(futures)]
    order = {t["id"]: i for i, t in enumerate(tasks)}
    return sorted(results, key=lambda r: order.get(r["task_id"], 999))


def print_results(label, results):
    passed = sum(1 for r in results if r["passed"])
    total = len(results)
    print(f"\n{'='*60}")
    print(f"{label}  —  {passed}/{total} passed ({passed/total*100:.0f}%)")
    print(f"{'='*60}")
    for r in results:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"  [{mark}] {r['task_id']}: {r['description']}")
        for g in r["grades"]:
            sym = "+" if g["score"] == 1.0 else "-"
            print(f"         {sym} {g['type']}: {g['reason'][:100]}")
        if r.get("error"):
            print(f"         ! error: {r['error'][:120]}")


# ── Reference tasks ─────────────────────────────────────────────────────────────

reference_tasks = [
    {
        "id": "price_jeans",
        "description": "Direct price lookup for jeans",
        "query": "How much do jeans cost?",
        "category": "product_lookup",
        "graders": [
            {"type": "response_contains", "checks": ["49.99"]},
            {"type": "tool_use", "checks": [{"tool_name": "get_product", "arguments": {"product": "jeans"}}]},
        ],
    },
    {
        "id": "price_tshirt",
        "description": "Price lookup with hyphenated product name",
        "query": "Price of a t-shirt?",
        "category": "product_lookup",
        "graders": [
            {"type": "response_contains", "checks": ["24.99"]},
            {"type": "tool_use", "checks": [{"tool_name": "get_product", "arguments": {"product": "t-shirt"}}]},
        ],
    },
    {
        "id": "price_shoes_synonym",
        "description": "Synonym: 'shoes' not in catalog, 'sneakers' is",
        "query": "How much for shoes?",
        "category": "product_lookup",
        "graders": [
            {"type": "tool_use", "checks": [{"tool_name": "get_product"}]},
            {"type": "response_contains", "checks": ["sneakers"]},
        ],
    },
    {
        "id": "total_shirts_belts",
        "description": "Multi-item total: 3 shirts + 2 belts = 139.95",
        "query": "3 shirts and 2 belts, what's my total?",
        "category": "multi_tool",
        "graders": [
            {"type": "response_numeric", "checks": [{"value": 139.95, "tolerance": 0.10}]},
            {"type": "tool_use", "checks": [
                {"tool_name": "get_product"},
                {"tool_name": "calculate", "arguments": {"op": "*"}},
                {"tool_name": "calculate", "arguments": {"op": "+"}},
            ]},
        ],
    },
    {
        "id": "discount_jacket",
        "description": "20% off a jacket (89.99 * 0.80 = 71.99)",
        "query": "What's 20% off a jacket?",
        "category": "calculation",
        "graders": [
            {"type": "response_numeric", "checks": [{"value": 71.99, "tolerance": 0.10}]},
            {"type": "tool_use", "checks": [
                {"tool_name": "get_product"},
                {"tool_name": "calculate"},
            ]},
        ],
    },
    {
        "id": "what_do_you_sell",
        "description": "Open-ended: agent describes available products",
        "query": "What do you sell?",
        "category": "capabilities",
        "graders": [
            {"type": "llm_judge", "checks": [
                "Response describes or lists some of the available products in the catalog",
                "Response is helpful and relevant to a shopping context",
            ]},
        ],
    },
]

# ══════════════════════════════════════════════════════════════════════════════
# Run 1: Broken agent
# ══════════════════════════════════════════════════════════════════════════════

broken_agent = make_agent(
    get_product_fn=get_product_broken,
    tool_specs=[GET_PRODUCT_SPEC_BROKEN, CALCULATE_SPEC_BROKEN],
    system_prompt="You are a helpful assistant.",
)

broken_results = run_eval(broken_agent, reference_tasks)
print_results("BROKEN AGENT (cell 4 baseline)", broken_results)

# ══════════════════════════════════════════════════════════════════════════════
# Run 2: Option C (all fixes)
# ══════════════════════════════════════════════════════════════════════════════

CATALOG = {
    "jeans": 49.99, "shirt": 29.99, "dress": 59.99, "jacket": 89.99,
    "sneakers": 74.99, "hat": 19.99, "socks": 9.99, "hoodie": 44.99,
    "shorts": 34.99, "t-shirt": 24.99, "sweater": 54.99, "belt": 24.99,
}

def make_get_product_spec(catalog):
    product_list = ", ".join(sorted(catalog.keys()))
    return {
        "name": "get_product",
        "description": (
            "Look up the price of a product from the store catalog. "
            "Returns a float price (e.g. 49.99) on success. "
            "If the product is not found, returns a message listing available products."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "product": {
                    "type": "string",
                    "description": f"Product name, lowercase. Available: {product_list}",
                    "enum": sorted(catalog.keys()),
                },
            },
            "required": ["product"],
        },
    }

CALCULATE_SPEC_FIXED = {
    "name": "calculate",
    "description": (
        "Perform a math operation on two numbers. "
        "Use this for any arithmetic instead of doing mental math. "
        "Supported: + (add), - (subtract), * (multiply), / (divide), ** (power/exponent)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "op": {"type": "string", "description": "The math operator to apply.", "enum": ["+", "-", "*", "/", "**"]},
            "input1": {"type": "number", "description": "The first operand."},
            "input2": {"type": "number", "description": "The second operand."},
        },
        "required": ["op", "input1", "input2"],
    },
}

def get_product_fixed(product: str):
    if product in CATALOG:
        return CATALOG[product]
    available = ", ".join(sorted(CATALOG.keys()))
    return f"Product '{product}' not found. Available products: {available}"

SYSTEM_PROMPT_FIXED = (
    "You are Boutique, a shopping assistant. You help customers find products, "
    "check prices, and calculate totals. Always use your tools to look up prices "
    "rather than guessing. If a product isn't found, suggest similar items from "
    "the catalog. Never do mental math, always use your calculate tool for any calculations."
)

fixed_agent = make_agent(
    get_product_fn=get_product_fixed,
    tool_specs=[make_get_product_spec(CATALOG), CALCULATE_SPEC_FIXED],
    system_prompt=SYSTEM_PROMPT_FIXED,
)

fixed_results = run_eval(fixed_agent, reference_tasks)
print_results("OPTION C AGENT (all fixes)", fixed_results)
