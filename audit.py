"""Portable entry point, including Windows isolated Python distributions."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == "__main__":
    # Codex consumes piped UTF-8 even on Windows installations using a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["benchmark"]:
        from audit_scripts.benchmark import main

        raise SystemExit(main(sys.argv[2:]))
    if sys.argv[1:] == ["prepare"]:
        from audit_scripts.cases import build
        from audit_scripts.oracle import calculate
        from audit_scripts.train import train
        from paper_audit.evidence import DEMO, write_json

        train()
        build()
        write_json(DEMO / "evaluation" / "gold.json", calculate())
    elif sys.argv[1:] == ["evaluate"]:
        from audit_scripts.evaluate import evaluate

        evaluate()
    else:
        from paper_audit.cli import main

        raise SystemExit(main())
