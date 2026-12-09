"""Read a small, explicit LaTeX table format and an immutable run ledger."""

import csv
import json
import re
from collections import Counter
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "audit_demo"
CASE_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}\Z")
NUMBER = r"\d+(?:\.\d+)?"
ROW = re.compile(r"^([^&]+?)\s*&\s*\$?\s*(" + NUMBER + r")\s*\\pm\s*(" + NUMBER + r")\s*\$?\s*\\\\\s*$")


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
    return str(value.quantize(quantum, rounding=ROUND_HALF_EVEN))


class Evidence:
    def __init__(self, root, case_id, selection=None, row=None):
        if not CASE_ID.fullmatch(case_id):
            raise ValueError("invalid case alias")
        self.case_id = case_id
        self.directory = asset(root, case_id)
        spec = read_json(asset(self.directory, "spec.json"))
        self.seeds = list(map(int, spec["seeds"]))
        if len(set(self.seeds)) != len(self.seeds) or len(self.seeds) < 2:
            raise ValueError("expected distinct seeds and sample SD")
        source = asset(self.directory, "table.tex").read_text(encoding="utf-8")
        lines = [re.split(r"(?<!\\)%", line, maxsplit=1)[0] for line in source.splitlines()]
        latex = "\n".join(lines)
        size = re.search(r"\bn\s*=\s*(\d+)", latex)
        if not size or int(size[1]) != len(self.seeds):
            raise ValueError("caption n and seed contract disagree")
        if spec["metric"] != "accuracy_percent" or r"\label{" + spec["table_id"] + "}" not in latex:
            raise ValueError("unsupported metric or table label")
        matches = []
        for i, raw in enumerate(lines, 1):
            match = ROW.fullmatch(raw.strip())
            if match and (row is None or row == match[1].strip()):
                matches.append((i, match[1].strip(), match[2], match[3]))
        if len(matches) != 1:
            raise ValueError("select one numeric row with --row; expected: label & $mean \\pm SD$ \\\\")
        self.line, label, self.mean, self.sd = matches[0]
        self.paper = {
            "file": "table.tex",
            "line": self.line,
            "table_id": spec["table_id"],
            "row": label,
            "mean": self.mean,
            "sample_sd": self.sd,
            "unit": "percent",
            "expected_n": len(self.seeds),
        }
        with asset(self.directory, "runs.csv").open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            self.records = [(reader.line_num, dict(r)) for r in reader]
        aliases = spec["variants"][label]
        if not aliases or any(not CASE_ID.fullmatch(a) for a in aliases):
            raise ValueError("invalid configuration aliases")
        # A missing ledger is not evidence of which configuration the author meant.
        self.candidates = list(dict.fromkeys(aliases))
        if selection is not None and selection not in self.candidates:
            raise ValueError("author selection outside candidate configurations")
        self.group = selection or (self.candidates[0] if len(self.candidates) == 1 else None)

    def lookup(self):
        return {"candidates": self.candidates, "selected": self.group, "requires_choice": self.group is None}

    def check(self):
        if self.group is None:
            raise ValueError("explicit author selection required")
        with localcontext() as ctx:
            ctx.prec = 44
            return self._check()

    def _check(self):
        rows = [(line, r) for line, r in self.records if r["config"] == self.group]
        counts, ids, usable, refs, issues = Counter(), set(), [], [], []
        for line, r in rows:
            seed, rid = int(r["seed"]), r["run_id"]
            if not CASE_ID.fullmatch(rid):
                raise ValueError("invalid run alias")
            ref = {"file": "runs.csv", "line": line, "run_id": rid, "seed": seed, "status": r["status"]}
            refs.append(ref)
            if seed not in self.seeds:
                issues.append("unexpected_seed")
            if rid in ids:
                issues.append("duplicate_run_id")
            ids.add(rid)
            if r["status"] != "completed":
                issues.append("incomplete_run")
                continue
            counts[seed] += 1
            n, correct = int(r["n_test"]), int(r["correct"])
            if n < 1 or not 0 <= correct <= n:
                raise ValueError("invalid metric counts")
            value = Decimal(100) * correct / n
            if abs(value - Decimal(r["accuracy_pct"])) > Decimal("0.000001"):
                issues.append("ledger_metric_disagrees_with_counts")
            usable.append((rid, value))
        missing = sorted(set(self.seeds) - counts.keys())
        if missing:
            issues.append("missing_seed")
        if any(v != 1 for v in counts.values()):
            issues.append("duplicate_seed")
        out = {
            "case": self.case_id,
            "paper": self.paper,
            "config": self.group,
            "completed_n": len(set(self.seeds) & counts.keys()),
            "missing_seeds": missing,
            "evidence": refs,
            "reasons": sorted(set(issues)),
            "computed": None,
        }
        if issues:
            return {**out, "status": "insufficient"}
        values = [v for _, v in usable]
        mean = sum(values) / len(values)
        sd = (sum((v - mean) ** 2 for v in values) / (len(values) - 1)).sqrt()
        maximum = max(values)
        matched_best = displayed(maximum, self.mean) == self.mean
        actual = {
            "mean": displayed(mean, self.mean),
            "sample_sd": displayed(sd, self.sd),
            "best": displayed(maximum, self.mean),
            "best_run_ids": [rid for rid, v in usable if v == maximum],
        }
        if actual["mean"] != self.mean:
            out["reasons"].append("mean_matches_best_run" if matched_best else "mean_mismatch")
        if actual["sample_sd"] != self.sd:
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
