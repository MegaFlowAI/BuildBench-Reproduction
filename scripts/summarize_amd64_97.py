#!/usr/bin/env python3
"""Summarize observed CI verdicts for the 97 new amd64 target cases."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

from pilot import ROOT


PREVIOUSLY_REPRODUCED = {
    "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446",
    "launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce",
    "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8",
}


def summarize(rows):
    catalog = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    ids = [case for case, metadata in catalog.items()
           if metadata["architecture"] == "amd64" and case not in PREVIOUSLY_REPRODUCED]
    if len(ids) != 97:
        raise ValueError(f"Expected 97 amd64 cases, found {len(ids)}")
    latest = {row["case_id"]: row for row in rows}
    unknown = set(latest) - set(ids)
    if unknown:
        raise ValueError(f"Verdicts outside the 97-case scope: {sorted(unknown)}")
    fields = ("case_id", "category", "status", "run_url", "commit", "reasons",
              "wall_seconds", "reference_sha256", "replay_sha256",
              "adjudication_method", "comparison_report")
    cases = [{key: row.get(key) for key in fields if key in row}
             if (row := latest.get(case)) else {"case_id": case, "category": "pending"}
             for case in ids]
    return {
        "scope": "97 remaining amd64 targets",
        "baseline_run_id": 46811928366,
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "counts": dict(Counter(case["category"] for case in cases)),
        "interpretation": ("historical_failure_reproduced means the official failure "
                           "diagnostics matched; ISA causality requires separate proof"),
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("verdicts", type=Path, help="JSON array of latest observed CI verdicts")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = json.loads(args.verdicts.read_text(encoding="utf-8-sig"))
    report = summarize(rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
