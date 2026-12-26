"""Whole-table orchestration and repeat checks; every parsed row uses the ARIS worker."""

from collections import Counter

from .evidence import DEMO, Evidence, TableInputs
from .runner import run_claim

STATES = ("match", "conflict", "insufficient", "needs_choice", "unparsed")


def results(report):
    return report["rows"] if "rows" in report else [report]


def coverage(report):
    rows = results(report)
    counts = Counter(r["status"] for r in rows)
    return {
        "total": len(rows),
        "parsed": len(rows) - counts["unparsed"],
        "verified": counts["match"] + counts["conflict"],
        **{s: counts[s] for s in STATES},
    }


def _unparsed(inputs, row):
    return {
        "case": inputs.case_id,
        "paper": inputs.paper(row),
        "status": "unparsed",
        "reasons": [row.error],
        "evidence": [],
        "computed": None,
    }


def check_case(
    case_id,
    *,
    root=DEMO / "cases",
    row=None,
    whole=False,
    selection=None,
    choices=None,
    policy="rules",
    consent=False,
    model="gpt-6.2-sol",
):
    inputs = TableInputs(root, case_id)
    if row is not None and whole:
        raise ValueError("choose --all or --row")
    targets = inputs.claims if row is None else [inputs.selected(row)]
    options = dict(choices or {})
    if selection is not None:
        if len(targets) != 1 or options:
            raise ValueError("for multiple rows use --choose 'ROW=CONFIG' for each ambiguous row")
        options[targets[0].label] = selection
    if set(options) - {t.label for t in targets if not t.error}:
        raise ValueError("configuration selection outside the requested, parsed rows")
    # Reject invalid choices before authorizing any model-assisted planning.
    jobs = [
        None if t.error else Evidence(root, case_id, options.get(t.label), t.label, inputs=inputs)
        for t in targets
    ]
    scope = {"mode": "selected" if row is not None else "table", "table_rows": len(inputs.claims)}
    reports, receipts = [], []
    for target, evidence in zip(targets, jobs):
        if evidence is None:
            reports.append(_unparsed(inputs, target))
            continue
        receipt = run_claim(evidence, policy=policy, consent=consent, model=model)
        if len(targets) == 1 and not whole:
            receipt["result"].update(scope=scope, ledger=inputs.ledger)
            return receipt
        reports.append(receipt.pop("result"))
        receipts.append({"table_line": target.line, **receipt})
    result = {
        "case": case_id,
        "table_id": inputs.table_id,
        "ledger": inputs.ledger,
        "scope": scope,
        "rows": reports,
    }
    result["coverage"] = coverage(result)
    return {"result": result, "receipts": receipts, "policy": policy}


def _summary(r):
    p, c = r["paper"], r.get("computed") or {}
    if not isinstance(p["row"], str) or r["status"] not in STATES:
        raise ValueError("invalid comparison row")
    return {
        "row": p["row"],
        "line": p["line"],
        "status": r["status"],
        "claimed_mean": p["mean"],
        "claimed_sample_sd": p["sample_sd"],
        "mean": c.get("mean"),
        "sample_sd": c.get("sample_sd"),
        "config": r.get("config"),
    }


def _comparison(current, prior):
    before = results(prior)
    after = results(current)
    mode = current["scope"]["mode"]
    if (
        not before
        or current["case"] != prior["case"]
        or prior.get("scope", {}).get("mode", "table") != mode
        or any(r["paper"]["table_id"] != after[0]["paper"]["table_id"] for r in before)
        or (mode == "selected" and before[0]["paper"]["row"] != after[0]["paper"]["row"])
    ):
        raise ValueError("compare requires the same case, table and selection scope")
    old = {r["paper"]["row"]: r for r in before}
    labels = {r["paper"]["row"] for r in after}
    if len(old) != len(before) or len(labels) != len(after):
        raise ValueError("comparison needs unique row labels; resolve duplicates first")
    changes = Counter()
    for row in after:
        prev = old.get(row["paper"]["row"])
        if not prev:
            change = "added"
        else:
            row["previous"] = _summary(prev)
            if prev["status"] != "match" and row["status"] == "match":
                change = "resolved"
            elif prev["status"] == "match" and row["status"] != "match":
                change = "reopened"
            elif _summary(prev) != _summary(row) or any(
                row.get(k) != prev.get(k) for k in ("evidence", "candidates", "reasons")
            ):
                change = "updated"
            else:
                change = "unchanged"
        changes[change] += 1
        row["change"] = change
    removed = [_summary(v) for label, v in old.items() if label not in labels]
    current["comparison"] = {"counts": dict(changes), "removed": removed}


def compare(current, previous):
    """Pair by unique row name, never by position or by how good the numbers look."""
    try:
        prior = previous.get("original_finding", previous.get("result", previous))
        _comparison(current, prior)
    except (TypeError, AttributeError, KeyError, IndexError) as exc:
        raise ValueError("expected a prior JSON check or reviewed JSON report") from exc
