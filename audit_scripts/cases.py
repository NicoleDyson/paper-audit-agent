"""Make case copies from the training ledger. No gold file is read by the agent."""

import csv
import statistics
from paper_audit.evidence import DEMO, write_json
from .train import FIELDS, SEEDS, csvfile


CASES = [
    ("C01", "raw", "ok", 2),
    ("C02", "scaled", "best", 2),
    ("C03", "raw", "omit", 2),
    ("C04", "scaled", "ok", 1),
    ("C05", "raw", "offset", 2),
    ("C06", "scaled", "oom", 2),
    ("C07", "scaled", "ok", 2),
    ("C08", "raw", "population_sd", 2),
    ("C09", "raw", "repeat", 2),
    ("C10", "raw", "ok", 1),
    ("C11", "scaled", "other_config", 2),
    ("C12", "scaled", "absent", 2),
    ("Q01", "scaled", "ambiguous", 2),
]
LABEL = {"raw": "SGD/raw", "scaled": "SGD/standardized"}


def build(root=DEMO):
    with (root / "original" / "runs.csv").open(encoding="utf-8") as f:
        source = list(csv.DictReader(f))
    for cid, target, edit, digits in CASES:
        values = [100 * int(r["correct"]) / int(r["n_test"]) for r in source if r["config"] == target]
        mean, sd = statistics.mean(values), statistics.stdev(values)
        rows = [r.copy() for r in source]
        selected = [r for r in rows if r["config"] == target]
        if edit == "best":
            mean = max(values)
        if edit == "offset":
            mean += 1
        if edit == "population_sd":
            sd = statistics.pstdev(values)
        if edit == "other_config":
            other = [100 * int(r["correct"]) / int(r["n_test"]) for r in source if r["config"] != target]
            mean, sd = statistics.mean(other), statistics.stdev(other)
        if edit == "omit":
            rows.remove(selected[-1])
        if edit == "oom":
            selected[-1].update(status="oom", n_test="", correct="", accuracy_pct="")
        if edit == "repeat":
            rows[rows.index(selected[-1])] = selected[0].copy()
        if edit == "absent":
            rows = [r for r in rows if r["config"] != target]
        label = "SGD" if edit == "ambiguous" else LABEL[target]
        directory = root / "cases" / cid
        csvfile(directory / "runs.csv", FIELDS, rows)
        latex = "\n".join(
            [
                r"\begin{table}",
                r"\caption{Test accuracy (\%), mean and sample SD over $n=5$ seeds.}",
                r"\label{tab:ablation}",
                r"\begin{tabular}{lr}",
                r"Variant & Accuracy (\%) \\",
                label + f" & \u0024{mean:.{digits}f} " + r"\pm " + f"{sd:.{digits}f}\u0024 " + r"\\",
                r"\end{tabular}",
                r"\end{table}",
                "",
            ]
        )
        (directory / "table.tex").write_text(latex, encoding="utf-8")
        write_json(
            directory / "spec.json",
            dict(
                table_id="tab:ablation",
                metric="accuracy_percent",
                seeds=SEEDS,
                variants={LABEL["raw"]: ["raw"], LABEL["scaled"]: ["scaled"], "SGD": ["raw", "scaled"]},
            ),
        )
    print("Created 12 labeled challenge copies and one clarification case. Original runs unchanged.")


if __name__ == "__main__":
    build()
