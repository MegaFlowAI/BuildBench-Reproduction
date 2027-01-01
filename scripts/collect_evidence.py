#!/usr/bin/env python3
"""Record host, input provenance, every attempt and a compact reproducibility report."""
import argparse
import gzip
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from pilot import PAIRED_CPUS, ROOT, audit, case_path, digest, pilots, read_json
import rejudge_receptor


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def distinct_cores(topology):
    """lscpu emits strings on Jammy and typed JSON on Noble."""
    wanted = set(map(str, PAIRED_CPUS))
    selected = [v for v in topology.get("cpus", []) if str(v.get("cpu")) in wanted]
    return (len(selected) == 2 and {str(v["cpu"]) for v in selected} == wanted
            and all(str(v.get("online")).lower() in {"true", "yes"}
                    and str(v.get("core")).isdigit() and str(v.get("socket")).isdigit()
                    for v in selected)
            and len({int(v["socket"]) for v in selected}) == 1
            and len({int(v["core"]) for v in selected}) == 2)


def patch_verdict(work):
    """Classify the optional patched build from its explicit result evidence."""
    result_path = work / "patched-result.json"
    exit_path = work / "validator-patched.exit"
    if not result_path.exists() and not exit_path.exists():
        return None
    result = read_json(result_path) if result_path.exists() else {}
    try:
        validator_exit = int(exit_path.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        validator_exit = None
    binary_packages = result.get("binary_packages") or []
    success = (validator_exit == 0 and result.get("status") == "success"
               and bool(binary_packages))
    reasons = []
    if validator_exit != 0:
        reasons.append(f"patched validator exit={validator_exit}")
    if result.get("status") != "success":
        reasons.append(f"patched build status={result.get('status', 'missing')}")
    if not binary_packages:
        reasons.append("patched build produced no target binary package")
    return {
        "mode": "patch",
        "category": "patch_succeeded" if success else "patch_failed",
        "status": "matched" if success else "mismatch",
        "reasons": reasons,
        "validator_exit": validator_exit,
        "result": result,
    }


def receptor_rejudgement(case_id, evidence, verdict):
    if case_id != rejudge_receptor.CASE_ID:
        return verdict, None
    try:
        adjudication = rejudge_receptor.rejudge(evidence)
    except (OSError, ValueError, KeyError) as error:
        adjudication = {"status": "unavailable", "reason": str(error)}
    write(evidence / "receptor-rejudgement.json", adjudication)
    if adjudication.get("matched_attempts"):
        verdict = {
            **verdict,
            "status": "matched",
            "category": "historical_failure_reproduced",
            "reasons": [],
            "adjudication_method": "exact_receptor_failure_signature",
        }
    return verdict, adjudication


def packaging_failure(log):
    """Identify an executed debian/rules target without changing the validator verdict."""
    started = False
    failure = None
    with log.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if line.startswith("dpkg-buildpackage: info: source package "):
                started, failure = True, None
            if started and line.startswith("dpkg-buildpackage: error: debian/rules "):
                match = re.fullmatch(r"dpkg-buildpackage: error: debian/rules "
                                     r"((?:binary|build)(?:-arch|-indep)?) subprocess returned exit status ([1-9]\d*)",
                                     line.strip())
                if match:
                    failure = {"target": match[1], "exit": int(match[2])}
    return failure


def source_diagnostics(case_id, evidence):
    """Compare messages only. Never infer a successful build or ISA cause."""
    from compare_failure_log import clean_to_file, fingerprints
    reference = evidence / "target-failure.log.gz"
    logs = [path for path in evidence.glob("result-baseline-*/*")
            if path.name in {"build.log", "build.log.gz"}]
    if not reference.is_file() or len(logs) != 1:
        return {"comparison": "unavailable"}
    with tempfile.TemporaryDirectory() as tmp:
        clean = Path(tmp) / "normalized.log"
        def messages(path):
            clean_to_file(path, clean)
            return fingerprints(clean, None, case_id=case_id)
        official, native = messages(reference), messages(logs[0])
        rules_failure = packaging_failure(clean)
    common = official & native
    if not official:
        comparison = "empty_reference"
    elif official == native:
        comparison = "same_diagnostics"
    elif common:
        comparison = "overlap"
    else:
        comparison = "no_overlap"
    def count(counter):
        return sum(counter.values())
    return dict(comparison=comparison, rules_failure=rules_failure, official=count(official), source=count(native),
                shared=count(common), missing=count(official - native), extra=count(native - official))


def record_tsc(case_id, work, phase):
    """Observe the native time base outside the package. Never adjust the counter or the timeout."""
    if "-libcrcutil-" not in case_id or platform.machine() != "x86_64":
        return
    code = r"""
#include <stdio.h>
#include <x86intrin.h>
int main(void) { printf("%llu\n", (unsigned long long)__rdtsc()); }
"""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "read-tsc"
            subprocess.run(["cc", "-x", "c", "-", "-o", binary], input=code, text=True,
                           check=True, timeout=15)
            before = time.time_ns()
            ticks = int(subprocess.check_output([binary], timeout=5))
            after = time.time_ns()
        reading = {"counter": ticks, "before_ns": before, "after_ns": after}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        reading = {"unavailable": str(exc)}
    write(work / f"host-tsc-{phase}.json", reading)
    return reading


def check_counter_window(case_id, reading, env):
    """Reject a known expired host only for the unpatched CPU quota experiment."""
    from compare_failure_log import LIBCRCUTIL
    if (case_id != LIBCRCUTIL or env.get("BUILD_SIDE") != "target" or env.get("PATCH_PR")
            or env.get("RUNTIME_PROFILE") != "native-750m" or not reading):
        return None
    ticks = reading.get("counter")
    if isinstance(ticks, int) and ticks >> 32 >= 1000:
        return {"tsc_high": ticks >> 32, "required_high": 999,
                "reason": "TSC window already passed before setup; no package build attempted"}
    return None


def collect(case_id, work, bundle):
    dest = work / "evidence"
    dest.mkdir(exist_ok=True)
    origin = work / "rebuilt-pins/rebuild-origin.json"
    if origin.is_file():
        shutil.copyfile(origin, dest / origin.name)
    for pattern in ("*.json", "*.exit", "validator-*.log", "effective-buildconfig-*.txt", "effective-recipe-*.dsc", "go-test-runtime.txt"):
        for path in work.glob(pattern):
            shutil.copyfile(path, dest / path.name)
    for path in bundle.glob("dependency-*.json"):
        shutil.copyfile(path, dest / path.name)
    for directory in work.glob("result-*/build-output"):
        target = dest / directory.parent.name
        target.mkdir(exist_ok=True)
        for name in ("build.log", "build-result.json", "build-diagnostics.json", "build-events.jsonl"):
            path = directory / name
            if path.is_file():
                if name == "build.log" and case_id == "launchpad-oracular-amd64-arm64-libyuv-91738d032815":
                    with path.open("rb") as source, gzip.open(target / "build.log.gz", "wb", compresslevel=1) as archive:
                        shutil.copyfileobj(source, archive, 8 * 1024 * 1024)
                else:
                    shutil.copyfile(path, target / name)
    root = case_path(case_id)
    for name in ("case.json", "asset.json"):
        shutil.copyfile(root / name, dest / name)
    shutil.copyfile(root / "logs/target-failure.log.gz", dest / "target-failure.log.gz")
    verdict_path = work / "baseline-verdict.json"
    verdict = read_json(verdict_path) if verdict_path.exists() else {}
    raw_status = verdict.get("status")
    patched = patch_verdict(work)
    receptor_adjudication = None
    if os.environ.get("BUILD_SIDE") == "source":
        source_path = work / "source-verdict.json"
        verdict = read_json(source_path) if source_path.exists() else {
            "category": "source_preparation_failed", "status": "unverified",
            "reasons": ["Source control did not reach verification; inspect preparation and dependency report"],
        }
    elif not patched:
        verdict, receptor_adjudication = receptor_rejudgement(case_id, dest, verdict)
    host = read_json(work / "host.json") if (work / "host.json").exists() else {}
    timings = {p.stem: read_json(p) for p in work.glob("timing-*.json")}
    report = {"case_id": case_id,
              "mode": patched["mode"] if patched else "baseline",
              "category": patched["category"] if patched else verdict.get("category", "infrastructure"),
              "status": patched["status"] if patched else verdict.get("status", "build_evidence_missing"),
              "reasons": patched["reasons"] if patched else verdict.get("reasons", ["No baseline verdict; inspect preparation/validator logs"]),
              "wall_seconds": round(time.time() - host["started_unix"], 2) if host else None,
              "timings": timings, "run_url": host.get("run_url"), "commit": host.get("commit"),
              "build_exit_code": verdict.get("build_exit_code"),
              "reference_sha256": verdict.get("reference_sha256"),
              "replay_sha256": verdict.get("replay_sha256")}
    if os.environ.get("BUILD_SIDE") == "source":
        report.update(mode="source", source=verdict)
        if verdict.get("native_build_succeeded") is False:
            try:
                report["source_failure_comparison"] = source_diagnostics(case_id, dest)
            except (OSError, EOFError, ValueError) as exc:
                report["source_failure_comparison"] = {"comparison": "unavailable", "reason": str(exc)}
    elif not patched:
        report["raw_baseline_status"] = raw_status
    settings = work / "runtime-settings.json"
    if settings.is_file():
        report["runtime_profile"] = read_json(settings).get("runtime_profile")
    elif (work / "host-window-expired.json").is_file() and not verdict and not patched:
        expired = read_json(work / "host-window-expired.json")
        report.update(category="host_window_expired", status="unverified",
                      runtime_profile=os.environ.get("RUNTIME_PROFILE"), reasons=[expired["reason"]])
    if not patched and "disconnected_timeout" in verdict:
        report["test_invocations"] = verdict["disconnected_timeout"]["replay"]["invocations"]
    if patched:
        report["patched_result"] = patched["result"]
        report["patched_validator_exit"] = patched["validator_exit"]
    if receptor_adjudication:
        report["adjudication_method"] = verdict.get("adjudication_method")
    write(dest / "report.json", report)
    hashes = {str(p.relative_to(dest)).replace("\\", "/"): digest(p)
              for p in dest.rglob("*") if p.is_file() and p.name != "evidence-sha256.json"}
    write(dest / "evidence-sha256.json", hashes)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"### {case_id}\n\n复现判定：**{report['category']}**；总耗时 {report['wall_seconds']} 秒。\n\n")
            for reason in report["reasons"]:
                handle.write(f"- {reason}\n")
    print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["start", "collect"])
    parser.add_argument("case_id")
    parser.add_argument("work", type=Path)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    reading = record_tsc(args.case_id, args.work, args.mode)
    if args.mode == "collect":
        collect(args.case_id, args.work, args.bundle)
        return
    env = os.environ
    host = {"started_unix": time.time(), "case_id": args.case_id, "machine": platform.machine(),
            "kernel": platform.release(), "cpu_count": os.cpu_count(),
            "runner_arch": env.get("RUNNER_ARCH"), "runner_image": env.get("ImageOS"),
            "runner_image_version": env.get("ImageVersion"), "commit": env.get("GITHUB_SHA"),
            "run_attempt": env.get("GITHUB_RUN_ATTEMPT"),
            "run_url": f"{env.get('GITHUB_SERVER_URL', '')}/{env.get('GITHUB_REPOSITORY', '')}/actions/runs/{env.get('GITHUB_RUN_ID', '')}"}
    write(args.work / "host.json", host)
    write(args.work / "input-audit.json", audit(args.case_id))
    if shutil.which("lscpu"):
        (args.work / "host-lscpu.json").write_text(subprocess.check_output(["lscpu", "-J"], text=True), encoding="utf-8")
        topology = subprocess.run(["lscpu", "-J", "-e=CPU,CORE,SOCKET,ONLINE"],
                                  text=True, capture_output=True)
        if topology.returncode == 0:
            (args.work / "host-topology.json").write_text(topology.stdout, encoding="utf-8")
    if env.get("RUNTIME_PROFILE") == "paired-native-two-cores":
        path = args.work / "host-topology.json"
        if (not path.is_file() or not distinct_cores(read_json(path))
                or not set(PAIRED_CPUS).issubset(os.sched_getaffinity(0))):
            raise SystemExit(f"CPUs {PAIRED_CPUS} must be available on two separate cores in one socket")
    expired = check_counter_window(args.case_id, reading, env)
    if expired:
        write(args.work / "host-window-expired.json", expired)
        raise SystemExit(expired["reason"])


if __name__ == "__main__":
    main()
