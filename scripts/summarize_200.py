#!/usr/bin/env python3
"""Join the three disjoint target-architecture reproduction reports."""

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"


def read(name):
    return json.loads((REPORTS / name).read_text(encoding="utf-8"))


def main():
    catalog = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    arm = read("arm64-100-status.json")["cases"]
    supplement = read("amd64-supplement-3-status.json")["cases"]
    remaining = read("amd64-97-status.json")["cases"]
    assert (len(arm), len(supplement), len(remaining)) == (100, 3, 97)

    rows = []
    for source, cases in (("arm64-100-status.json", arm),
                          ("amd64-supplement-3-status.json", supplement),
                          ("amd64-97-status.json", remaining)):
        for case in cases:
            if source == "arm64-100-status.json":
                tier = ("ci_strict_match" if case["review_status"] == "actions_matched"
                        else "same_root_or_hang_with_evidence")
            elif source == "amd64-supplement-3-status.json":
                assert case["category"] == "historical_failure_reproduced"
                tier = "ci_strict_match"
            elif case["category"] == "historical_failure_reproduced":
                tier = ("offline_strict_rejudgment"
                        if case.get("adjudication_method") == "offline_rejudged_ci_artifact"
                        else "ci_strict_match")
            elif case.get("adjudication_method") == "offline_same_root_review":
                assert case["category"] == "diagnostic_mismatch"
                assert case["status"] == "mismatch"
                assert (REPORTS / case["adjudication_report"]).is_file()
                tier = "same_root_or_hang_with_evidence"
            else:
                tier = "no_official_failure_match"
            rows.append({
                "case_id": case["case_id"],
                "evidence_tier": tier,
                "source_report": source,
                "run_url": case.get("run_url") or (
                    "https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/"
                    + str(case["run_id"]) if case.get("run_id") else None),
                "reason": case.get("reasons") or [],
            })

    ids = [row["case_id"] for row in rows]
    assert len(ids) == len(set(ids)) == len(catalog) == 200
    assert set(ids) == set(catalog)
    counts = dict(Counter(row["evidence_tier"] for row in rows))
    assert set(counts) <= {
        "ci_strict_match", "offline_strict_rejudgment",
        "same_root_or_hang_with_evidence", "no_official_failure_match",
    } and sum(counts.values()) == 200, counts
    output = {
        "schema_version": "buildbench.reproduction.200-audit.v1",
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "total": 200,
        "counts": counts,
        "interpretation": (
            "Strict means recorded failure matched under the case comparator; "
            "four weaker cases have the same root failure or hang position "
            "but different secondary diagnostics or timeout policy. None of these tiers "
            "alone proves ARM/x86 ISA causality."
        ),
        "cases": sorted(rows, key=lambda row: row["case_id"]),
    }
    target = REPORTS / "buildbench-200-audit.json"
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == "__main__":
    main()
