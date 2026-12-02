#!/usr/bin/env python3
"""Rejudge immutable receptor CI logs by exact Go failure outcomes.

Other receptor tests intentionally log timestamped network errors while
passing. The generic log matcher compares those volatile lines as failures.
This rejudgment keeps the original verdict and requires the complete set of
failed Go tests, failed packages and TestCreatePing assertions to match.
"""

import argparse
import gzip
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from check_baseline import normalize
from compare_failure_log import clean_lines


CASE_ID = "launchpad-noble-arm64-amd64-receptor-8f326a503236"
EXPECTED_FAILURES = Counter({
    "TestCreatePing": 1,
    "TestCreatePing/SubscribeUnreachable_Error": 1,
    "TestCreatePing/CreatePing_Success": 1,
    "TestCreatePing/ReadFrom_Error": 1,
    "TestCreatePing/Timeout_Error": 1,
})
EXPECTED_PACKAGES = Counter({"github.com/ansible/receptor/pkg/netceptor": 1})
EXPECTED_ASSERTIONS = Counter({
    "ping_test.go:53: Expected error: test, got: netceptor shutdown": 1,
    "ping_test.go:59: Expected remote to be :, got:": 1,
    "ping_test.go:53: Expected error: ReadFrom error, got: <nil>": 1,
    "ping_test.go:53: Expected error: timeout, got: <nil>": 1,
})


def digest(path: Path, *, decompress=False):
    value = hashlib.sha256()
    opener = gzip.open if decompress else open
    with opener(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def failure_signature(path: Path):
    failed_tests = Counter()
    failed_packages = Counter()
    assertions = Counter()
    for line in clean_lines(path):
        line = line.strip()
        if test := re.match(r"--- FAIL: (\S+) \([^)]*\)$", line):
            failed_tests[test[1]] += 1
        if package := re.match(r"FAIL\s+(github\.com/ansible/receptor/\S+)(?:\s|$)", line):
            failed_packages[package[1]] += 1
        if line.startswith("ping_test.go:") and "Expected " in line:
            assertions[normalize(line)] += 1
    return {"failed_tests": failed_tests, "failed_packages": failed_packages,
            "ping_assertions": assertions}


def plain(signature):
    return {name: dict(values) for name, values in signature.items()}


def rejudge(evidence: Path):
    reference = evidence / "target-failure.log.gz"
    audit = json.loads((evidence / "input-audit.json").read_text(encoding="utf-8"))
    reference_sha = digest(reference, decompress=True)
    historical = failure_signature(reference)
    expected = {"failed_tests": EXPECTED_FAILURES,
                "failed_packages": EXPECTED_PACKAGES,
                "ping_assertions": EXPECTED_ASSERTIONS}
    if audit["case_id"] != CASE_ID or audit["reference_sha256"] != reference_sha:
        raise ValueError("Official input audit or reference hash differs")
    if audit["source_files_verified"] != 6 or historical != expected:
        raise ValueError("Original source input or official failure signature differs")

    attempts = []
    for verdict_file in sorted(evidence.glob("baseline-verdict-?.json")):
        number = int(verdict_file.stem.rsplit("-", 1)[1])
        roots = list(evidence.glob(f"result-baseline-{number}-*/build.log"))
        if len(roots) != 1:
            raise ValueError(f"Attempt {number} has {len(roots)} build logs")
        log = roots[0]
        verdict = json.loads(verdict_file.read_text(encoding="utf-8"))
        settings = json.loads((evidence / f"runtime-settings-baseline-{number}.json").read_text(encoding="utf-8"))
        conditions = settings["reproduction_conditions"]
        actual = failure_signature(log)
        environment_aligned = (
            conditions.get("build_user") == "abuild"
            and conditions.get("vars", {}).get("GOMAXPROCS") == "1"
            and conditions.get("sysctls", {}).get("net.ipv4.ip_unprivileged_port_start") == 1024
            and settings.get("runtime_source_patch") is None
        )
        build_evidence = (
            verdict["case_id"] == CASE_ID
            and verdict["category"] == "diagnostic_mismatch"
            and verdict["reference_sha256"] == reference_sha
            and verdict["replay_sha256"] == digest(log)
            and verdict["package_failed"] is True
            and verdict["build_exit_code"] not in (None, 0)
            and verdict["failed_stages"] == ["package_build"]
            and all(verdict["stages"].values())
        )
        attempts.append({
            "attempt": number,
            "original_ci_verdict_file": verdict_file.name,
            "original_ci_verdict": verdict,
            "reference_sha256": reference_sha,
            "environment_aligned": environment_aligned,
            "build_evidence_valid": build_evidence,
            "failure_signature": plain(actual),
            "matched": environment_aligned and build_evidence and actual == historical,
        })
    if not attempts:
        raise ValueError("No CI attempts found")
    return {
        "case_id": CASE_ID,
        "adjudication_method": "offline_rejudged_ci_artifact",
        "diagnostic_scope": "exact_failed_go_tests_packages_and_TestCreatePing_assertions",
        "official_failure_signature": plain(historical),
        "attempts": attempts,
        "matched_attempts": [item["attempt"] for item in attempts if item["matched"]],
        "note": "The source, tests and dependency lock are unchanged. The original CI verdicts remain mismatches because they compare timestamped, nonfatal logs from other passing network tests. This rejudgment does not establish ISA causality.",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    report = rejudge(args.evidence)
    report["run_url"] = args.run_url
    report["commit"] = args.commit
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"matched_attempts": report["matched_attempts"],
                      "total_attempts": len(report["attempts"])}))
    return 0 if report["matched_attempts"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

