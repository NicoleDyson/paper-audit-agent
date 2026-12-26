"""Separate sensitivity check: two series of 50 real runs, nested prefixes, plain TeX."""

import statistics
from decimal import Decimal, localcontext
from pathlib import Path
from random import Random

from audit_scripts.table_data import fingerprint, put_case, records
from audit_scripts.train import FIELDS, csvfile
from paper_audit.evidence import DEMO, write_json

SCALE = DEMO / "final" / "scale"
FROZEN_SCALE = "36c910fa230d2b8148bbe7615561c10ec4f59f000660aac45caee2f986f95144"
SIZES = (5, 20, 50)
GROUPS = {"leaf": 4, "branch": 9}


def build_scale(root=SCALE):
    import numpy as np
    import sklearn
    from sklearn.datasets import load_digits
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.model_selection import train_test_split
    from threadpoolctl import threadpool_limits

    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    orig = root / "original"
    seeds = Random(8821).sample(range(1000, 9999), max(SIZES))
    x, y = load_digits(return_X_y=True)
    train, test = train_test_split(np.arange(len(y)), test_size=0.25, stratify=y, random_state=7577)
    csvfile(
        orig / "split.csv",
        ["part", "sample"],
        ({"part": part, "sample": int(i)} for part, ids in (("train", train), ("test", test)) for i in ids),
    )
    stored, pred = [], []
    with threadpool_limits(limits=1):
        for group, depth in GROUPS.items():
            for seed in seeds:
                rid = f"{group}-{seed}"
                clf = RandomForestClassifier(max_depth=depth, n_estimators=13, random_state=seed, n_jobs=1)
                p = clf.fit(x[train], y[train]).predict(x[test])
                hits = int((p == y[test]).sum())
                stored.append(
                    dict(
                        run_id=rid,
                        config=group,
                        seed=seed,
                        status="completed",
                        n_test=len(test),
                        correct=hits,
                        accuracy_pct=f"{100 * hits / len(test):.10f}",
                    )
                )
                pred.extend(
                    dict(run_id=rid, sample=int(i), truth=int(y[i]), predicted=int(z))
                    for i, z in zip(test, p)
                )
    csvfile(orig / "runs.csv", FIELDS, stored)
    csvfile(orig / "predictions.csv", ["run_id", "sample", "truth", "predicted"], pred)
    write_json(
        orig / "design.json",
        {
            "purpose": "exploratory stress panel, defined after the main panel, before host measurement",
            "dataset": "load_digits",
            "sklearn": sklearn.__version__,
            "numpy": np.__version__,
            "model": "RandomForestClassifier",
            "trees": 13,
            "max_depth": GROUPS,
            "seeds": seeds,
            "split_seed": 7577,
            "test_size": len(test),
            "train_size": len(train),
            "fit_count": len(stored),
            "prediction_count": len(pred),
            "protocol": "Same held-out images. Nested seed prefixes, not independent replicates. "
            "Plain, two-row tables, three decimals. First estimator uses sample SD. "
            "Second publishes population SD. Score against sample SD. No other interventions.",
            "sizes": SIZES,
        },
    )
    # Do not use the run ledger's reported metrics as the scoring reference.
    correct = {}
    for r in records(orig / "predictions.csv"):
        correct.setdefault(r["run_id"], []).append(r["truth"] == r["predicted"])
    gold = {}
    for n in SIZES:
        cid = f"L{n:02}"
        rows = [r for r in stored if r["seed"] in seeds[:n]]
        Random(339 + n).shuffle(rows)
        spec = dict(
            table_id="tab:trees",
            metric="accuracy_percent",
            seeds=seeds[:n],
            variants={"Forest A": ["leaf"], "Forest B": ["branch"]},
        )
        lines = [
            r"\begin{table}",
            r"\caption{Test accuracy (\%), mean and sample SD over $n=" + str(n) + "$ seeds.}",
            r"\label{tab:trees}",
            r"\begin{tabular}{lr}",
            r"Variant & Accuracy (\%) \\",
        ]
        answers = []
        for label, (group,) in spec["variants"].items():
            with localcontext() as ctx:
                ctx.prec = 60
                scores = [Decimal(100 * sum(correct[f"{group}-{s}"])) / len(test) for s in seeds[:n]]
                mean = f"{statistics.mean(scores):.3f}"
                sd = f"{statistics.stdev(scores):.3f}"
                shown = f"{statistics.pstdev(scores):.3f}" if group == "branch" else sd
            if (shown == sd) != (group == "leaf"):
                raise ValueError("intervention hidden by rounding")
            answers.append(
                {
                    "label": label,
                    "table_line": len(lines) + 1,
                    "status": "match" if shown == sd else "conflict",
                    "mean": mean,
                    "sample_sd": sd,
                    "missing_seeds": [],
                    "candidates": [],
                    "refs": [
                        f"{r['run_id']}@{line}" for line, r in enumerate(rows, 2) if r["config"] == group
                    ],
                    "treatment": "ok" if shown == sd else "population_sd",
                }
            )
            lines.append(label + " & $" + mean + r" \pm " + shown + r"$ \\")
        lines.extend((r"\end{tabular}", r"\end{table}"))
        put_case(root / "cases" / cid, lines, spec, rows)
        gold[cid] = {
            "suite": "scale",
            "style": "plain",
            "family": "nested-forest",
            "seeds": n,
            "rows": answers,
        }
    write_json(root / "gold.json", gold)
    meta = {"sha256_lf": fingerprint(root), "tables": len(gold), "rows": 2 * len(gold)}
    write_json(root / "manifest.json", meta)
    return meta
