"""Only the approved projection of one private claim can cross the MCP boundary."""

import hashlib
import json
from pathlib import Path

from .evidence import Evidence
from .runner import audit


def prepare(root, case, row=None, selection=None):
    evidence = Evidence(Path(root), case, row=row)
    aliases = {f"v{i}": name for i, name in enumerate(evidence.candidates, 1)}
    if selection and selection not in aliases:
        raise ValueError("choose a configuration alias shown by preview-private")
    result = audit(case, root=root, row=row, selection=aliases.get(selection))
    native = result["result"]
    run_aliases = {}
    refs = []
    for e in native["evidence"]:
        token = run_aliases.setdefault(e["run_id"], f"run-{len(run_aliases) + 1:02}")
        refs.append(f"{token}@{e['line']}")
    calc = native.get("computed") or {}
    projection = {
        "case": "T01",
        "status": native["status"],
        "table_line": native["paper"]["line"],
        "claimed_mean": native["paper"]["mean"],
        "claimed_sample_sd": native["paper"]["sample_sd"],
        "mean": calc.get("mean"),
        "sample_sd": calc.get("sample_sd"),
        "refs": refs,
        "missing_seeds": native.get("missing_seeds", []),
        "candidates": list(aliases) if native["status"] == "needs_choice" else [],
        "reasons": native.get("reasons", []),
        "best_run_ids": [run_aliases[r] for r in calc.get("best_run_ids", [])],
    }
    payload = json.dumps(projection, sort_keys=True, separators=(",", ":")).encode()
    return {
        "projection": projection,
        "approval": hashlib.sha256(payload).hexdigest(),
        "local_config_key": aliases,
        "worker": result["worker"],
        "actions": result["actions"],
    }
