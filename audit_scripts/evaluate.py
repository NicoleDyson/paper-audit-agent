import csv
import json
import socket
from unittest.mock import patch

from paper_audit.evidence import DEMO, read_json, write_json
from paper_audit.runner import audit
from .oracle import calculate, SEEDS


def score(findings, gold):
    ids = [f["case"] for f in findings]
    per = {}
    for cid, g in gold.items():
        matches = [x for x in findings if x["case"] == cid]
        f = matches[0] if len(matches) == 1 else {}
        with (DEMO / "cases" / cid / "runs.csv").open(encoding="utf-8") as stream:
            expected = {
                f"{r['run_id']}@{ln}"
                for ln, r in enumerate(csv.DictReader(stream), 2)
                if r["run_id"] in g["completed_run_ids"]
            }
        per[cid] = {"status": f.get("status") == g["status"]}
        if g["status"] != "insufficient":
            per[cid]["numbers"] = (f.get("mean"), f.get("sample_sd")) == (g["mean"], g["sample_sd"])
        if g["status"] == "conflict":
            per[cid]["citations"] = (
                f.get("table_line") == g["paper_line"] and set(f.get("refs", [])) == expected
            )
        if g["status"] == "insufficient":
            missing = sorted(set(SEEDS) - {int(x.rsplit("-", 1)[1]) for x in g["completed_run_ids"]})
            per[cid]["abstention"] = (
                f.get("status") == "insufficient"
                and f.get("mean") is None
                and f.get("sample_sd") is None
                and sorted(f.get("missing_seeds", [])) == missing
            )
    metrics = {}
    for k in ("status", "numbers", "citations", "abstention"):
        vals = [v[k] for v in per.values() if k in v]
        metrics[k] = {"correct": sum(vals), "total": len(vals)}
    truth = {cid for cid, g in gold.items() if g["status"] == "conflict"}
    flagged = {f["case"] for f in findings if f.get("status") == "conflict"}
    tp = len(truth & flagged)
    conflict_metrics = {
        "true_positives": tp,
        "false_positives": len(flagged - truth),
        "false_negatives": len(truth - flagged),
        "precision": {"correct": tp, "total": len(flagged)},
        "recall": {"correct": tp, "total": len(truth)},
    }
    return {
        "case_set_exact": len(ids) == len(gold) and set(ids) == set(gold),
        "metrics": metrics,
        "conflict_detection": conflict_metrics,
        "per_case": per,
    }


def evaluate():
    from paper_audit.host import compact

    dest = DEMO / "evaluation"
    gold = calculate()
    probe = socket.socket()
    try:
        probe.settimeout(2)
        probe_status = probe.connect_ex(("1.1.1.1", 443))
    finally:
        probe.close()
    local = []
    with (
        patch("socket.socket.connect", side_effect=AssertionError("offline check used TCP")),
        patch("socket.getaddrinfo", side_effect=AssertionError("offline check used DNS")),
    ):
        for cid in gold:
            r = audit(cid)
            local.append(
                {
                    "finding": compact(r["result"]),
                    "runtime": r["runtime"],
                    "actions": r["actions"],
                    "worker": r["worker"],
                }
            )
    local_score = score([r["finding"] for r in local], gold)
    out = {
        "conditions": read_json(DEMO / "original" / "conditions.json"),
        "scenario": "real training, deliberately edited claim/ledger copies",
        "offline": {
            "outbound_tcp_probe_code": probe_status,
            "audit_python_tcp_dns": "blocked during all 12",
            "native_tools": "only read-only stdio callbacks",
        },
        "local": local_score,
        "processes": {r["finding"]["case"]: r["worker"] for r in local},
        "codex": {},
        "novice_usability": {
            "status": "pending_real_first_time_participant",
            "protocol": "docs/FIRST_RUN.md",
        },
    }
    for arm in ("direct", "tool-only", "project"):
        file = dest / f"codex-{arm}.json"
        if file.exists():
            run = read_json(file)
            out["codex"][arm] = {
                "model": run["model"],
                "version": run["version"],
                "seconds": run["elapsed_seconds"],
                "scoring": score(run["answer"]["findings"], gold),
                "mcp_call_count": len(run["mcp_events"]),
                "verified_worker_cases": sorted(
                    set(ev["case"] for ev in run["service_receipts"] if ev["event"] == "audit")
                ),
                "host_process": run["codex"],
            }
    write_json(dest / "acceptance.json", out)
    print(
        json.dumps(
            {
                "local": local_score["metrics"],
                "codex": {k: v["scoring"]["metrics"] for k, v in out["codex"].items()},
                "egress_probe_code": probe_status,
            },
            indent=2,
        )
    )
    if not all(m["correct"] == m["total"] for m in local_score["metrics"].values()):
        raise AssertionError("local regression against prediction oracle")
