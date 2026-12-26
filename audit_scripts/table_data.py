"""Frozen table benchmark. The generator has no dependency on the table parser or auditor."""

import csv
import hashlib
from decimal import Decimal, localcontext
from pathlib import Path
from random import Random

from audit_scripts.train import FIELDS, csvfile
from paper_audit.evidence import DEMO, read_json, write_json

DATA = DEMO / "final" / "benchmark"
SEEDS = (13, 29, 41, 59, 83)
GROUPS = {"short": "Forest (shallow)", "deep": "Forest (deep)", "extra": "Extra trees"}
# In group order. Each row of this plan has a separate train/test split. Three
# renderings share the exact predictions and intervention for each split.
DESIGNS = (
    ("ok", "best", "omit"),
    ("sd", "ok", "choice"),
    ("repeat", "ok", "offset"),
    ("ok", "ok", "ok"),
    ("sd", "choice", "ok"),
    ("ok", "oom", "best"),
    ("ok", "offset", "ok"),
    ("omit", "sd", "choice"),
    ("repeat", "ok", "sd"),
    ("best", "ok", "choice"),
    ("ok", "offset", "corrupt"),
    ("choice", "oom", "ok"),
)
STYLES = ("plain", "emphasis", "multiline")


def fingerprint(folder):
    """Digest the material, excluding the manifest, independent of checkout EOLs."""
    digest = hashlib.sha256()
    for file in sorted(p for p in folder.rglob("*") if p.is_file() and p != folder / "manifest.json"):
        digest.update(file.relative_to(folder).as_posix().encode() + b"\0")
        digest.update(file.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def fit(root):
    import numpy as np
    import sklearn
    from sklearn.datasets import load_digits, load_iris, load_wine
    from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier
    from sklearn.model_selection import train_test_split
    from threadpoolctl import threadpool_limits

    pred, splits, runs, plans = [], [], [], {}
    with threadpool_limits(limits=1):
        for i, design in enumerate(DESIGNS):
            load = (load_digits, load_wine, load_iris)[i // 4]
            x, y = load(return_X_y=True)
            split = f"F{i + 1:02}"
            split_seed = 3100 + i
            train, test = train_test_split(
                np.arange(len(y)), test_size=0.25, stratify=y, random_state=split_seed
            )
            plans[split] = {
                "source": load.__name__,
                "split_seed": split_seed,
                "n_train": len(train),
                "n_test": len(test),
                "interventions": dict(zip(GROUPS, design)),
            }
            for part, indices in (("train", train), ("test", test)):
                splits.extend({"split": split, "part": part, "sample": int(j)} for j in indices)
            for group in GROUPS:
                model = ExtraTreesClassifier if group == "extra" else RandomForestClassifier
                for seed in SEEDS:
                    run_id = f"{split}-{group}-{seed}"
                    clf = model(
                        n_estimators=7, max_depth=3 if group == "short" else 8, n_jobs=1, random_state=seed
                    )
                    estimated = clf.fit(x[train], y[train]).predict(x[test])
                    n = int(np.count_nonzero(estimated == y[test]))
                    runs.append(
                        dict(
                            run_id=run_id,
                            config=group,
                            seed=seed,
                            status="completed",
                            n_test=len(test),
                            correct=n,
                            accuracy_pct=f"{100 * n / len(test):.10f}",
                        )
                    )
                    pred.extend(
                        dict(run_id=run_id, sample=int(j), truth=int(y[j]), predicted=int(p))
                        for j, p in zip(test, estimated)
                    )
    archive = root / "original"
    csvfile(archive / "predictions.csv", ["run_id", "sample", "truth", "predicted"], pred)
    csvfile(archive / "splits.csv", ["split", "part", "sample"], splits)
    csvfile(archive / "runs.csv", FIELDS, runs)
    write_json(
        archive / "design.json",
        {
            "sklearn": sklearn.__version__,
            "numpy": np.__version__,
            "stratified": True,
            "test_size": 0.25,
            "seeds": SEEDS,
            "n_estimators": 7,
            "estimators": {
                "short": "RandomForest depth 3",
                "deep": "RandomForest depth 8",
                "extra": "ExtraTrees depth 8",
            },
            "fit_count": len(runs),
            "prediction_count": len(pred),
            "splits": plans,
        },
    )


def records(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def prediction_oracle(root):
    """Recompute from predictions and the split. Never read reported scores or a check result."""
    archive = root / "original"
    tests, trains, predictions = {}, {}, {}
    for r in records(archive / "splits.csv"):
        store = tests if r["part"] == "test" else trains
        store.setdefault(r["split"], set()).add(r["sample"])
    for r in records(archive / "predictions.csv"):
        sample = r["sample"]
        rows = predictions.setdefault(r["run_id"], {})
        if sample in rows:
            raise ValueError("duplicated source prediction")
        rows[sample] = int(r["truth"] == r["predicted"])
    stats = {}
    with localcontext() as ctx:
        ctx.prec = 60
        for split, test in tests.items():
            if test & trains[split]:
                raise ValueError("test leakage")
            for group in GROUPS:
                scores = []
                for seed in SEEDS:
                    samples = predictions[f"{split}-{group}-{seed}"]
                    if set(samples) != test:
                        raise ValueError("prediction/test mismatch")
                    scores.append(Decimal(100 * sum(samples.values())) / len(test))
                n = len(scores)
                # Pairwise variance gives a second path independent of production summation.
                variance = sum((x - y) ** 2 for i, x in enumerate(scores) for y in scores[i + 1 :]) / (
                    n * (n - 1)
                )
                stats[split, group] = (sum(scores) / n, variance.sqrt(), max(scores))
    return stats


def intervene(rows, group, treatment):
    selected = [r for r in rows if r["config"] == group]
    if treatment == "omit":
        rows.remove(selected[-1])
    elif treatment == "repeat":
        selected[-1].update(selected[0])
    elif treatment == "oom":
        selected[-1].update(status="oom", correct="", n_test="", accuracy_pct="")
    elif treatment == "corrupt":
        selected[-1]["accuracy_pct"] = "0.12345678"


def make_claim(mean, sd, best, treatment, digits):
    step = Decimal(1).scaleb(-digits)
    if treatment == "best":
        mean = best if best.quantize(step) != mean.quantize(step) else mean - step * 2
    if treatment == "offset":
        mean += Decimal("-0.7") if mean > 75 else Decimal("0.7")
    if treatment == "sd":
        sd += Decimal("0.4")
    return f"{mean:.{digits}f}", f"{sd:.{digits}f}"


def render(label, m, s, style, index):
    cell = m + r" \pm " + s
    if style == "emphasis" and index == 1:
        return [label + r" & \textbf{$" + cell + r"$} \\"]
    if style == "multiline" and index == 0:
        return [label + " &", r"  $\mathbf{" + cell + r"}$ \\"]
    if style == "multiline" and index == 2:
        return [label + r" & $\underline{" + cell + r"}$ \\ % final row"]
    return [label + " & $" + cell + r"$ \\"]


def put_case(folder, lines, spec, rows):
    csvfile(folder / "runs.csv", FIELDS, rows)
    write_json(folder / "spec.json", spec)
    (folder / "table.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")


def new_tables(root):
    stats = prediction_oracle(root)
    source = records(root / "original" / "runs.csv")
    gold = {}
    for i, design in enumerate(DESIGNS):
        split = f"F{i + 1:02}"
        rows = [r.copy() for r in source if r["run_id"].startswith(split + "-")]
        actions = dict(zip(GROUPS, design))
        for group, action in actions.items():
            intervene(rows, group, action)
        rng = Random(4000 + i)
        rng.shuffle(rows)
        order = list(GROUPS)
        rng.shuffle(order)
        for code, style in zip("PEM", STYLES):
            cid = split + code
            variants = {}
            spec = dict(table_id="tab:results", metric="accuracy_percent", seeds=SEEDS, variants=variants)
            lines = [
                r"\begin{table}",
                r"\caption{Accuracy (\%), mean and sample SD, $n=5$ seeds.}",
                r"\label{tab:results}",
                r"\begin{tabular}{lr}",
            ]
            if code == "M":
                lines.append(r"\toprule")
            lines.append(r"Method & Accuracy (\%) \\")
            if code == "M":
                lines.append(r"\midrule")
            answers = []
            for j, group in enumerate(order):
                method = actions[group]
                label = "Ensemble" if method == "choice" else GROUPS[group]
                aliases = [group]
                if method == "choice":
                    aliases = sorted([group, next(g for g in GROUPS if g != group)])
                variants[label] = aliases
                digits = 1 if (i + j) % 4 == 0 else 2
                mean, sd, best = stats[split, group]
                m, s = make_claim(mean, sd, best, method, digits)
                line = len(lines) + 1
                lines.extend(render(label, m, s, style, j))
                if method == "choice":
                    status = "needs_choice"
                elif method in ("repeat", "omit", "oom", "corrupt"):
                    status = "insufficient"
                elif method in ("sd", "best", "offset"):
                    status = "conflict"
                else:
                    status = "match"
                full = status in ("match", "conflict")
                expected = {
                    "label": label,
                    "table_line": line,
                    "status": status,
                    "treatment": method,
                    "mean": f"{mean:.{digits}f}" if full else None,
                    "sample_sd": f"{sd:.{digits}f}" if full else None,
                    "refs": [
                        f"{r['run_id']}@{k}"
                        for k, r in enumerate(rows, 2)
                        if r["config"] == group and method != "choice"
                    ],
                    "missing_seeds": [SEEDS[-1]] if method in ("repeat", "omit", "oom") else [],
                    "candidates": aliases if method == "choice" else [],
                }
                if full and ((m, s) == (expected["mean"], expected["sample_sd"])) != (status == "match"):
                    raise ValueError("claim does not have its intended status")
                answers.append(expected)
            if code == "M":
                lines.append(r"\bottomrule")
            lines.extend((r"\end{tabular}", r"\end{table}"))
            put_case(root / "cases" / cid, lines, spec, rows)
            gold[cid] = {"suite": "transfer", "family": split, "style": style, "rows": answers}
    return gold


def diagnostic_tables(root):
    """Eight known two-row reproducers. Keep separate from the new experimental splits."""
    source = DEMO / "cases"
    raw = (source / "C01" / "table.tex").read_text(encoding="utf-8").splitlines()[5]
    gold = {}
    for parent in ("C02", "C07"):
        d = source / parent
        rows = records(d / "runs.csv")
        m = "95.33" if parent == "C02" else "95.02"
        metric = m + r" \pm 0.25"
        for style, value in (
            ("plain", "$" + metric + "$"),
            ("mathbf", r"$\mathbf{" + metric + "}$"),
            ("textbf", r"\textbf{$" + metric + "$}"),
            ("underline", r"$\underline{" + metric + "}$"),
        ):
            cid = f"D{len(gold) + 1:02}"
            lines = (d / "table.tex").read_text(encoding="utf-8").splitlines()
            lines[5:6] = [raw, "SGD/standardized & " + value + r" \\"]
            put_case(root / "cases" / cid, lines, read_json(d / "spec.json"), rows)
            answers = []
            for j, (label, group, avg, sd) in enumerate(
                (("SGD/raw", "raw", "93.91", "1.18"), ("SGD/standardized", "scaled", "95.02", "0.25"))
            ):
                conflict = bool(j and parent == "C02")
                answers.append(
                    {
                        "label": label,
                        "table_line": j + 6,
                        "status": "conflict" if conflict else "match",
                        "treatment": "best" if conflict else "ok",
                        "mean": avg,
                        "sample_sd": sd,
                        "refs": [f"{r['run_id']}@{k}" for k, r in enumerate(rows, 2) if r["config"] == group],
                        "missing_seeds": [],
                        "candidates": [],
                    }
                )
            gold[cid] = {"suite": "diagnostic", "style": style, "family": parent, "rows": answers}
    return gold


def build(folder=DATA):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    fit(folder)
    gold = {**diagnostic_tables(folder), **new_tables(folder)}
    write_json(folder / "gold.json", gold)
    meta = {
        "sha256_lf": fingerprint(folder),
        "tables": len(gold),
        "rows": sum(len(t["rows"]) for t in gold.values()),
    }
    write_json(folder / "manifest.json", meta)
    return meta
