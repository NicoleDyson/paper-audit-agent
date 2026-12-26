"""The host sees only explicitly approved, pseudonymous quantitative findings."""

import hashlib
import json
from pathlib import Path

from .evidence import Evidence, TableInputs
from .runner import run_claim


def _project(native, token, aliases, run_aliases):
    refs = []
    for e in native["evidence"]:
        run_token = run_aliases.setdefault(e["run_id"], f"run-{len(run_aliases) + 1:02}")
        refs.append(f"{run_token}@{e['line']}")
    calc = native.get("computed") or {}
    return {
        "case": token,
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


def prepare(root, case, row=None, selection=None, *, whole=False, choices=None):
    data = TableInputs(Path(root), case)
    if whole and (row is not None or selection is not None):
        raise ValueError("use --choose T01=v1 with --all, or --row and --select for a single row")
    claims = data.claims if whole else [data.selected(row)]
    if len(claims) > 30 or any(r.error for r in claims):
        raise ValueError("private preview needs up to 30 parsed rows; inspect check --all or select a row")
    tokens = [f"T{i:02}" for i in range(1, len(claims) + 1)]
    options = dict(choices or {})
    if (options and not whole) or set(options) - set(tokens):
        raise ValueError("unknown private row alias; use preview-private --all")
    if selection is not None:
        options["T01"] = selection
    keys, projections, receipts, runs = {}, [], [], {}
    for token, item in zip(tokens, claims):
        configs = dict.fromkeys(data.variants[item.label])
        aliases = {f"v{i}": name for i, name in enumerate(configs, 1)}
        keys[token] = aliases
        if token in options and options[token] not in aliases:
            raise ValueError("choose a configuration alias shown by preview-private")
        evidence = Evidence(root, case, aliases.get(options.get(token)), item.label, inputs=data)
        result = run_claim(evidence)
        projections.append(_project(result["result"], token, aliases, runs))
        receipts.append({"case": token, "actions": result["actions"], "worker": result["worker"]})
    projection = projections if whole else projections[0]
    # Bind approval to local identities, choices and the evidence snapshot too. Only
    # the projection is returned by the tool; the digest and alias key stay local.
    binding = [
        str(data.directory),
        data.table_id,
        case,
        keys,
        options,
        data.seeds,
        [vars(c) for c in claims],
        data.ledger,
        data.records,
        projection,
    ]
    payload = json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
    prepared = {
        "projection": projection,
        "approval": hashlib.sha256(payload).hexdigest(),
        "local_config_key": keys if whole else keys["T01"],
        "receipts": receipts,
    }
    if not whole:
        prepared.update(worker=receipts[0]["worker"], actions=receipts[0]["actions"])
    return prepared


def authorize(grant):
    preview = prepare(
        grant["root"],
        grant["case"],
        grant["row"],
        grant["selection"],
        whole=grant.get("whole", False),
        choices=grant.get("choices"),
    )
    if preview["approval"] != grant["approval"]:
        raise ValueError(
            "evidence or selection changed; review the new preview and supply its approval token"
        )
    return preview


def verify_answer(approved, answer):
    """Validate any model restatement against the exact, approved local findings."""
    findings = answer["findings"]
    claimed = {r["case"]: r for r in findings}
    if len(findings) != len(approved) or len(claimed) != len(approved):
        raise ValueError("host omitted or duplicated a private finding")
    if any(r["status"] == "needs_choice" for r in approved) and not (answer.get("question") or "").strip():
        raise ValueError("host omitted the author question; review the local configuration choices")
    for expected in approved:
        got = claimed.get(expected["case"], {})
        if any(
            k not in got or got[k] != expected[k] for k in ("status", "table_line", "mean", "sample_sd")
        ) or any(
            k not in got or sorted(got[k]) != sorted(expected[k])
            for k in ("refs", "missing_seeds", "candidates")
        ):
            raise ValueError("host finding disagrees with the authorized local audit; check locally")
