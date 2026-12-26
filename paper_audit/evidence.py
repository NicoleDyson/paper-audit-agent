"""Read an authorized table and its run ledger once; reason about each row separately."""

import csv
import json
import re
from collections import defaultdict
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from pathlib import Path

from .latex import parse_table

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "audit_demo"
CASE_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}\Z")
FIELDS = ("run_id", "config", "seed", "status", "n_test", "correct", "accuracy_pct")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def asset(parent, name):
    resolved = (parent / name).resolve()
    if not resolved.is_relative_to(parent.resolve()):
        raise ValueError("input outside authorized root")
    return resolved


def displayed(value, paper):
    quantum = Decimal(1).scaleb(Decimal(paper).as_tuple().exponent)
    return format(value.quantize(quantum, rounding=ROUND_HALF_EVEN), "f")


def _unique_fields(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate JSON field")
    return record


def _entries(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix == ".jsonl":
            for line, raw in enumerate(stream, 1):
                if not raw.strip():
                    continue
                obj = json.loads(raw, object_pairs_hook=_unique_fields)
                if not isinstance(obj, dict):
                    raise ValueError(f"{path.name}:{line} expected a JSON object")
                yield line, obj
        else:
            reader = csv.DictReader(stream, strict=True)
            fields = reader.fieldnames
            if not fields or len(fields) != len(set(fields)):
                raise ValueError("CSV needs distinct column names")
            if required.difference(fields):
                raise ValueError("missing required ledger fields in CSV header")
            for entry in reader:
                if None in entry or None in entry.values():
                    raise ValueError(f"runs.csv:{reader.line_num} inconsistent column count")
                yield reader.line_num, entry


def _records(path, aliases):
    if not isinstance(aliases, dict) or set(aliases) - set(FIELDS):
        raise ValueError("invalid ledger column mapping")
    keys = {field: aliases.get(field, field) for field in FIELDS}
    if any(not isinstance(k, str) or not k for k in keys.values()) or len(set(keys.values())) != len(keys):
        raise ValueError("expected distinct ledger column names")
    try:
        required = set(keys.values())
        for line, item in _entries(path, required):
            if required - item.keys():
                raise ValueError(f"{path.name}:{line} missing required ledger fields")
            row = {k: "" if item[v] is None else str(item[v]) for k, v in keys.items()}
            if (
                not CASE_ID.fullmatch(row["config"])
                or not CASE_ID.fullmatch(row["run_id"])
                or not re.fullmatch(r"[0-9]{1,18}", row["seed"])
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", row["status"])
            ):
                raise ValueError(f"{path.name}:{line} invalid configuration, run, seed or status")
            yield line, row
    except csv.Error as exc:
        raise ValueError("invalid CSV ledger") from exc


class TableInputs:
    def __init__(self, root, case_id):
        if not CASE_ID.fullmatch(case_id):
            raise ValueError("invalid case alias")
        self.case_id = case_id
        self.directory = asset(Path(root), case_id)
        spec = json.loads(
            asset(self.directory, "spec.json").read_text(encoding="utf-8-sig"),
            object_pairs_hook=_unique_fields,
        )
        if not isinstance(spec, dict) or spec.get("metric") != "accuracy_percent":
            raise ValueError("expected accuracy_percent metric")
        seeds = spec.get("seeds")
        if not isinstance(seeds, list) or any(not re.fullmatch(r"[0-9]{1,18}", str(s)) for s in seeds):
            raise ValueError("expected a seed list")
        self.seeds = list(map(int, seeds))
        if len(set(self.seeds)) != len(self.seeds) or len(self.seeds) < 2:
            raise ValueError("expected distinct seeds and sample SD")
        self.table_id = spec.get("table_id")
        self.variants = spec.get("variants")
        if not isinstance(self.table_id, str) or not self.table_id or not isinstance(self.variants, dict):
            raise ValueError("missing table identifier or variant mapping")
        for choices in self.variants.values():
            if (
                not isinstance(choices, list)
                or not choices
                or any(not isinstance(a, str) or not CASE_ID.fullmatch(a) for a in choices)
            ):
                raise ValueError("invalid configuration aliases")
        source = asset(self.directory, "table.tex").read_text(encoding="utf-8-sig")
        self.claims = parse_table(source, self.table_id, len(self.seeds), self.variants)
        self.ledger = spec.get("ledger", "runs.csv")
        if self.ledger not in ("runs.csv", "runs.jsonl"):
            raise ValueError("choose runs.csv or runs.jsonl")
        self.records = list(_records(asset(self.directory, self.ledger), spec.get("columns", {})))
        self.run_links = defaultdict(list)
        for line, rec in self.records:
            self.run_links[rec["run_id"]].append(line)

    def paper(self, claim):
        return {
            "file": "table.tex",
            "line": claim.line,
            "table_id": self.table_id,
            "row": claim.label,
            "mean": claim.mean,
            "sample_sd": claim.sd,
            "unit": "percent",
            "expected_n": len(self.seeds),
        }

    def selected(self, row):
        matches = [item for item in self.claims if row is None or item.label == row]
        if len(matches) != 1:
            raise ValueError("select one unique table row with --row; use check --all for the inventory")
        return matches[0]


class Evidence:
    def __init__(self, root, case_id, selection=None, row=None, *, inputs=None):
        data = inputs or TableInputs(root, case_id)
        claim = data.selected(row)
        if claim.error:
            raise ValueError(f"table.tex:{claim.line} {claim.error}; use check --all to inspect")
        self.inputs = data
        self.case_id, self.seeds, self.records = data.case_id, data.seeds, data.records
        self.line, self.mean, self.sd = claim.line, claim.mean, claim.sd
        self.paper = data.paper(claim)
        # A missing ledger is not evidence of which configuration the author meant.
        self.candidates = list(dict.fromkeys(data.variants[claim.label]))
        if selection is not None and selection not in self.candidates:
            raise ValueError("author selection outside candidate configurations")
        self.group = selection or (self.candidates[0] if len(self.candidates) == 1 else None)

    def lookup(self):
        return {"candidates": self.candidates, "selected": self.group, "requires_choice": self.group is None}

    def check(self):
        if self.group is None:
            raise ValueError("explicit author selection required")
        with localcontext() as ctx:
            ctx.prec = 80
            return self._check()

    def _check(self):
        rows = [(line, r) for line, r in self.records if r["config"] == self.group]
        seeds, complete, usable, refs, issues = defaultdict(list), set(), [], [], []
        sizes = defaultdict(list)
        duplicate_ids = set()
        for line, r in rows:
            seed, rid = int(r["seed"]), r["run_id"]
            ref = {
                "file": self.inputs.ledger,
                "line": line,
                "run_id": rid,
                "seed": seed,
                "status": r["status"],
            }
            refs.append(ref)
            seeds[seed].append(line)
            if seed not in self.seeds:
                issues.append({"code": "unexpected_seed", "seed": seed, "lines": [line]})
            if len(self.inputs.run_links[rid]) > 1 and rid not in duplicate_ids:
                issues.append(
                    {"code": "duplicate_run_id", "run_id": rid, "lines": self.inputs.run_links[rid]}
                )
                duplicate_ids.add(rid)
            if r["status"] != "completed":
                issues.append(
                    {"code": "incomplete_run", "seed": seed, "lines": [line], "status": r["status"]}
                )
                continue
            complete.add(seed)
            if any(not re.fullmatch(r"[0-9]{1,18}", r[k]) for k in ("n_test", "correct")):
                issues.append({"code": "invalid_counts", "lines": [line]})
                continue
            n, correct = int(r["n_test"]), int(r["correct"])
            if n < 1 or not 0 <= correct <= n:
                issues.append({"code": "invalid_counts", "lines": [line]})
                continue
            sizes[n].append(line)
            value = Decimal(100) * correct / n
            ref.update(n_test=n, correct=correct, accuracy_pct=f"{value:.6f}")
            valid = re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,24})?", r["accuracy_pct"])
            if not valid or abs(value - Decimal(r["accuracy_pct"])) > Decimal("0.000001"):
                issues.append(
                    {
                        "code": "ledger_metric_disagrees_with_counts",
                        "lines": [line],
                        "recorded_pct": r["accuracy_pct"] if valid else None,
                        "recomputed_pct": ref["accuracy_pct"],
                    }
                )
            usable.append((rid, correct))
        missing = sorted(set(self.seeds) - complete)
        if missing:
            issues.append({"code": "missing_seed", "seeds": missing})
        for seed, lines in seeds.items():
            if len(lines) > 1:
                issues.append({"code": "duplicate_seed", "seed": seed, "lines": lines})
        if len(sizes) > 1:
            issues.append(
                {"code": "inconsistent_test_size", "lines": sorted(k for ls in sizes.values() for k in ls)}
            )
        out = {
            "case": self.case_id,
            "paper": self.paper,
            "config": self.group,
            "completed_n": len(set(self.seeds) & complete),
            "missing_seeds": missing,
            "evidence": refs,
            "reasons": sorted({i["code"] for i in issues}),
            "issues": issues,
            "computed": None,
        }
        if issues:
            return {**out, "status": "insufficient"}
        # All test sizes agree. Keep the numerators exact until the final
        # division: rounding each repeating percentage can flip a half-even tie.
        k, n = len(usable), next(iter(sizes))
        hits = [v for _, v in usable]
        total = sum(hits)
        mean = Decimal(100 * total) / (k * n)
        spread = k * sum(v * v for v in hits) - total * total
        sd = (Decimal(10000 * spread) / (n * n * k * (k - 1))).sqrt()
        best = max(hits)
        maximum = Decimal(100 * best) / n
        actual = {
            "mean": displayed(mean, self.mean),
            "sample_sd": displayed(sd, self.sd),
            "best": displayed(maximum, self.mean),
            "best_run_ids": [rid for rid, v in usable if v == best],
        }
        if Decimal(actual["mean"]) != Decimal(self.mean):
            matched_best = Decimal(actual["best"]) == Decimal(self.mean)
            out["reasons"].append("mean_matches_best_run" if matched_best else "mean_mismatch")
        if Decimal(actual["sample_sd"]) != Decimal(self.sd):
            out["reasons"].append("sample_sd_mismatch")
        return {**out, "computed": actual, "status": "conflict" if out["reasons"] else "match"}

    def ask(self):
        return {
            "case": self.case_id,
            "paper": self.paper,
            "status": "needs_choice",
            "candidates": self.candidates,
            "question": "Which experiment configuration did the author intend?",
            "computed": None,
            "evidence": [],
        }
