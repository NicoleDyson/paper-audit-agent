"""Reproduce ten CPU runs; originals remain separate from injected cases."""

import csv
import os
import platform

from paper_audit.evidence import DEMO, write_json

SEEDS = [11, 23, 37, 53, 71]
FIELDS = ["run_id", "config", "seed", "status", "n_test", "correct", "accuracy_pct"]


def csvfile(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def train(root=DEMO):
    for variable in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[variable] = "1"
    import numpy as np
    import sklearn
    from sklearn.datasets import load_digits
    from sklearn.linear_model import SGDClassifier
    from sklearn.model_selection import train_test_split
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from threadpoolctl import threadpool_limits

    digits = load_digits()
    X, y = digits.data, digits.target
    train_ids, test_ids = train_test_split(np.arange(len(y)), test_size=0.25, random_state=2026, stratify=y)
    train_set = set(train_ids)
    original = root / "original"
    csvfile(
        original / "split.csv",
        ["sample_id", "split"],
        ({"sample_id": i, "split": "train" if i in train_set else "test"} for i in range(len(y))),
    )
    rows = []
    with threadpool_limits(limits=1):
        for config in ("raw", "scaled"):
            for seed in SEEDS:
                rid = f"{config}-{seed}"
                params = dict(loss="log_loss", alpha=0.0001, max_iter=20, tol=None, random_state=seed)
                classifier = SGDClassifier(**params)
                model = make_pipeline(StandardScaler(), classifier) if config == "scaled" else classifier
                model.fit(X[train_ids], y[train_ids])
                preds = model.predict(X[test_ids])
                correct = int((preds == y[test_ids]).sum())
                rec = dict(
                    run_id=rid,
                    config=config,
                    seed=seed,
                    status="completed",
                    n_test=len(test_ids),
                    correct=correct,
                    accuracy_pct=f"{100 * correct / len(test_ids):.10f}",
                )
                rows.append(rec)
                write_json(
                    original / "runs" / rid / "config.json",
                    {
                        "estimator": "SGDClassifier",
                        "parameters": params,
                        "standardize": config == "scaled",
                        "split_seed": 2026,
                    },
                )
                csvfile(
                    original / "runs" / rid / "predictions.csv",
                    ["sample_id", "y_true", "y_pred"],
                    (
                        dict(sample_id=int(i), y_true=int(y[i]), y_pred=int(p))
                        for i, p in zip(test_ids, preds)
                    ),
                )
    csvfile(original / "runs.csv", FIELDS, rows)
    write_json(
        original / "conditions.json",
        dict(
            dataset="sklearn.datasets.load_digits",
            source="https://scikit-learn.org/stable/modules/generated/sklearn.datasets.load_digits.html",
            train=len(train_ids),
            test=len(test_ids),
            features=X.shape[1],
            split_seed=2026,
            stratified=True,
            seeds=SEEDS,
            device="CPU",
            threads=1,
            versions={
                "python": platform.python_version(),
                "numpy": np.__version__,
                "sklearn": sklearn.__version__,
            },
            metric="100 * correct / test size",
            sd="sample (ddof=1)",
        ),
    )
    print(f"Trained {len(rows)} SGD classifiers; {len(train_ids)} train / {len(test_ids)} test.")


if __name__ == "__main__":
    train()
