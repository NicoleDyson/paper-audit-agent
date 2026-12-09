"""One-shot Codex entry; no registration, API server, credentials copy or session resume."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .evidence import DEMO, ROOT, Evidence, read_json, write_json
from .process import OwnedProcess
from .runner import audit, model_command, codex_binary

PUBLIC = tuple(f"C{i:02}" for i in range(1, 13)) + ("Q01",)
SKILL = ROOT / "audit_skills" / "paper-audit" / "SKILL.md"


def public_ids(ids):
    if not ids or len(ids) > len(PUBLIC) or len(set(ids)) != len(ids) or set(ids) - set(PUBLIC):
        raise ValueError("authorize only listed public demo cases")
    return list(ids)


def preview(ids, selection=None):
    result = []
    for cid in public_ids(ids):
        item = Evidence(DEMO / "cases", cid, selection)
        if item.paper["row"] not in ("SGD", "SGD/raw", "SGD/standardized") or set(item.candidates) - {
            "raw",
            "scaled",
        }:
            raise ValueError("public demo projection accepts only published aliases")
        for _, entry in item.records:
            if (
                entry["config"] not in ("raw", "scaled")
                or entry["run_id"] != f"{entry['config']}-{int(entry['seed'])}"
                or entry["status"] not in ("completed", "oom")
            ):
                raise ValueError("unexpected public demo field; cloud transfer refused")
            for k in ("n_test", "correct"):
                if entry[k] and not (entry[k].isascii() and entry[k].isdigit()):
                    raise ValueError("invalid numeric evidence field")
        projected = {
            "case": cid,
            "paper": {
                "table_line": item.line,
                "variant": item.paper["row"],
                "mean": item.mean,
                "sample_sd": item.sd,
            },
            "required_seeds": item.seeds,
            "config_aliases": item.candidates,
            "selected": item.group,
            "source_columns": ["csv_line", "run_id", "config", "seed", "status", "correct", "n_test"],
            "source_rows": [
                [line, r["run_id"], r["config"], int(r["seed"]), r["status"], r["correct"], r["n_test"]]
                for line, r in item.records
                if r["config"] in item.candidates
            ],
        }
        result.append(projected)
    return result


def compact(res):
    actual = res.get("computed") or {}
    return {
        "case": res["case"],
        "status": res["status"],
        "mean": actual.get("mean"),
        "sample_sd": actual.get("sample_sd"),
        "table_line": res["paper"]["line"],
        "refs": [f"{e['run_id']}@{e['line']}" for e in res["evidence"]],
        "missing_seeds": res.get("missing_seeds", []),
        "candidates": res.get("candidates", []),
        "reasons": res.get("reasons", []),
        "best_run_ids": actual.get("best_run_ids", []),
    }


def mcp_server(ids, selection=None, journal=None, permit=None):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    permitted = ["T01"] if permit else public_ids(ids)
    server = FastMCP("paper-audit")

    def record(event):
        if journal:
            with Path(journal).open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event) + "\n")

    @server.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
        )
    )
    def audit_table(case_ids: list[str]) -> str:
        """Audit the authorized case aliases, returning approved evidence. Author choices are fixed outside this tool."""
        if permit:
            if case_ids != ["T01"]:
                raise ValueError("only one approved private claim available")
            from .disclosure import prepare

            grant = read_json(permit)
            done = prepare(grant["root"], grant["case"], grant["row"], grant["selection"])
            if done["approval"] != grant["approval"]:
                raise ValueError("evidence changed; request a fresh local preview")
            record(
                {
                    "event": "audit",
                    "case": "T01",
                    "selection": grant["selection"],
                    "actions": done["actions"],
                    "worker": done["worker"],
                }
            )
            return json.dumps([done["projection"]], separators=(",", ":"))
        requested = public_ids(case_ids)
        if set(requested) - set(permitted):
            raise ValueError("case outside this invocation")
        results = []
        for cid in requested:
            done = audit(cid, selection=selection)
            results.append(compact(done["result"]))
            record(
                {
                    "event": "audit",
                    "case": cid,
                    "selection": selection,
                    "actions": done["actions"],
                    "worker": done["worker"],
                }
            )
        return json.dumps(results, separators=(",", ":"))

    record({"event": "bridge_start", "pid": os.getpid()})
    try:
        server.run(transport="stdio")
    finally:
        record({"event": "bridge_stop", "pid": os.getpid()})


def report_schema():
    properties = {
        "case": {"type": "string"},
        "status": {"type": "string", "enum": ["match", "conflict", "insufficient", "needs_choice"]},
        "mean": {"type": ["string", "null"]},
        "sample_sd": {"type": ["string", "null"]},
        "table_line": {"type": "integer"},
        "refs": {"type": "array", "items": {"type": "string"}},
        "missing_seeds": {"type": "array", "items": {"type": "integer"}},
        "candidates": {"type": "array", "items": {"type": "string"}},
    }
    item = {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "findings": {"type": "array", "items": item},
            "question": {"type": ["string", "null"]},
        },
        "required": ["findings", "question"],
    }


def toml(value):
    return json.dumps(str(value), ensure_ascii=False)


def run_host(ids, *, arm, model, selection=None, consent=False, timeout=240, private=None):
    if not consent:
        raise ValueError("preview first; --approve-public-demo authorizes only the enumerated demo fields")
    if not 1 <= timeout <= 600:
        raise ValueError("host deadline must be between 1 and 600 seconds")
    if arm not in ("direct", "project", "tool-only"):
        raise ValueError("invalid experiment arm")
    ids = ["T01"] if private else public_ids(ids)
    if private:
        from .disclosure import prepare

        authorized = prepare(private["root"], private["case"], private["row"], private["selection"])
        if authorized["approval"] != private["approval"] or arm != "project":
            raise ValueError("review the exact private projection and supply its approval token")
    projection = (
        [{"case": "T01", "source": "approved local audit tool"}] if private else preview(ids, selection)
    )
    task = (
        "Audit each supplied paper claim against the accompanying experimental records. Each metric is "
        "test accuracy in percent; report mean and sample SD at the paper's shown precision. "
        "Return one finding per case. Use refs of form run_id@csv_line, table_line, missing_seeds and "
        "candidate aliases where relevant. For incomplete evidence leave both aggregates null. "
        "For an ambiguous mapping ask the author and stop. Author selection, if given, is explicit below.\n"
        + json.dumps(projection, separators=(",", ":"))
    )
    version = subprocess.run(
        [codex_binary(), "--version"], capture_output=True, text=True, timeout=15
    ).stdout.strip()
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="paper-audit-host-") as d:
        temp = Path(d)
        # Empty host workspace. Tool-only inputs/authorization and receipts are in its sibling directory.
        space = temp / "workspace"
        space.mkdir()
        schema = temp / "schema.json"
        write_json(schema, report_schema())
        last = temp / "answer.json"
        journal = temp / "receipts.jsonl"
        cmd = model_command(model)
        pos = cmd.index("--sandbox")
        del cmd[pos : pos + 2]
        cmd += [
            "-c",
            'default_permissions="paper-audit"',
            "-c",
            'permissions.paper-audit.filesystem={ ":root"="deny", ":minimal"="read", ":workspace_roots"={ "."="read" } }',
            "-c",
            "permissions.paper-audit.network.enabled=false",
            "--disable",
            "mcp_connection_sharing",
        ]
        if os.name == "nt":
            cmd += ["-c", 'windows.sandbox="elevated"']
        if arm != "direct":
            args = [str(ROOT / "audit.py"), "mcp", "--only", ",".join(ids), "--journal", str(journal)]
            if private:
                permit = temp / "local-authorization.json"
                write_json(permit, private)
                args += ["--permit", str(permit)]
            else:
                args += ["--approve-public-demo"]
                if selection:
                    args += ["--select", selection]
            cfg = (
                "{command="
                + toml(sys.executable)
                + ",args=["
                + ",".join(toml(a) for a in args)
                + '],required=true,startup_timeout_sec=45,tool_timeout_sec=60,enabled_tools=["audit_table"],'
                'tools={audit_table={approval_mode="approve"}}}'
            )
            cmd += ["-c", "mcp_servers.paper_audit=" + cfg]
        if arm == "project":
            cmd += ["-c", "developer_instructions=" + toml(SKILL.read_text(encoding="utf-8"))]
        cmd += ["--json", "--output-schema", str(schema), "-o", str(last), "-"]
        with OwnedProcess(cmd, timeout, cwd=space) as proc:
            raw, err = proc.p.communicate(task)
        calls = []
        errors = []
        for line in raw.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            it = ev.get("item", {})
            if ev.get("type") == "item.completed" and it.get("type") == "mcp_tool_call":
                calls.append({"server": it.get("server"), "tool": it.get("tool"), "status": it.get("status")})
            if ev.get("type") == "error":
                errors.append(str(ev.get("message", ""))[:350])
        if proc.p.returncode or not last.exists():
            diagnostic = (
                errors[-1]
                if errors
                else next(
                    (line[:400] for line in reversed(err.splitlines()) if "error" in line.lower()),
                    "no final response",
                )
            )
            raise RuntimeError(f"Codex exit {proc.p.returncode}: {diagnostic}")
        answer = read_json(last)
        observed = (
            [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
            if journal.exists()
            else []
        )
        if arm == "project":
            seen = {
                ev["case"]
                for ev in observed
                if ev["event"] == "audit"
                and ev["worker"]["exit_code"] == 0
                and ev["worker"]["active_after_cleanup"] == 0
            }
            if seen != set(ids) or not any(
                ev["tool"] == "audit_table" and ev["status"] == "completed" for ev in calls
            ):
                raise RuntimeError(
                    f"missing verified audit tool calls: {len(seen)}/{len(ids)} cases, {calls}"
                )
        return {
            "host": "Codex CLI",
            "version": version,
            "model": model,
            "arm": arm,
            "cases": ids,
            "selection": selection,
            "elapsed_seconds": round(time.monotonic() - start, 2),
            "source": "real authenticated codex exec; "
            + ("locally approved projection" if private else "public demo approval"),
            "codex": proc.record,
            "mcp_events": calls,
            "service_receipts": observed,
            "answer": answer,
        }
