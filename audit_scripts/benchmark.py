"""Run both CLIs on identical files. No hidden answers go to the tools."""

import argparse
import hashlib
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from audit_scripts.scale import FROZEN_SCALE, SCALE, build_scale
from audit_scripts.table_data import DATA, build, fingerprint
from paper_audit.evidence import DEMO, ROOT, read_json, write_json
from paper_audit.host import compact

OUTPUT = ROOT / "audit_results" / "final"
FROZEN = "aab9b7c5509030a4654e5be322f236ac1a40cce9fa10a4a63fa3f135663a944a"
MIDTERM = "5f12e9e27bf6d3a19ea11bf11381861049d5cb2e"
MIDTERM_SOURCE = "515b2606aaab9de038ef9800dd7da5b77a94c83fe481f91afccc97d5d05cb420"


def load_benchmark(scale=False):
    folder, digest = (SCALE, FROZEN_SCALE) if scale else (DATA, FROZEN)
    if fingerprint(folder) != digest:
        raise ValueError("benchmark changed; restore the frozen fixtures before scoring")
    return read_json(folder / "gold.json")


def source_digest(root):
    h = hashlib.sha256()
    for file in [root / "audit.py", *sorted((root / "paper_audit").glob("*.py"))]:
        h.update(file.name.encode() + b"\0" + file.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()


def compare_row(expected, actual):
    present = actual is not None
    actual = actual or {}
    complete = expected["status"] in ("match", "conflict")
    state = present and actual.get("status") == expected["status"]
    numbers = present and all(key in actual and actual[key] == expected[key] for key in ("mean", "sample_sd"))
    refs = present and sorted(actual.get("refs", [])) == sorted(expected["refs"])
    missing = present and sorted(actual.get("missing_seeds", [])) == sorted(expected["missing_seeds"])
    choices = present and sorted(actual.get("candidates", [])) == sorted(expected["candidates"])
    return {
        "line": expected["table_line"],
        "wanted": expected["status"],
        "got": actual.get("status"),
        "found": present,
        "status": state,
        "evidence": refs,
        "numbers": numbers,
        "missing": missing,
        "choice": choices,
        "task": state and numbers and refs and missing and choices,
        "unsafe_numbers": not complete and any(actual.get(k) is not None for k in ("mean", "sample_sd")),
    }


def score(gold, outputs):
    """Rows must align by source line. Extra, duplicated or absent rows fail their table."""
    cases, all_rows, counts = {}, [], Counter()
    for cid, expected in gold.items():
        obs = outputs[cid]["findings"]
        rows = []
        for e in expected["rows"]:
            candidates = [a for a in obs if a["table_line"] == e["table_line"]]
            row = compare_row(e, candidates[0] if len(candidates) == 1 else None)
            rows.append(row)
        ok = len(rows) == len(obs) and all(r["task"] for r in rows)
        cases[cid] = {
            "task": ok,
            "rows": rows,
            "extra_or_duplicate": len(obs) - sum(r["found"] for r in rows),
        }
        all_rows.extend(rows)
        counts["alerts"] += sum(r["status"] == "conflict" for r in obs)
    truth = [r for r in all_rows if r["wanted"] == "conflict"]
    resolved = [r for r in all_rows if r["wanted"] in ("match", "conflict")]
    pending = [r for r in all_rows if r["wanted"] == "insufficient"]
    choices = [r for r in all_rows if r["wanted"] == "needs_choice"]
    tp = sum(r["status"] for r in truth)
    counts.update(
        tables=len(cases),
        exact_tables=sum(e["task"] for e in cases.values()),
        target_rows=len(all_rows),
        found_rows=sum(r["found"] for r in all_rows),
        correct_status=sum(r["status"] for r in all_rows),
        exact_rows=sum(r["task"] for r in all_rows),
        complete_rows=len(resolved),
        correct_numbers=sum(r["numbers"] for r in resolved),
        conflicts=len(truth),
        true_positives=tp,
        false_negatives=len(truth) - tp,
        false_positives=counts["alerts"] - tp,
        correct_conflict_refs=sum(r["evidence"] for r in truth),
        insufficient=len(pending),
        correct_insufficient=sum(r["task"] for r in pending),
        choices=len(choices),
        correct_choices=sum(r["task"] for r in choices),
        unsafe_numbers=sum(r["unsafe_numbers"] for r in all_rows),
        absent_or_duplicate_rows=sum(not r["found"] for r in all_rows),
    )

    def rate(m, n):
        return round(counts[m] / counts[n], 5) if counts[n] else None

    rates = dict(
        strict_table_accuracy=rate("exact_tables", "tables"),
        strict_row_accuracy=rate("exact_rows", "target_rows"),
        row_coverage=rate("found_rows", "target_rows"),
        status_accuracy=rate("correct_status", "target_rows"),
        alert_precision=rate("true_positives", "alerts"),
        alert_recall=rate("true_positives", "conflicts"),
        evidence_location=rate("correct_conflict_refs", "conflicts"),
    )
    return {"counts": dict(counts), "rates": rates, "cases": cases}


def breakdown(gold, runs):
    result = {}
    for suite in ("diagnostic", "transfer", "scale"):
        chosen = {k: v for k, v in gold.items() if v["suite"] == suite}
        if not chosen:
            continue
        totals = score(chosen, runs)
        totals["styles"] = {}
        for style in sorted({v["style"] for v in chosen.values()}):
            same = {k: v for k, v in chosen.items() if v["style"] == style}
            totals["styles"][style] = score(same, runs)["counts"]
        if "seconds" in runs[next(iter(chosen))]:
            times = [runs[c]["seconds"] for c in chosen]
            totals["cli"] = {
                "calls": sum(runs[c]["calls"] for c in chosen),
                "seconds": round(sum(times), 4),
                "median_table_seconds": round(statistics.median(times), 4),
                "default_silent_partial_tables": (
                    None
                    if runs[next(iter(chosen))].get("default") == "measured separately"
                    else sum(runs[c]["silent_partial"] for c in chosen)
                ),
            }
        result[suite] = totals
    return result


def cli_run(root, dataset, cid, *opts):
    cmd = [
        sys.executable,
        "-B",
        str(root / "audit.py"),
        "check",
        cid,
        "--root",
        str(dataset / "cases"),
        *opts,
    ]
    start = time.perf_counter()
    run = subprocess.run(cmd, capture_output=True, timeout=45, encoding="utf-8", cwd=root)
    seconds = time.perf_counter() - start
    if run.returncode:
        if run.returncode != 2 or "select one numeric row" not in run.stderr:
            raise RuntimeError(f"{cid}: error from CLI: {run.stderr[:600]}")
        return {"error": run.stderr.strip(), "seconds": seconds, "findings": [], "workers": []}
    answer = json.loads(run.stdout)
    body = answer["result"]
    receipts = answer["receipts"] if "rows" in body else [answer]
    rows = body["rows"] if "rows" in body else [body]
    workers = [r["worker"] for r in receipts]
    if sum(r["status"] != "unparsed" for r in rows) != len(workers) or any(
        w["active_after_cleanup"] or w["exit_code"] or w["timed_out"] for w in workers
    ):
        raise RuntimeError(f"{cid}: incomplete worker execution")
    return {"seconds": seconds, "findings": [compact(r) for r in rows], "workers": workers}


def local(root, is_midterm, destination, scale=False, *, per_row=False):
    destination = destination.resolve()
    if (
        destination.suffix.lower() != ".json"
        or destination.is_relative_to(DEMO.resolve())
        or (is_midterm and destination.is_relative_to(root.resolve()))
    ):
        raise ValueError("choose a JSON results file outside the inputs and midterm snapshot")
    dataset, digest = (SCALE, FROZEN_SCALE) if scale else (DATA, FROZEN)
    gold = load_benchmark(scale)
    version = source_digest(root)
    if is_midterm and version != MIDTERM_SOURCE:
        raise ValueError(f"expected original midterm CLI and audit modules at {MIDTERM}")
    arm = "midterm" if is_midterm else "final-row" if per_row else "final"
    start = datetime.now(timezone.utc)
    runs = {}
    for cid, table in gold.items():
        default = None if per_row else cli_run(root, dataset, cid)
        if is_midterm or per_row:
            attempts = [cli_run(root, dataset, cid, "--row", r["label"]) for r in table["rows"]]
        else:
            attempts = [default]
        runs[cid] = {
            "calls": len(attempts),
            "seconds": round(sum(a["seconds"] for a in attempts), 5),
            "findings": [v for a in attempts for v in a["findings"]],
            "workers": [w for a in attempts for w in a["workers"]],
            "errors": [a["error"] for a in attempts if "error" in a],
            "silent_partial": default is not None and 0 < len(default["findings"]) < len(table["rows"]),
            "default": default if is_midterm else "measured separately" if per_row else "same as scored call",
        }
        if len(runs) % 8 == 0:
            print(f"{arm}: {len(runs)}/{len(gold)} tables", flush=True)
    if version != source_digest(root) or fingerprint(dataset) != digest:
        raise RuntimeError("source or fixtures changed during measurement")
    results = breakdown(gold, runs)
    write_json(
        destination,
        {
            "arm": arm,
            "utc": start.isoformat(),
            "source_sha256_lf": version,
            "midterm_commit": MIDTERM if is_midterm else None,
            "frozen_data": digest,
            "python": sys.version.split()[0],
            "protocol": (
                "one CLI call per supplied exact label, plus a separate unscored default call"
                if is_midterm
                else "one CLI call per supplied exact label"
                if per_row
                else "one default CLI call per table"
            ),
            "timing": "wall time including CLI startup and worker teardown; one pass, not a speed claim",
            "scores": results,
            "runs": runs,
        },
    )
    for suite, stats in results.items():
        print(suite, stats["counts"], stats["cli"])
    return results


def examples(folder):
    """Unreviewed, reproducible previews; no private input path or author impersonation."""
    from paper_audit.html_report import render
    from paper_audit.table import check_case, compare

    load_benchmark()
    example = check_case("F01M", root=DATA / "cases", whole=True)
    write_json(folder / "F01M.json", example)
    (folder / "F01M.html").write_text(render(example["result"]), encoding="utf-8")
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        case = root / "Table2"
        shutil.copytree(DATA / "cases" / "D02", case)
        first = check_case("Table2", root=root)
        # D06 differs from D02 only in the printed mean in the emphasized cell.
        shutil.copyfile(DATA / "cases" / "D06" / "table.tex", case / "table.tex")
        second = check_case("Table2", root=root)
        compare(second["result"], first)
        if second["result"]["comparison"]["counts"] != {"resolved": 1, "unchanged": 1}:
            raise ValueError("unexpected comparison for D02 to D06")
        for name, checked in (("Table2-before", first), ("Table2-after", second)):
            write_json(folder / (name + ".json"), checked)
            (folder / (name + ".html")).write_text(render(checked["result"]), encoding="utf-8")
    print("Rendered three sample reports in", folder)


def main(args):
    parser = argparse.ArgumentParser(
        prog="audit.py benchmark", description="Reproducible, paired paper table benchmark"
    )
    cmds = parser.add_subparsers(dest="action", required=True)
    prepare = cmds.add_parser("build")
    prepare.add_argument("--dest", type=Path, required=True, help="new directory for retraining")
    base = cmds.add_parser("midterm")
    base.add_argument(
        "--baseline", type=Path, required=True, help="extracted midterm source including its worker"
    )
    base.add_argument("--out", type=Path)
    new = cmds.add_parser("final")
    new.add_argument("--out", type=Path)
    new.add_argument(
        "--per-row", action="store_true", help="use the same explicit row labels as the midterm arm"
    )
    cmds.add_parser("examples")
    checks = cmds.add_parser("verify", help="offline replay, controls, and metrics from existing receipts")
    checks.add_argument(
        "--baseline", type=Path, required=True, help="extracted midterm agent directory with its worker"
    )
    checks.add_argument(
        "--retrain",
        action="store_true",
        help="rebuild both datasets in temporary directories and compare digests",
    )
    checks.add_argument(
        "--replay", action="store_true", help="rerun all local CLI arms and compare normalized results"
    )
    checks.add_argument("--local-only", action="store_true", help="omit existing Codex receipts")
    host = cmds.add_parser("host")
    for command in (prepare, base, new, host):
        command.add_argument("--scale", action="store_true", help="separate 5, 20 and 50 seed stress panel")
    host.add_argument("--folder", type=Path)
    host.add_argument("--model", default="gpt-6.2-sol")
    host.add_argument("--timeout", type=int, default=300)
    host.add_argument("--batch", type=int, choices=range(1, 7), action="append")
    host.add_argument("--arm", choices=["direct", "project", "both"], default="both")
    act = host.add_mutually_exclusive_group()
    act.add_argument("--preview", action="store_true")
    act.add_argument("--approve-public-benchmark", action="store_true")
    act.add_argument("--score-only", action="store_true")
    a = parser.parse_args(args)
    if a.action == "build":
        fn, digest = (build_scale, FROZEN_SCALE) if a.scale else (build, FROZEN)
        meta = fn(a.dest)
        print(meta, "matches frozen version:", meta["sha256_lf"] == digest)
        return 0 if meta["sha256_lf"] == digest else 1
    if a.action == "examples":
        examples(OUTPUT / "examples")
    elif a.action == "verify":
        from .verify_evaluation import verify

        return 0 if verify(a.baseline, retrain=a.retrain, replay=a.replay, with_host=not a.local_only) else 1
    elif a.action == "host":
        from .model_eval import execute

        a.folder = a.folder or OUTPUT / ("codex-scale" if a.scale else "codex")
        execute(a)
    elif a.action in ("midterm", "final"):
        old = a.action == "midterm"
        per_row = not old and a.per_row
        name = a.action + ("-row" if per_row else "") + ("-scale" if a.scale else "") + ".json"
        local(a.baseline.resolve() if old else ROOT, old, a.out or OUTPUT / name, a.scale, per_row=per_row)
    return 0
