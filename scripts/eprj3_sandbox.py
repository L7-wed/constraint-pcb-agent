#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build an isolated `.epro2` sandbox archive from a locally downloaded `.eprj3` project.

Why: EasyEDA Pro's newer local project bundles (`.eprj3` directories with
`pcb/*.epcb2`, `sch/*/*.esch2`, `sch/*/*.ecfg`) use the same plain-text record
stream (`{meta}||{payload}|`) as the `.epru` payload inside a `.epro2` archive.
Repacking those streams into a fresh-UUID `.epro2` lets `easyeda project import`
create a brand-new, isolated sandbox containing the real footprints, netlist,
board outline and DRC rules, WITHOUT ever opening or modifying the author's
original project.

Safety guarantees:
  - The source directory is opened strictly read-only; its SHA-256 digest set is
    never touched.
  - `project2.json` always gets a freshly generated UUID (uuid4), never reusing
    the source project's identity.
  - No author metadata is stripped from the sandbox streams (needed for native
    EDA fidelity), but the generated `.epro2` is excluded from git by .gitignore.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
import zipfile
from pathlib import Path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest(root: Path) -> dict:
    """Return {relative_path: sha256} for every file under root (read-only fingerprint)."""
    return {str(p.relative_to(root)).replace("\\", "/"): _sha256(p)
            for p in sorted(root.rglob("*")) if p.is_file()}


def _doc_types(stream: str) -> list:
    types = []
    for m in re.finditer(r'\{"type":"DOCHEAD"[^}]*\}\|\|\{[^}]*"docType":"([A-Z_]+)"', stream):
        types.append(m.group(1))
    return types


def _board_uuid(stream: str) -> str | None:
    """Read the BOARD uuid referenced by PCB META records."""
    m = re.search(r'"docType":"PCB".*?"type":"META"[^}]*\}\|\|\{[^}]*"board":"([0-9a-f]+)"',
                  stream, re.S)
    return m.group(1) if m else None


def build_archive(project_dir: Path, out_file: Path, name: str | None = None) -> dict:
    root = Path(project_dir).resolve()
    if not root.is_dir():
        raise ValueError(f"project directory does not exist: {root}")
    before = source_digest(root)
    files = sorted([p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in
                    (".epcb2", ".esch2", ".ecfg")])
    if not files:
        raise ValueError(f"no .epcb2/.esch2/.ecfg streams found under {root}")
    streams = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace").rstrip()
        if "||" not in text:
            continue
        streams.append(text)
    if not streams:
        raise ValueError("no valid record streams found")
    merged = "\n".join(streams)
    doc_types = _doc_types(merged)
    if "PCB" not in doc_types:
        raise ValueError("no PCB DOCHEAD found in source streams")

    # A .epro2 .epru normally carries BOARD + CONFIG documents in addition to
    # the PCB/SCH/footprint/symbol streams. Add minimal valid ones if absent.
    board_uuid = _board_uuid(merged)
    extras = []
    if board_uuid and "BOARD" not in doc_types:
        extras.append(
            json.dumps({"type": "DOCHEAD"}, separators=(",", ":")) + "||" +
            json.dumps({"docType": "BOARD", "client": "sandbox", "uuid": board_uuid,
                        "updateTime": 0, "version": "0", "editVersion": "4.1.140",
                        "user": {}}, separators=(",", ":")) + "|\n" +
            json.dumps({"type": "META", "ticket": 1, "id": "META"}, separators=(",", ":")) + "||" +
            json.dumps({"title": name or "sandbox", "zIndex": -1}, separators=(",", ":")) + "|"
        )
    if "CONFIG" not in doc_types:
        extras.append(
            json.dumps({"type": "DOCHEAD"}, separators=(",", ":")) + "||" +
            json.dumps({"docType": "CONFIG", "client": "sandbox", "uuid": "CONFIG",
                        "updateTime": 0, "version": "0", "editVersion": "4.1.140",
                        "user": {}}, separators=(",", ":")) + "|\n" +
            json.dumps({"type": "META", "ticket": 1, "id": "META"}, separators=(",", ":")) + "||" +
            json.dumps({"defaultSheet": ""}, separators=(",", ":")) + "|"
        )
    ep = merged + "\n" + "\n".join(extras)
    proj_uuid = uuid.uuid4().hex
    title = name or f"{root.name}_sandbox"
    proj = {"uuid": proj_uuid, "title": title, "cbb_project": False,
            "editorVersion": "4.1.140", "introduction": "", "description": "", "custom_tags": ""}

    out_file = Path(out_file).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_file, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("project2.json", json.dumps(proj, ensure_ascii=False, indent=2))
        z.writestr(f"{title}.epru", ep)
    after = source_digest(root)
    if before != after:
        raise RuntimeError("source project changed during sandbox creation")
    return {
        "source": str(root), "archive": str(out_file), "project_uuid": proj_uuid,
        "title": title, "source_files": len(files), "sha256": _sha256(out_file),
        "doc_type_counts": {t: doc_types.count(t) for t in sorted(set(doc_types))},
        "source_readonly_verified": True,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pack a read-only .eprj3 project into a fresh-UUID .epro2 sandbox")
    ap.add_argument("--project-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", default=None, help="friendly name for the imported sandbox project")
    a = ap.parse_args(argv)
    try:
        res = build_archive(Path(a.project_dir), Path(a.out), a.name)
    except (ValueError, RuntimeError) as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
