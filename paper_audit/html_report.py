"""Self-contained local evidence report. Only packaged CSS, JS and icons are executable markup."""

import base64
import hashlib
from decimal import Decimal
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

from .display import CHANGES, STATUS, advice, metric
from .evidence import displayed
from .table import coverage, results

ASSETS = Path(__file__).parent / "report_assets"
ICONS = {
    "match": "circle-check",
    "conflict": "circle-alert",
    "insufficient": "file-warning",
    "needs_choice": "circle-help",
    "unparsed": "file-question",
}


def _run_accuracy(ref):
    return displayed(Decimal(100 * ref["correct"]) / ref["n_test"], "0.00")


def render(report, *, review=None):
    env = Environment(loader=FileSystemLoader(ASSETS), autoescape=True, undefined=StrictUndefined)
    icons = {p.stem: Markup(p.read_text(encoding="utf-8")) for p in (ASSETS / "lucide").glob("*.svg")}
    js = (ASSETS / "report.js").read_text(encoding="utf-8")
    rows = results(report)
    stats = coverage(report)
    changed = next((i for i, r in enumerate(rows) if r.get("change", "unchanged") != "unchanged"), 0)
    focus = next(
        (
            i
            for status in ("conflict", "unparsed", "insufficient", "needs_choice")
            for i, r in enumerate(rows)
            if r["status"] == status
        ),
        changed,
    )
    return env.get_template("report.html").render(
        run_accuracy=_run_accuracy,
        icons=icons,
        state_icons=ICONS,
        status=STATUS,
        changes=CHANGES,
        metric=metric,
        advice=advice,
        report=report,
        review=review,
        rows=rows,
        stats=stats,
        focus=focus,
        lic=(ASSETS / "lucide" / "LICENSE").read_text(encoding="utf-8"),
        css=Markup((ASSETS / "report.css").read_text(encoding="utf-8")),
        js=Markup(js),
        js_sha=base64.b64encode(hashlib.sha256(js.encode()).digest()).decode(),
    )
