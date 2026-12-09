"""Independent reference: predictions + intervention protocol, never the reported run metrics."""

import csv
import json
from decimal import Decimal, localcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "audit_demo"
SEEDS = [11, 23, 37, 53, 71]
# Labels fixed by design, independent of the case generator and auditor.
PROTOCOL = [
    ("C01", "raw", "match", 2),
    ("C02", "scaled", "conflict", 2),
    ("C03", "raw", "insufficient", 2),
    ("C04", "scaled", "match", 1),
    ("C05", "raw", "conflict", 2),
    ("C06", "scaled", "insufficient", 2),
    ("C07", "scaled", "match", 2),
    ("C08", "raw", "conflict", 2),
    ("C09", "raw", "insufficient", 2),
    ("C10", "raw", "match", 1),
    ("C11", "scaled", "conflict", 2),
    ("C12", "scaled", "insufficient", 2),
]


def calculate(root=ROOT):
    with (root / "original" / "split.csv").open() as f:
        test = {int(r["sample_id"]) for r in csv.DictReader(f) if r["split"] == "test"}
    ref = {}
    with localcontext() as ctx:
        ctx.prec = 50
        for group in ("raw", "scaled"):
            scores = []
            for s in SEEDS:
                with (root / "original" / "runs" / f"{group}-{s}" / "predictions.csv").open() as f:
                    rows = list(csv.DictReader(f))
                assert {int(r["sample_id"]) for r in rows} == test and len(rows) == len(test)
                scores.append(Decimal(100) * sum(r["y_true"] == r["y_pred"] for r in rows) / len(test))
            n = len(scores)
            avg = sum(scores) / n
            # Pairwise identity for sample variance, independent of the production implementation.
            sd = (
                sum((a - b) ** 2 for i, a in enumerate(scores) for b in scores[i + 1 :]) / (n * (n - 1))
            ).sqrt()
            ref[group] = (avg, sd)
        gold = {}
        for cid, group, status, d in PROTOCOL:
            avail = [] if cid == "C12" else SEEDS[:-1] if status == "insufficient" else SEEDS
            gold[cid] = dict(
                status=status,
                config=group,
                paper_line=6,
                completed_n=len(avail),
                completed_run_ids=[f"{group}-{s}" for s in avail],
                mean=None if status == "insufficient" else f"{ref[group][0]:.{d}f}",
                sample_sd=None if status == "insufficient" else f"{ref[group][1]:.{d}f}",
            )
    return gold


if __name__ == "__main__":
    dest = ROOT / "evaluation" / "gold.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(calculate(), indent=2) + "\n", encoding="utf-8")
    print("Wrote independent oracle for 12 cases.")
