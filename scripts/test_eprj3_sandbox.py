#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline self-tests for read-only .eprj3 -> isolated .epro2 sandbox builder."""
import argparse
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eprj3_sandbox import build_archive, source_digest  # noqa: E402

BOARD_UUID = "fd4d2d6ea656d1bd"
PCB_UUID = "928fc507f9e24e41bb72b5060729bd67"


def _head(doc_type, uid):
    return json.dumps({"type": "DOCHEAD"}, separators=(",", ":")) + "||" + json.dumps(
        {"docType": doc_type, "uuid": uid, "editVersion": "4.1.140", "user": {}},
        separators=(",", ":")) + "|\n"


def _make_fixture(root: Path, with_pcb=True):
    (root / "pcb").mkdir(parents=True, exist_ok=True)
    (root / "sch" / "P1").mkdir(parents=True, exist_ok=True)
    pcb = _head("FOOTPRINT", "fp_1") + json.dumps({"type": "PAD", "id": "p1"}, separators=(",", ":")) + "||{}|\n"
    if with_pcb:
        pcb += _head("PCB", PCB_UUID)
        pcb += json.dumps({"type": "META", "id": "META"}, separators=(",", ":")) + "||" + json.dumps(
            {"title": "COMHUB_V5", "board": BOARD_UUID}, separators=(",", ":")) + "|\n"
    (root / "pcb" / "test.epcb2").write_text(pcb, encoding="utf-8")
    (root / "sch" / "P1" / "P1.esch2").write_text(
        _head("SYMBOL", "sym_1") + json.dumps({"type": "META", "id": "META"}, separators=(",", ":")) +
        "||" + json.dumps({"title": "P1", "board": BOARD_UUID}, separators=(",", ":")) + "|\n",
        encoding="utf-8")
    (root / "sch" / "P1" / "test.ecfg").write_text(_head("SCH", "sch_1"), encoding="utf-8")
    (root / "project.eprj3").write_text(json.dumps({"name": "source_project"}), encoding="utf-8")


def run_suite():
    results = []

    def check(name, cond, detail=None):
        results.append({"name": name, "ok": bool(cond), "detail": detail})

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        src = root / "src"
        _make_fixture(src)
        before = source_digest(src)
        out = root / "sandbox.epro2"
        res = build_archive(src, out, name="case_sandbox")
        after = source_digest(src)

        check("source_readonly_verified", res["source_readonly_verified"] and before == after)
        check("archive_is_valid_zip", zipfile.is_zipfile(out))
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            check("has_project2_json", "project2.json" in names, names)
            check("has_epru_payload", "case_sandbox.epru" in names, names)
            proj = json.loads(z.read("project2.json").decode("utf-8"))
            ep = z.read("case_sandbox.epru").decode("utf-8")
        check("fresh_uuid_32hex", bool(re.fullmatch(r"[0-9a-f]{32}", proj["uuid"])), proj["uuid"])
        check("title_set", proj["title"] == "case_sandbox")
        check("editor_version", proj["editorVersion"] == "4.1.140")
        for dt in ("PCB", "SYMBOL", "FOOTPRINT", "SCH", "BOARD", "CONFIG"):
            check(f"doc_{dt}_present", f'"docType":"{dt}"' in ep)
        check("board_uuid_matches_pcb_meta", f'"uuid":"{BOARD_UUID}"' in ep)
        check("source_file_count", res["source_files"] == 3, res["source_files"])

        # Fresh UUID on every call (never reuses source identity)
        out2 = root / "sandbox2.epro2"
        res2 = build_archive(src, out2)
        check("unique_uuid_per_archive", res2["project_uuid"] != res["project_uuid"])

        # Negative cases
        empty = root / "empty"
        empty.mkdir()
        try:
            build_archive(empty, root / "bad.epro2")
            check("rejects_empty_project", False)
        except ValueError:
            check("rejects_empty_project", True)
        nopcb = root / "nopcb"
        _make_fixture(nopcb, with_pcb=False)
        try:
            build_archive(nopcb, root / "bad2.epro2")
            check("rejects_missing_pcb", False)
        except ValueError:
            check("rejects_missing_pcb", True)

    passed = sum(1 for r in results if r["ok"])
    return {"all_pass": passed == len(results), "passed": passed,
            "total": len(results), "results": results}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out = run_suite()
    txt = json.dumps(out, ensure_ascii=False, indent=2)
    if a.out:
        p = Path(a.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt + "\n", encoding="utf-8")
    else:
        print(txt)
    print(f"[test_eprj3_sandbox] {out['passed']}/{out['total']} passed")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
