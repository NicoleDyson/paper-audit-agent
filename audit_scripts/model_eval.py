"""A paired Codex comparison using only the frozen public table panel."""

import hashlib
import json
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from audit_scripts.scale import SCALE
from audit_scripts.table_data import DATA
from paper_audit.evidence import read_json, write_json
from paper_audit.host import compact, run_host
from paper_audit.table import check_case

# One rendering per underlying split. Four of each style, fixed before model calls.
PANEL = "F01M F02P F03E F04P F05E F06M F07E F08P F09M F10P F11M F12E".split()
INPUTS_SHA = "5d3f197b78444c735561eaab67bc0b5aa0f1ee22e7b5270afab3a5b316e77de3"
BATCHES = [PANEL[i : i + 2] for i in range(0, len(PANEL), 2)]
SCALE_PANEL = ["L05", "L20", "L50"]
SCALE_SHA = "e3ae1bd5cbfec3ac24be2f20df549e3369da9c339c21b36e5eaa7f8a710640e6"


def approved_inputs(ids):
    panel, data, expected = (
        (SCALE_PANEL, SCALE, SCALE_SHA) if ids and ids[0] in SCALE_PANEL else (PANEL, DATA, INPUTS_SHA)
    )
    if not ids or len(set(ids)) != len(ids) or set(ids) - set(panel):
        raise ValueError("unauthorized table aliases")
    inputs = {
        cid: {
            f: (data / "cases" / cid / f).read_text(encoding="utf-8")
            for f in ("table.tex", "runs.csv", "spec.json")
        }
        for cid in panel
    }
    if hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest() != expected:
        raise ValueError("benchmark inputs changed; refusing to send")
    return {cid: inputs[cid] for cid in ids}


def task_for(ids):
    inputs = approved_inputs(ids)
    numbered = [
        {
            "case": cid,
            "spec": json.loads(files["spec.json"]),
            **{name: dict(enumerate(files[name].splitlines(), 1)) for name in ("table.tex", "runs.csv")},
        }
        for cid, files in inputs.items()
    ]
    return (
        "Audit all data rows of the provided LaTeX tables. Keys of table.tex and runs.csv are 1-based "
        "physical line numbers. Return one finding per data row, with case, table_line of the row label "
        "(including wrapped rows), and all relevant refs in run_id@csv_line form including repeated "
        "or unfinished rows. Config aliases come from spec. For ambiguous aliases return needs_choice "
        "with candidates, no refs or missing seeds, and ask for that row in question. Do not choose "
        "by closeness to the claim. Otherwise candidates is []. For each expected seed require one "
        "completed run, with correct/n_test*100 equal to accuracy_pct within 0.000001. Incomplete, "
        "repeated, or inconsistent records give insufficient. List missing_seeds for absent or "
        "unfinished seeds. For needs_choice and insufficient set both stats to null. For complete rows "
        "compute arithmetic mean and sample standard deviation across seeds using unrounded percentages. "
        "Return both as strings rounded half-even to exactly the respective printed decimal places. "
        "Return conflict for any mismatch and match otherwise. Ignore LaTeX styling. Return [] where "
        "a list is empty. No findings other than the supplied rows.\n"
        + json.dumps(numbered, separators=(",", ":"))
    )


def run_approved(approved, ids, record):
    if not ids or len(set(ids)) != len(ids) or set(ids) - set(approved):
        raise ValueError("case outside this invocation")
    findings = []
    # Only the in-memory, hash-verified inputs reach the worker, never the oracle.
    with tempfile.TemporaryDirectory(prefix="paper-tables-") as folder:
        root = Path(folder)
        for cid in ids:
            (root / cid).mkdir()
            for name, source in approved[cid].items():
                (root / cid / name).write_text(source, encoding="utf-8")
            check = check_case(cid, root=root, whole=True)
            for receipt in check["receipts"]:
                record(
                    {
                        "event": "audit",
                        "case": cid,
                        "table_line": receipt["table_line"],
                        "actions": receipt["actions"],
                        "worker": receipt["worker"],
                    }
                )
            findings.extend(compact(row) for row in check["result"]["rows"])
    return findings


def measure(folder, batch, ids, arm, model, timeout):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{batch:02}-{arm}.json"
    task_hash = hashlib.sha256(task_for(ids).encode()).hexdigest()
    if path.exists():
        prior = read_json(path)
        if prior.get("model") != model or prior.get("task_sha256") != task_hash or prior["arm"] != arm:
            raise ValueError("existing measurements use a different setup; use a new output folder")
        print("Keeping", path.name, flush=True)
        return
    print(f"Measuring {batch} / {arm} / {ids} with {model}", flush=True)
    start = datetime.now(timezone.utc).isoformat()
    try:
        result = run_host(ids, arm=arm, model=model, consent=True, benchmark=True, timeout=timeout)
    except (RuntimeError, OSError, ValueError) as exc:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        write_json(
            folder / f"failed-{batch:02}-{arm}-{stamp}.json",
            {
                "utc": start,
                "model": model,
                "arm": arm,
                "cases": ids,
                "task_sha256": task_hash,
                "exception_type": type(exc).__name__,
            },
        )
        raise
    result.update(utc=start, task_sha256=task_hash)
    write_json(path, result)
    print(path.name, result["elapsed_seconds"], "seconds;", result["usage"], flush=True)


def summarize(folder, scale=False):
    from .benchmark import load_benchmark, score

    gold = load_benchmark(scale)
    batches = [[c] for c in SCALE_PANEL] if scale else BATCHES
    summary = {}
    protocols = set()
    for arm in ("direct", "project"):
        outputs, tokens = {}, Counter()
        elapsed, calls, traced, token_batches = 0, 0, 0, 0
        follow_ups, sizes = {}, {}
        for i, ids in enumerate(batches, 1):
            raw = read_json(folder / f"{i:02}-{arm}.json")
            protocols.add((raw["model"], raw["version"]))
            if (
                raw["arm"] != arm
                or raw["cases"] != ids
                or raw["task_sha256"] != hashlib.sha256(task_for(ids).encode()).hexdigest()
            ):
                raise ValueError("protocol mismatch")
            if raw["codex"]["exit_code"] or raw["codex"]["active_after_cleanup"] or raw["codex"]["timed_out"]:
                raise ValueError("host not cleanly terminated")
            events = raw["mcp_events"]
            if bool(events) != (arm == "project") or any(
                ev["server"] != "paper_audit" or ev["tool"] != "audit_table" or ev["status"] != "completed"
                for ev in events
            ):
                raise ValueError("unexpected or unsuccessful model tool call")
            found = raw["answer"]["findings"]
            if any(f["case"] not in ids for f in found):
                raise ValueError("unexpected case in response")
            for cid in ids:
                outputs[cid] = {"findings": [r for r in found if r["case"] == cid]}
            evidence = [r for r in raw["service_receipts"] if r["event"] == "audit"]
            traces = {
                (r["case"], r["table_line"])
                for r in evidence
                if not r["worker"]["exit_code"]
                and not r["worker"]["active_after_cleanup"]
                and not r["worker"]["timed_out"]
            }
            expected = {(cid, r["table_line"]) for cid in ids for r in gold[cid]["rows"]}
            if traces != (expected if arm == "project" else set()) or len(traces) != len(evidence):
                raise ValueError("missing or extra worker receipts")
            question = raw["answer"].get("question") or ""
            for cid in ids:
                for row in gold[cid]["rows"]:
                    if row["status"] == "needs_choice":
                        follow_ups[cid] = cid in question and all(s in question for s in row["candidates"])
            sizes[str(i)] = {
                "cases": ids,
                "worker_rows": len(traces),
                "elapsed_seconds": raw["elapsed_seconds"],
                "usage": raw["usage"],
                "task_sha256": raw["task_sha256"],
            }
            traced += len(traces)
            calls += len(raw["mcp_events"])
            tokens.update(raw["usage"])
            token_batches += bool(raw["usage"])
            elapsed += raw["elapsed_seconds"]
        summary[arm] = {
            "elapsed_seconds": round(elapsed, 2),
            "usage": dict(tokens),
            "usage_batches": token_batches,
            "worker_rows": traced,
            "mcp_calls": calls,
            "question_names_case_and_candidates": follow_ups,
            "measurements": sizes,
            **score({cid: gold[cid] for cid in outputs}, outputs),
        }
    if len(protocols) != 1:
        raise ValueError("both arms must run with one model and CLI version")
    model, version = protocols.pop()
    summary.update(
        model=model,
        version=version,
        batches=batches,
        input_digest=SCALE_SHA if scale else INPUTS_SHA,
        reasoning="low",
    )
    write_json(folder / "summary.json", summary)
    for arm in ("direct", "project"):
        print(arm, summary[arm]["counts"])


def execute(a):
    batches = [[c] for c in SCALE_PANEL] if a.scale else BATCHES
    numbers = a.batch or range(1, len(batches) + 1)
    if max(numbers) > len(batches):
        raise ValueError("batch outside selected panel")
    if a.preview:
        for batch in numbers:
            print(task_for(batches[batch - 1]))
        return
    if not a.score_only:
        if not a.approve_public_benchmark:
            raise ValueError(
                "preview with --preview; use --approve-public-benchmark to send only the frozen inputs"
            )
        for batch in numbers:
            # Alternate order so a single arm never always goes first.
            order = ("direct", "project") if batch % 2 else ("project", "direct")
            for arm in order:
                if a.arm in (arm, "both"):
                    measure(a.folder, batch, batches[batch - 1], arm, a.model, a.timeout)
    if a.score_only or (not a.batch and a.arm == "both"):
        summarize(a.folder, a.scale)
