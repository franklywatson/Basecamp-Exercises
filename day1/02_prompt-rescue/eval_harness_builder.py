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
