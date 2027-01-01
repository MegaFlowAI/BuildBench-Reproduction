"""Join two independent evidence sets. Never infer a successful build from CI job color."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

from pilot import ROOT, case_path, read_json
from source_control import ARCH, native_pool_evidence, plan
from installation_audit import compare, from_folder
from rebuild_pins import PLANS, REBUILD_PROFILES, build_recipe


def load(folder, name):
    path = folder / name
    return read_json(path) if path.is_file() else {}


def build_command(folder, machine, report):
    """Check the actual OBS directive across attempts, including launchers."""
    paths = {p.stem.removeprefix("effective-buildconfig-"): p
             for p in folder.glob("effective-buildconfig-baseline-*.txt")}
    expected = {"baseline-1"} | {key.removeprefix("timing-") for key in report.get("timings", {})
                                if re.fullmatch(r"timing-baseline-[1-9][0-9]*", key)}
    if not expected.issubset(paths):
        return None
    commands = set()
    for path in paths.values():
        entries = re.findall(r"^[ \t]*Substitute:[ \t]+dsc:build_cmd[ \t]+(.+)$",
                             path.read_text(encoding="utf-8"), re.MULTILINE)
        if len(entries) != 1 or not entries[0].strip():
            return None
        command = entries[0]
        layout = re.match(r"/usr/bin/setarch (\S+) -R ", command)
        if layout:
            if layout[1] != machine:
                return None
            command = "/usr/bin/setarch <native> -R " + command[layout.end():]
        commands.add(command)
    return commands.pop() if len(commands) == 1 else None


def profile_digest(host, command, lock, settings, inputs):
    """Compare repeated builds of one side, independent of CI IDs and lock ordering."""
    rows = lock.get("dependencies")
    if not (host.get("machine") and host.get("runner_image") and command and settings and inputs
            and isinstance(rows, list) and rows):
        return None
    pool = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        item = tuple(row.get(key) for key in ("package", "version", "arch", "sha256"))
        if not all(isinstance(v, str) and v for v in item) or not re.fullmatch("[0-9a-f]{64}", item[-1]):
            return None
        pool.append(item)
    profile = ["buildbench-profile-v1", host["machine"], host["runner_image"],
               command, sorted(pool), settings, inputs]
    return hashlib.sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verified_rebuild(folder, settings, lock):
    """Require the rebuilt rows to be identical to the effective source pool."""
    rebuilt = load(folder, "rebuilt-dependencies.json")
    if settings.get("runtime_profile") not in REBUILD_PROFILES:
        return 0 if not rebuilt else None
    recipe = next((p for p in PLANS.values() if p["sha256"] == settings.get("rebuilt_dependency_source")), None)
    if recipe:
        try:
            recipe = build_recipe(recipe, settings["runtime_profile"])
        except ValueError:
            return None
    if (not isinstance(rebuilt, list) or not rebuilt or not recipe or
            recipe.get("builder") != settings.get("dependency_builder") or
            recipe.get("compiler_control") != settings.get("dependency_compiler_control")):
        return None
    origins = load(folder, "source-dependencies.json").get("origins", {})
    expected = {name for name, value in origins.items() if value.startswith("rebuilt:")}
    if len(expected) != len(rebuilt) or expected != {r.get("filename") for r in rebuilt}:
        return None
    for row in rebuilt:
        if (row not in lock.get("dependencies", []) or row.get("arch") != recipe["arch"] or
                row.get("package") not in recipe["pins"] or
                not re.fullmatch("[0-9a-f]{64}", row.get("sha256", "")) or
                ("binary_sha256" in recipe and
                 recipe["binary_sha256"].get(row["filename"]) != row["sha256"]) or
                origins[row["filename"]] != f"rebuilt:{recipe['source']}_{recipe['version']}.dsc"):
            return None
    return len(rebuilt)


def diagnostic_counts(raw):
    """Report differences independently of the validator's failure-chain verdict."""
    for record in (raw, raw.get("thread_priority_failure_chain", {})):
        if "historical_full_diagnostics" in record and "replay_full_diagnostics" in record:
            a, b = (Counter(record[k]) for k in ("historical_full_diagnostics", "replay_full_diagnostics"))
            return dict(diagnostic_basis="full_fingerprints", diagnostic_reference=sum(a.values()),
                        diagnostic_replay=sum(b.values()), diagnostic_missing=sum((a-b).values()),
                        diagnostic_extra=sum((b-a).values()), diagnostic_equal=bool(a) and a == b)
    a, b = raw.get("reference_diagnostics"), raw.get("replay_diagnostics")
    missing, extra = raw.get("missing_diagnostics"), raw.get("extra_diagnostics")
    known = bool(a and b is not None and isinstance(missing, dict) and extra is not None)
    return dict(diagnostic_basis=raw.get("diagnostic_scope") or raw.get("diagnostic_normalization")
                or ("validator_fingerprints" if known else "unavailable"),
                diagnostic_reference=a, diagnostic_replay=b,
                diagnostic_missing=sum(missing.values()) if isinstance(missing, dict) else None,
                diagnostic_extra=extra, diagnostic_equal=(a == b and not missing and not extra
                and not raw.get("unexpected_diagnostics")) if known else None)


def native_audit(contract, exceptions, installation, pools):
    """Explain ABI additions without changing the pair outcome."""
    if (installation["status"] != "common_pins_aligned" or not contract.get("requires")
            or any(installation["architecture_counts"][side] != installation[side + "_count"]
                   for side in ("source", "target"))):
        return "inventory_incomplete"
    expected = sorted([p, c, v] for p, _, c, v in contract["requires"] if c in contract["amd64_only"])
    if (len(exceptions) != 1 or not isinstance(exceptions[0], dict)
            or set(exceptions[0]) != {"additional_abi_dependencies"}
            or sorted(exceptions[0]["additional_abi_dependencies"]) != expected):
        return "unexplained_exceptions"
    try:
        for arch in ("amd64", "arm64"):
            lock, evidence = pools[arch]
            fields = {e["parent"]: e["fields"] for e in evidence["dependencies"] if "fields" in e}
            checked = native_pool_evidence(contract, lock["dependencies"], arch,
                                           lambda row: fields[row["package"]])
            if evidence != checked:
                return "control_mismatch"
    except (KeyError, ValueError, TypeError):
        return "control_mismatch"
    if len(installation["native_edges"]) != len(contract["requires"]):
        return "installation_mismatch"
    for edge, (parent, version, child, pin) in zip(installation["native_edges"], contract["requires"]):
        target_parent = version if any(r["package"] == parent for r in pools["arm64"][0]["dependencies"]) else None
        target_child = None if child in contract["amd64_only"] else pin
        if (not edge["source_installed"] or (edge["parent"], edge["dependency"], edge["version"]) != (parent, child, pin)
                or (edge["target_parent"], edge["target_dependency"]) != (target_parent, target_child)):
            return "installation_mismatch"
    return "verified"


def assess(cid, source, target):
    case = read_json(case_path(cid) / "case.json")
    spec = case["platform"]
    s, t = load(source, "report.json"), load(target, "report.json")
    proof = load(source, "source-verdict.json")
    raw = load(target, "baseline-verdict.json")
    src, dst = ARCH[spec["source_arch"]], ARCH[spec["target_arch"]]
    sh, th = load(source, "host.json"), load(target, "host.json")
    sa, ta = load(source, "input-audit.json"), load(target, "input-audit.json")
    source_lock = load(source, "effective-lock-baseline-1.json")
    target_lock = load(target, "effective-lock-baseline-1.json")
    ss, ts = load(source, "runtime-settings.json"), load(target, "runtime-settings.json")
    source_cmd = build_command(source, spec["source_arch"], s)
    target_cmd = build_command(target, spec["target_arch"], t)
    commands_aligned = source_cmd == target_cmd if source_cmd and target_cmd else None
    expected, _ = plan(target_lock.get("dependencies", []), dst, src)
    native = {(r["package"], r["version"]) for r in source_lock.get("dependencies", []) if r["arch"] != "all"}
    def shared(lock):
        return {r["filename"]: r["sha256"] for r in lock.get("dependencies", []) if r["arch"] == "all"}
    source_ok = (s.get("mode") == "source" and proof.get("case_id") == cid and proof.get("native_build_succeeded")
                 and proof.get("source_arch") == src and proof.get("validator_exit") == proof.get("build_exit_code") == 0
                 and any(b.get("Architecture") == src for b in proof.get("binaries", [])))
    target_ok = (t.get("mode") == "baseline" and t.get("status") == "matched"
                 and t.get("category") in ("historical_failure_reproduced", "isa_failure_reproduced")
                 and t.get("reference_sha256") == ta.get("reference_sha256") and bool(ta))
    rebuilt = verified_rebuild(source, ss, source_lock)
    equal = bool(rebuilt is not None and commands_aligned and sa and sa == ta and ss and ss == ts and target_lock and
                 sh.get("machine") == spec["source_arch"] and th.get("machine") == spec["target_arch"]
                 and source_lock.get("target_arch") == spec["source_arch"]
                 and target_lock.get("target_arch") == spec["target_arch"]
                 and sh.get("runner_image") and th.get("runner_image")
                 and sh["runner_image"].removesuffix("-arm64") == th["runner_image"].removesuffix("-arm64")
                 and load(source, "case.json") == load(target, "case.json") == case
                 and target_lock == load(source, "target-version-pins.json")
                 and set(expected) == native and shared(source_lock) == shared(target_lock)
                 and not proof.get("unresolved") and not proof.get("exceptions"))
    if not s or not t:
        outcome = "missing_evidence"
    elif not target_ok:
        outcome = "target_not_matched"
    elif not source_ok:
        outcome = s.get("category") if s.get("category", "").startswith("source_") and s.get("category") != "source_succeeded" else "source_unverified"
    elif commands_aligned is None or rebuilt is None:
        outcome = "missing_evidence"
    elif not equal or s.get("category") != "source_succeeded":
        outcome = "conditions_differ"
    elif raw.get("status") != "matched":
        outcome = "target_special_review"
    elif ss.get("dependency_compiler_control"):
        outcome = "paired_dependency_compiler_control"
    elif ss.get("dependency_builder"):
        outcome = "paired_dependency_builder_control"
    elif ss.get("archive_replacements") or ss.get("runtime_profile") in {"paired-archive", "paired-native-archive"}:
        outcome = "paired_archive_control"
    elif ss.get("target_recorded_jobs", ss.get("historical_jobs")) != ss.get("historical_jobs"):
        outcome = "paired_parallelism_control"
    else:
        outcome = "paired"
    installation = compare(from_folder(source, s), from_folder(target, t), source_lock, target_lock, ss)
    abi_status = None
    if ss.get("native_closure") or ts.get("native_closure"):
        contract = read_json(ROOT / "scripts/native-closures.json").get(cid)
        history = read_json(ROOT / "cases/source-build-history.json").get(cid, {})
        ref = dict(url=history.get("log_url"), sha256=history.get("log_sha256"))
        abi_status = "contract_mismatch"
        if (contract and history.get("status") == "successful" and ss.get("inventory_sha256")
                and ss == ts and (src, dst) == ("amd64", "arm64")
                and ss.get("native_closure") == {**contract, "reference": ref}
                and target_lock == load(source, "target-version-pins.json") and proof.get("unresolved") == 0):
            abi_status = native_audit(contract, proof.get("exceptions", []), installation, {
                src: (source_lock, load(source, "native-dependencies.json")),
                dst: (target_lock, load(target, "native-dependencies.json"))})
    if (outcome in {"paired", "paired_archive_control", "paired_dependency_builder_control",
                    "paired_dependency_compiler_control"}
            and (ss.get("shared_toolchains") or ss.get("shared_install"))):
        if installation["status"] == "unverified":
            outcome = "missing_evidence"
            equal = False
        elif installation["missing_toolchains"] or installation["missing_required"]:
            outcome = "conditions_differ"
            equal = False
    return dict(case_id=cid, direction=src+"->"+dst, outcome=outcome,
                installation=installation, native_dependency_audit=abi_status,
                source_native_success=bool(source_ok), target_matched=target_ok,
                target_raw=raw.get("status"), conditions_aligned=equal,
                build_commands_aligned=commands_aligned,
                source_category=s.get("category"), missing_pins=proof.get("unresolved"),
                rebuilt_pins=rebuilt,
                dependency_compiler_control=ss.get("dependency_compiler_control"),
                dependency_builder=ss.get("dependency_builder"),
                source_diagnostics=s.get("source_failure_comparison", {}).get("comparison"),
                source_profile=ss.get("runtime_profile"), target_profile=ts.get("runtime_profile"),
                source_profile_sha256=profile_digest(sh, source_cmd, source_lock, ss, sa),
                target_profile_sha256=profile_digest(th, target_cmd, target_lock, ts, ta),
                source_mode=ss.get("build_mode"), target_mode=ts.get("build_mode"),
                different_settings=sorted(k for k in ss.keys() | ts.keys() if ss.get(k) != ts.get(k)) if ss and ts else None,
                source_exceptions=[next(iter(e)) if isinstance(e, dict) and e else e
                                   for e in proof.get("exceptions", [])],
                source_commit=s.get("commit"), target_commit=t.get("commit"),
                source_run=s.get("run_url"), target_run=t.get("run_url"), **diagnostic_counts(raw))

def main(source, target, dest):
    def index(parent):
        paths = {}
        for path in parent.glob("*/report.json"):
            cid = read_json(path)["case_id"]
            if cid in paths:
                raise ValueError(f"multiple reports for {cid}")
            paths[cid] = path.parent
        return paths
    sources, targets = index(source), index(target)
    cases = [row["case_id"] for row in read_json(dest / "results.json")["cases"]]
    rows = [assess(c, sources.get(c, source / "missing"), targets.get(c, target / "missing")) for c in cases]
    with (dest / "pairs.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    counts = {direction: dict(Counter(r["outcome"] for r in rows if r["direction"] == direction))
              for direction in ("amd64->arm64", "arm64->amd64")}
    (dest / "pairs.json").write_text(json.dumps(dict(counts=counts, cases=rows), indent=2))
    print("### 双向验证\n")
    for direction, statuses in counts.items():
        print(f"- {direction}: {statuses.get('paired', 0)}/{sum(statuses.values())} 配对通过，{statuses}")
    print("\n### 已配对项目的诊断次数复核（独立于原始判定）\n")
    for row in rows:
        if row["outcome"] == "paired" and row["diagnostic_equal"] is not True:
            print(f"- {row['case_id']} ({row['diagnostic_basis']}) " +
                  ("无通用计数，须核对专项证据" if row["diagnostic_equal"] is None else
                   f"缺少 {row['diagnostic_missing']}，多出 {row['diagnostic_extra']}"))
    print("\n### 构建前安装记录核对（两端冻结池中共有的包）\n")
    for status, count in Counter(r["installation"]["status"] for r in rows).items():
        print(f"- {status}: {count}")
    audits = Counter(r["native_dependency_audit"] for r in rows if r["native_dependency_audit"])
    if audits:
        print("\n### 架构特有依赖核验（独立记录，保留原配对判定）\n")
        for status, count in audits.items():
            print(f"- {status}: {count}")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
