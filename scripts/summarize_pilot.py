#!/usr/bin/env python3
"""Summarize expected cases, including missing/cancelled jobs; never infer a match."""
import argparse
import json
import os
from pathlib import Path

from pilot import read_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("matrix", help="JSON selection matrix, including every expected case")
    args = parser.parse_args()
    reports = {r["case_id"]: r for p in args.evidence.rglob("report.json") for r in [read_json(p)]}
    rows = [reports.get(item["case"], {"case_id": item["case"], "category": "evidence_missing", "wall_seconds": None})
            for item in json.loads(args.matrix)["include"]]
    source = os.environ.get("BUILD_SIDE") == "source"
    matched = sum(
        (r.get("mode") == "source" and r.get("category") == "source_succeeded" and r.get("status") == "succeeded")
        if source else
        r["category"] in {"isa_failure_reproduced", "historical_failure_reproduced"}
        or (r.get("mode") == "patch" and r["category"] == "patch_succeeded")
        for r in rows
    )
    args.output.mkdir(parents=True, exist_ok=True)
    summary = {"matched": matched, "total": len(rows), "cases": rows}
    if source:
        native = sum(r.get("mode") == "source" and (r.get("source") or {}).get("native_build_succeeded") is True
                     for r in rows)
        summary["native_build_succeeded"] = native
        heading = (f"源架构产出原生包 {native}/{len(rows)}，其中源端检查无例外 {matched} 例。"
                   "同条件双向结果见配对报告。")
    else:
        heading = f"复现匹配 {matched}/{len(rows)}。构建失败是预期，是否复现以此表和逐例证据为准。"
    (args.output / "results.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    columns = "原生包已验证 | 原锁缺失数" if source else "构建次数 | 目标测试执行次数（若记录）"
    lines = [heading, "", f"| Case | 判定 | {columns} | 全流程秒数 |", "| --- | --- | --- | --- | --- |"]
    for r in rows:
        if source:
            proof = r.get("source") or {}
            values = f"{proof.get('native_build_succeeded', '-')} | {proof.get('unresolved', '-')}"
        else:
            values = f"{len(r.get('timings', {})) or '-'} | {r.get('test_invocations', '-')}"
        lines.append(f"| {r['case_id']} | {r['category']} | {values} | {r.get('wall_seconds')} |")
    (args.output / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if matched == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
