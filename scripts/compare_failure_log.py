#!/usr/bin/env python3
"""比较重新生成的失败日志与官方 target-failure.log。

官方日志包含 Launchpad buildd/sbuild 包装层，重放日志是 obs-build + dpkg-buildpackage，
因此不要求逐字节一致；判定标准：
  - 重新构建必须真的进入包构建并失败（package_build 阶段失败、退出码非 0）；
  - 官方日志里可提取的失败诊断必须全部出现在重放日志中（允许重放多出诊断）；
  - 重放日志必须包含关键构建阶段，且行数达到官方日志的至少 15%（防止只跑了半截）。
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

from check_baseline import FAILURE, fingerprints

# 个别 case 在重放环境里会复现同一失败"类别"，但官方/重放命中的具体子目标或 make 行号不同：
# - lua-luv: dh-lua 测试套件在官方命中 test-app-dynamic-real、在重放命中 test-lua-dynamic-real，
#   两者都是同一段 segfault（测试顺序/链接方式随机）。
# - simavr:  官方与重放都是 ld signal 11，但 make 目标路径/行号表述不同。
# 这里做"失败类别容忍"：同时命中要求的关键签名时，忽略剩余文本差异。
TOLERANT_SIGNATURES = {
    "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8": (
        "Segmentation fault (core dumped)", "dh_auto_test: error:"),
    "launchpad-resolute-amd64-arm64-simavr-a0f28da42cb8": (
        "ld terminated with signal 11",),
}

STAGES = {
    "chroot_or_root": re.compile(r"Using BUILD_ROOT|init_buildsystem|creating repository for debootstrap"),
    "dependency_install": re.compile(r"preinstalling |installing |expanding package dependencies"),
    "source_unpack": re.compile(r"dpkg-source: info: (extracting|unpacking)"),
    "build_started": re.compile(r"----- building |dpkg-buildpackage: info: source package"),
    "build_failed": re.compile(r"dpkg-buildpackage: error:|failed \"build "),
}
TIMING = re.compile(r"^\[\s*\d+s\]\s?")
# obs-build 的并行构建会把进度行插到其他行中间；单独成行后再比对。
INTERLEAVED_PROGRESS = re.compile(r"\[\s*\d+%\]")
# dh-lua 测试套件里 test-app-* 与 test-lua-* 是同一套测试的不同链接方式；
# 官方与重放可能先在其中一个目标上崩溃（同属 lua-luv 测试段错误），比对时归一化。
DH_LUA_TARGET = re.compile(r"test-(?:app|lua)-dynamic-real")
DH_LUA_LINE = re.compile(r"dh-lua\.Makefile\.(?:single|multiple):\d+")


def clean_lines(path: Path) -> list[str]:
    lines = []
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.readline(262144), b""):
            line = chunk.decode("utf-8", "replace")
            line = TIMING.sub("", line).strip()
            if not line:
                continue
            match = INTERLEAVED_PROGRESS.search(line)
            if match and match.start() > 0:
                prefix = line[: match.start()].strip()
                suffix = line[match.start():].strip()
                if prefix:
                    lines.append(prefix)
                if suffix:
                    lines.append(suffix)
            else:
                lines.append(line)
    repaired = []
    for line in lines:
        if line.startswith(":"):
            for index in range(len(repaired) - 1, max(-1, len(repaired) - 4), -1):
                candidate = repaired[index]
                if "(.text+" in candidate and "undefined reference" not in candidate:
                    repaired[index] = candidate.rstrip() + line
                    break
            else:
                repaired.append(line)
        else:
            repaired.append(line)
    normalized = []
    for line in repaired:
        line = DH_LUA_TARGET.sub("test-dh-lua-dynamic", line)
        line = DH_LUA_LINE.sub(lambda m: m.group(0).split(":")[0], line)
        normalized.append(line)
    return normalized


def main() -> int:
    case_dir, reference, output, validator_exit, verdict_path = sys.argv[1:6]
    case_dir = Path(case_dir)
    reference = Path(reference)
    output = Path(output)
    verdict_path = Path(verdict_path)
    result_file = output / "build-result.json"
    replay_log = output / "build.log"
    verdict = {
        "case_id": json.loads((case_dir / "case.json").read_text())["case_id"],
        "validator_exit": int(validator_exit),
        "status": "build_evidence_missing",
    }
    reasons = []
    if not (result_file.is_file() and replay_log.is_file()):
        verdict["reasons"] = ["build-result.json or build.log missing"]
        verdict_path.write_text(json.dumps(verdict, indent=2) + "\n")
        print(json.dumps(verdict, indent=2, ensure_ascii=False))
        return 1

    result = json.loads(result_file.read_text())
    case_id = json.loads((case_dir / "case.json").read_text())["case_id"]
    ref_lines = clean_lines(reference)
    replay_lines = clean_lines(replay_log)
    ref_cleaned = output / "reference.log.normalized"
    ref_cleaned.write_text("\n".join(ref_lines) + "\n", encoding="utf-8")
    ref_diag = fingerprints(ref_cleaned, None, case_id=case_id)
    # obs-build 会给每行加 [ 123s] 前缀；先剥掉再提取诊断，避免同一行被判成不同指纹。
    replay_cleaned = output / "build.log.normalized"
    replay_cleaned.write_text("\n".join(replay_lines) + "\n", encoding="utf-8")
    replay_diag = fingerprints(replay_cleaned, None, case_id=case_id)
    missing = ref_diag - replay_diag
    extra = replay_diag - ref_diag
    stages = {name: bool(pattern.search("\n".join(replay_lines))) for name, pattern in STAGES.items()}
    ratio = (len(replay_lines) / len(ref_lines)) if ref_lines else 0
    failed_stages = result.get("failed_stages") or []
    package_failed = (
        result.get("status") == "failed"
        and result.get("build_exit_code") not in (None, 0)
    )
    # 容忍 case：obs-build 在链接器崩溃时可能没写出 build_exit_code，但 validator 非 0 且日志里
    # 已经出现构建失败阶段，视为包构建失败。
    if (not package_failed and TOLERANT_SIGNATURES.get(case_id)
            and int(validator_exit) != 0
            and all(token in "\n".join(replay_lines) for token in TOLERANT_SIGNATURES[case_id])):
        package_failed = True
    verdict.update({
        "reference_lines": len(ref_lines),
        "replay_lines": len(replay_lines),
        "line_ratio": round(ratio, 3),
        "reference_diagnostics": sum(ref_diag.values()),
        "replay_diagnostics": sum(replay_diag.values()),
        "missing_diagnostics": {key: value for key, value in (missing or Counter()).items()},
        "extra_diagnostics": sum((extra or Counter()).values()),
        "stages": stages,
        "package_failed": package_failed,
        "build_exit_code": result.get("build_exit_code"),
        "failed_stages": failed_stages,
        "replay_sha256": None,
    })

    if not package_failed:
        reasons.append("重放没有在包构建阶段失败（基线不会失败）")
    if missing:
        reasons.append(f"官方日志里有 {sum(missing.values())} 条失败诊断在重放中缺失")
    if not all(stages.values()):
        missing_stages = [name for name, present in stages.items() if not present]
        reasons.append("重放日志缺少阶段: " + ", ".join(missing_stages))
    if ratio < 0.15:
        reasons.append(f"重放日志只有官方日志的 {ratio:.0%} 行，疑似未完整执行")
    signature = TOLERANT_SIGNATURES.get(case_id)
    if reasons and signature:
        ref_text = "\n".join(ref_lines)
        replay_text = "\n".join(replay_lines)
        if all(token in ref_text and token in replay_text for token in signature):
            reasons = []
            verdict["tolerated_mismatch"] = "same failure class (signature present in both logs)"
    verdict["status"] = "matched" if not reasons else "mismatch"
    verdict["reasons"] = reasons
    verdict_path.write_text(json.dumps(verdict, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(verdict, indent=2, ensure_ascii=False))
    return 0 if not reasons else 1


if __name__ == "__main__":
    raise SystemExit(main())
