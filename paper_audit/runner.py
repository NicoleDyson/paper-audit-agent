import json
import os
import shutil
import tempfile
from pathlib import Path

from .evidence import DEMO, ROOT, Evidence
from .process import OwnedProcess


def binary():
    name = "paper-audit-harness" + (".exe" if os.name == "nt" else "")
    for target in ("release", "debug"):
        p = ROOT / "target" / target / name
        if p.is_file():
            return p
    raise FileNotFoundError("Build the ARIS worker first. See README.md.")


def codex_binary():
    custom = os.environ.get("PAPER_AUDIT_CODEX")
    portable = (
        ROOT
        / ".audit-tools/codex-cli/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
    )
    return custom or (str(portable) if portable.is_file() else shutil.which("codex") or "codex")


def model_command(model):
    return [
        codex_binary(),
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--disable",
        "shell_tool",
        "--disable",
        "unified_exec",
        "--disable",
        "computer_use",
        "--disable",
        "plugins",
        "--disable",
        "multi_agent_v2",
        "-c",
        "project_doc_max_bytes=0",
        "-c",
        'web_search="disabled"',
        "-c",
        'model_reasoning_effort="low"',
        "-m",
        model,
    ]


def model_plan(obs, model):
    # Only opaque candidate count and the fact of an author selection leave the machine.
    projection = {
        "candidate_count": len(obs["candidates"]),
        "author_choice_or_unique_match": obs["selected"] is not None,
    }
    instruction = (
        "Choose a next action for a paper audit. If multiple candidates remain and the author has "
        "not selected one, use ask_author. Otherwise use verify_stats. Answer JSON only.\n"
        + json.dumps(projection)
    )
    with tempfile.TemporaryDirectory(prefix="audit-plan-") as temp:
        schema = Path(temp) / "action.json"
        schema.write_text(
            json.dumps(
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"action": {"type": "string", "enum": ["ask_author", "verify_stats"]}},
                    "required": ["action"],
                }
            ),
            encoding="utf-8",
        )
        with OwnedProcess(model_command(model) + ["--output-schema", str(schema), "-"], 80, cwd=temp) as proc:
            stdout, _ = proc.p.communicate(instruction)
            if proc.p.returncode:
                raise RuntimeError("Codex planner failed; check login, model access and network")
        return json.loads(stdout), proc.record


def audit(
    case_id, *, root=None, selection=None, row=None, policy="rules", consent=False, model="gpt-6.2-sol"
):
    data = Evidence(Path(root) if root else DEMO / "cases", case_id, selection, row)
    return run_claim(data, policy=policy, consent=consent, model=model)


def run_claim(data, *, policy="rules", consent=False, model="gpt-6.2-sol"):
    if policy not in ("rules", "codex"):
        raise ValueError("unknown planner")
    if policy == "codex" and not consent:
        raise ValueError("Model planner requires consent to send candidate count and selection flag")
    planner_trace = []
    with OwnedProcess([str(binary())], 100 if policy == "codex" else 10) as native:
        p = native.p

        def push(obj):
            p.stdin.write(json.dumps(obj, ensure_ascii=True) + "\n")
            p.stdin.flush()

        push({"policy": "rules" if policy == "rules" else "model"})
        while True:
            line = p.stdout.readline()
            if not line:
                raise RuntimeError("ARIS worker ended before producing a verdict: " + p.stderr.read()[:350])
            msg = json.loads(line)
            if msg["type"] == "done":
                p.stdin.close()
                if p.wait(timeout=4):
                    raise RuntimeError("ARIS worker returned error after verdict")
                break
            if msg["type"] == "plan":
                if policy != "codex":
                    raise ValueError("unexpected external planning request")
                plan, trace = model_plan(msg["observation"], model)
                planner_trace.append(trace)
                push(plan)
            elif msg["type"] == "tool":
                fn = {"find_evidence": data.lookup, "ask_author": data.ask, "verify_stats": data.check}[
                    msg["name"]
                ]
                push({"data": fn()})
            else:
                raise ValueError("unknown ARIS message")
    return {
        "result": msg["result"],
        "runtime": msg["runtime"],
        "policy": policy,
        "actions": msg["actions"],
        "iterations": msg["iterations"],
        "worker": native.record,
        "planner_processes": planner_trace,
        "model": model if policy == "codex" else None,
    }
