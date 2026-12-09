import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from .evidence import DEMO, ROOT, write_json
from .runner import audit


def emit(value):
    print(
        json.dumps(
            value,
            indent=2,
            ensure_ascii=sys.stdout.encoding is None or sys.stdout.encoding.lower() != "utf-8",
        )
    )


def export_review(result, destination, root, confirmation, reviewer, note):
    if confirmation != "APPROVE " + result["case"] or not reviewer.strip():
        raise ValueError("local author confirmation required; export cancelled")
    target = destination.resolve()
    if any(target.is_relative_to(p.resolve()) for p in (root, DEMO / "original", DEMO / "evaluation")):
        raise ValueError("export requires a separate output directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        json.dump(
            {
                "original_finding": result,
                "author_review": {
                    "name": reviewer.strip(),
                    "note": note,
                    "confirmed_at": datetime.now(timezone.utc).isoformat(),
                },
            },
            stream,
            indent=2,
            ensure_ascii=False,
        )
        stream.write("\n")


def save_demo_receipt(target, data):
    target = target.resolve()
    protected = (DEMO / "original", DEMO / "cases")
    if (
        any(target.is_relative_to(p.resolve()) for p in protected)
        or target == (DEMO / "evaluation" / "gold.json").resolve()
    ):
        raise ValueError("receipt destination overlaps audit inputs or oracle")
    if target.suffix.lower() != ".json":
        raise ValueError("use a JSON destination for a receipt")
    write_json(target, data)


def main():
    cli = argparse.ArgumentParser(description="ARIS paper table audit")
    c = cli.add_subparsers(dest="command", required=True)
    for verb in ("check", "export"):
        p = c.add_parser(verb)
        p.add_argument("case")
        p.add_argument("--root", type=Path, default=DEMO / "cases")
        p.add_argument("--row")
        p.add_argument("--select")
        if verb == "check":
            p.add_argument("--brief", action="store_true", help="show a short Chinese report")
            p.add_argument("--policy", choices=["rules", "codex"], default="rules")
            p.add_argument("--approve-routing-fields", action="store_true")
            p.add_argument("--model", default="gpt-6.2-sol")
            p.add_argument("--save-demo-receipt", type=Path)
        else:
            p.add_argument("--out", type=Path, required=True)
    for verb in ("preview", "host", "mcp"):
        p = c.add_parser(verb)
        p.add_argument("--only", required=True, help="comma-separated public case aliases")
        p.add_argument("--select", choices=["raw", "scaled"])
        if verb != "preview":
            p.add_argument("--approve-public-demo", action="store_true")
        if verb == "mcp":
            p.add_argument("--journal", type=Path)
            p.add_argument("--permit", type=Path, help=argparse.SUPPRESS)
        if verb == "host":
            p.add_argument("--brief", action="store_true", help="show the returned Codex findings in Chinese")
            p.add_argument("--arm", choices=["direct", "project", "tool-only"], default="project")
            p.add_argument("--model", default="gpt-6.2-sol")
            p.add_argument("--timeout", type=int, default=240)
            p.add_argument("--save", type=Path)
    for verb in ("preview-private", "host-private"):
        p = c.add_parser(verb)
        p.add_argument("case")
        p.add_argument("--root", type=Path, required=True)
        p.add_argument("--row")
        p.add_argument("--select", help="opaque configuration alias from local preview")
        if verb == "host-private":
            p.add_argument("--approve", required=True)
            p.add_argument("--model", default="gpt-6.2-sol")
            p.add_argument("--save-demo-receipt", type=Path)
    p = c.add_parser("test")
    p.add_argument(
        "--offline", action="store_true", help="run the local-only suite, omitting the MCP SDK protocol test"
    )
    p.add_argument("--save-report", type=Path)
    a = cli.parse_args()
    try:
        if a.command == "test":
            import os
            import unittest

            if a.offline:
                os.environ["PAPER_AUDIT_OFFLINE_TESTS"] = "1"
            else:
                os.environ.pop("PAPER_AUDIT_OFFLINE_TESTS", None)
            suite = unittest.defaultTestLoader.discover(str(ROOT / "audit_tests"))
            start = datetime.now(timezone.utc)
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            if a.save_report:
                save_demo_receipt(
                    a.save_report,
                    {
                        "utc": start.isoformat(),
                        "offline_only": a.offline,
                        "tests_run": result.testsRun,
                        "passed": result.testsRun
                        - len(result.skipped)
                        - len(result.failures)
                        - len(result.errors),
                        "skipped": [{"test": test.id(), "reason": why} for test, why in result.skipped],
                        "failures": [test.id() for test, _ in result.failures],
                        "errors": [test.id() for test, _ in result.errors],
                    },
                )
            return 0 if result.wasSuccessful() else 1
        if a.command in ("check", "export"):
            ev = audit(
                a.case,
                root=a.root,
                selection=a.select,
                row=a.row,
                policy=getattr(a, "policy", "rules"),
                consent=getattr(a, "approve_routing_fields", False),
                model=getattr(a, "model", "gpt-6.2-sol"),
            )
            if getattr(a, "brief", False):
                from .display import local_text

                print(local_text(ev))
            else:
                emit(ev)
            if a.command == "check" and a.save_demo_receipt:
                from .host import public_ids

                public_ids([a.case])
                if a.root.resolve() != (DEMO / "cases").resolve():
                    raise ValueError("receipt command accepts only public fixtures")
                save_demo_receipt(a.save_demo_receipt, ev)
            if a.command == "export":
                if not sys.stdin.isatty():
                    raise ValueError("interactive author review required")
                reviewer = input("Author name: ")
                note = input("Author note: ")
                answer = input(f"Type APPROVE {a.case} to export this original finding: ")
                export_review(ev["result"], a.out, a.root, answer, reviewer, note)
            return 0
        from .host import preview, run_host, mcp_server

        if a.command in ("preview-private", "host-private"):
            from .disclosure import prepare

            if a.command == "preview-private":
                p = prepare(a.root, a.case, a.row, a.select)
                emit({k: p[k] for k in ("projection", "approval", "local_config_key")})
            else:
                grant = {
                    "root": str(a.root.resolve()),
                    "case": a.case,
                    "row": a.row,
                    "selection": a.select,
                    "approval": a.approve,
                }
                receipt = run_host(["T01"], arm="project", model=a.model, consent=True, private=grant)
                if a.save_demo_receipt:
                    if a.root.resolve() != (DEMO / "cases").resolve():
                        raise ValueError("saved experimental receipts require public fixtures")
                    save_demo_receipt(a.save_demo_receipt, receipt)
                emit(receipt["answer"])
            return 0
        ids = a.only.split(",")
        if a.command == "preview":
            emit(preview(ids, a.select))
        elif a.command == "mcp":
            if not (a.approve_public_demo or a.permit):
                raise ValueError("local consent required")
            mcp_server(ids, a.select, a.journal, a.permit)
        else:
            result = run_host(
                ids,
                arm=a.arm,
                model=a.model,
                selection=a.select,
                consent=a.approve_public_demo,
                timeout=a.timeout,
            )
            if a.save:
                save_demo_receipt(a.save, result)
            if a.brief:
                from .display import finding_text

                papers = {item["case"]: item["paper"] for item in preview(ids, a.select)}
                for finding in result["answer"]["findings"]:
                    print(finding_text(finding))
                    paper = papers.get(finding["case"])
                    if paper:
                        print(f'  原稿：{paper["variant"]}，{paper["mean"]} ± {paper["sample_sd"]}%。\n')
                print(
                    f"\nCodex：{result['version']}；工具调用 {len(result['mcp_events'])} 次；本次进程树剩余 {result['codex']['active_after_cleanup']}。"
                )
            else:
                emit(
                    {
                        "host": result["host"],
                        "version": result["version"],
                        "model": result["model"],
                        "arm": result["arm"],
                        "findings": result["answer"]["findings"],
                        "question": result["answer"]["question"],
                        "tools": result["mcp_events"],
                        "process": result["codex"],
                    }
                )
        return 0
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print(f"paper-audit: {exc}", file=sys.stderr)
        return 2
