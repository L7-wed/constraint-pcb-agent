#!/usr/bin/env python3
"""第 0 阶段只读能力探针：记录真实 CLI 与 EDA 窗口状态，不做任何工程写入。"""
import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def run(cmd, timeout=60):
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=timeout, encoding="utf-8", errors="replace"
        )
        return {
            "cmd": " ".join(cmd),
            "exit_code": p.returncode,
            "stdout": p.stdout[:12000],
            "stderr": p.stderr[:3000],
        }
    except Exception as exc:
        return {"cmd": " ".join(cmd), "error": str(exc)}


def summarize_health(raw_stdout):
    try:
        data = json.loads(raw_stdout)
        windows = data.get("found", {}).get("raw", {}).get("windows", [])
        return {
            "status": data.get("status"),
            "version_gate": data.get("versionGate", {}).get("verdict"),
            "windows": [
                {
                    "easyedaVersion": w.get("easyedaVersion"),
                    "connectorVersion": w.get("connectorVersion"),
                    "connectorVersionOk": w.get("connectorVersionOk"),
                    "capabilities": w.get("capabilities"),
                    "pageVisibility": (w.get("context") or {}).get("pageVisibility"),
                }
                for w in windows
            ],
        }
    except Exception as exc:
        return {"parse_error": str(exc)}


def main():
    ap = argparse.ArgumentParser(description="第 0 阶段 EDA 能力只读探针")
    ap.add_argument("--out", default="evidence/phase0/probe.json")
    args = ap.parse_args()

    checks = {
        "version": run(["easyeda", "--version"]),
        "health": run(["easyeda", "health"]),
        "actions": run(["easyeda", "actions"]),
    }
    summary = summarize_health(checks["health"].get("stdout", ""))
    result = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "read-only",
        "summary": summary,
        "checks": checks,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"out": str(out), "summary": summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
