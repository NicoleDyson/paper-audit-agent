"""One-shot Codex entry; no registration, API server, credentials copy or session resume."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .evidence import DEMO, ROOT, Evidence, read_json, write_json
from .process import OwnedProcess
from .runner import codex_binary, model_command, run_claim

# Approval for a demo alias covers only its published measurements.
PUBLIC = {
    "C01": "d48c3aa7db3c3cd64d4d76dcb5400b0d6e03d3ec59b32d144b1b62ba0142a559",
    "C02": "673cf95a345afeacd9b67cbc632ac9a9c6c473aff9a2df046aa6c49e2f9fe6c1",
    "C03": "2ce7443d8a8d298c989cbf5a284b21e54761514aa05168a87926c9bc7535586b",
    "C04": "34dff50ac72ab3076ab6ca0ad13d60deab38ce09899f05863f4f48f0a398a53c",
    "C05": "7b728964aef7950e4ff22197f467f5062d80352b7978455d3dfa3641908918f6",
    "C06": "54d791853a9d92cf2051d2d64800dfa4e637cec45a0e80b4f1dfbbd0431191c1",
    "C07": "fadc9a69917981af8b2434ef01c76010abcfa2678e59460c89d3eba4ed7d8fc9",
    "C08": "8368d6468ef999acaaa0f094b1e5c0e54cace868d18626e835cb130c823ce8c2",
    "C09": "fefef8a3243762b6cacd74082aaf0604c526c01d3d14fd8f148833775e3191b7",
    "C10": "8b82bdbf88bd49519248cb98072860bcd8e81fc73e8fdd545d13930a4e8f90bd",
    "C11": "c022f8da36bb4ad3b1e6f6b5e982b9fb2e8d2b5b03f7ade9fb78efdc2abf17cd",
    "C12": "9ddd5fbb0889daf4cc85cacacf1827c910a295ca8517193d509354c26abba447",
    "Q01": "d202fe8c6ff372678bdd4f3701cca0f9ad2665664921630e85d2d64163f2dbd7",
}
SKILL = ROOT / "audit_skills" / "paper-audit" / "SKILL.md"


def public_ids(ids):
    if not ids or len(ids) > len(PUBLIC) or len(set(ids)) != len(ids) or set(ids) - set(PUBLIC):
        raise ValueError("authorize only listed public demo cases")
    return list(ids)


def public_evidence(cid, selection=None):
    public_ids([cid])
    try:
        item = Evidence(DEMO / "cases", cid, selection)
    except (OSError, ValueError, RuntimeError, KeyError):
        raise ValueError("invalid demo or selection; review the public inputs locally") from None
    snapshot = [cid, item.paper, item.seeds, item.candidates, item.inputs.ledger, item.records]
    if hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest() != PUBLIC[cid]:
        raise ValueError("public demo data changed; use preview-private for custom data")
    return item


def preview(ids, selection=None):
    result = []
    for cid in public_ids(ids):
        item = public_evidence(cid, selection)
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


def mcp_server(ids, selection=None, journal=None, permit=None, *, benchmark=False):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    if benchmark:
        from audit_scripts.model_eval import approved_inputs, run_approved

        if permit or selection:
            raise ValueError("benchmark accepts only frozen inputs")
        approved = approved_inputs(ids)
        permitted = list(approved)
    else:
        permitted = list(ids) if permit else public_ids(ids)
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
        if benchmark:
            return json.dumps(run_approved(approved, case_ids, record), separators=(",", ":"))
        if permit:
            from .disclosure import authorize

            try:
                grant = read_json(permit)
                done = authorize(grant)
            except (OSError, ValueError, RuntimeError, KeyError):
                # File errors and manuscript content must stay on the local side.
                raise ValueError("local authorization failed; request a fresh preview") from None
            expected = [x["case"] for x in done["receipts"]]
            if case_ids != expected or case_ids != permitted:
                raise ValueError("request exactly the approved private aliases, in order")
            for entry in done["receipts"]:
                record({"event": "audit", **entry})
            rows = done["projection"] if grant.get("whole") else [done["projection"]]
            return json.dumps(rows, separators=(",", ":"))
        requested = public_ids(case_ids)
        if set(requested) - set(permitted):
            raise ValueError("case outside this invocation")
        results = []
        for cid in requested:
            done = run_claim(public_evidence(cid, selection))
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


def run_host(ids, *, arm, model, selection=None, consent=False, timeout=240, private=None, benchmark=False):
    if not consent:
        raise ValueError("preview first; --approve-public-demo authorizes only the enumerated demo fields")
    if not 1 <= timeout <= 600:
        raise ValueError("host deadline must be between 1 and 600 seconds")
    if arm not in ("direct", "project", "tool-only"):
        raise ValueError("invalid experiment arm")
    if benchmark:
        from audit_scripts.model_eval import task_for

        if private or selection:
            raise ValueError("benchmark accepts only frozen inputs")
        task = task_for(ids)
    elif private:
        from .disclosure import authorize, verify_answer

        if arm != "project":
            raise ValueError("private audits require the restricted audit tool")
        authorized = authorize(private)
        rows = authorized["projection"] if private.get("whole") else [authorized["projection"]]
        ids = [r["case"] for r in rows]
        task = _claim_task([{"case": cid, "source": "approved local audit tool"} for cid in ids])
    else:
        ids = public_ids(ids)
        task = _claim_task(preview(ids, selection))
    response = _invoke(ids, task, arm, model, timeout, private, selection, benchmark)
    if private:
        verify_answer(rows, response["answer"])
    return response


def _claim_task(projection):
    return (
        "Audit each supplied paper claim against the accompanying experimental records. Each metric is "
        "test accuracy in percent; report mean and sample SD at the paper's shown precision. "
        "Return one finding per case. Use refs of form run_id@csv_line, table_line, missing_seeds and "
        "candidate aliases where relevant. For incomplete evidence leave both aggregates null. "
        "For an ambiguous mapping ask the author after reporting all rows. Author choices are explicit.\n"
        + json.dumps(projection, separators=(",", ":"))
    )


def _invoke(ids, task, arm, model, timeout, private, selection, benchmark):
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
            if benchmark:
                args += ["--approve-public-benchmark"]
            elif private:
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
        usage = {}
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
            if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
                usage = {k: v for k, v in ev["usage"].items() if isinstance(v, int)}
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
            "usage": usage,
            "source": "real authenticated codex exec; "
            + (
                "frozen benchmark"
                if benchmark
                else "locally approved projection"
                if private
                else "public demo approval"
            ),
            "codex": proc.record,
            "mcp_events": calls,
            "service_receipts": observed,
            "answer": answer,
        }
