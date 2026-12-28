#!/usr/bin/env python3
"""比较重新生成的失败日志与官方 target-failure.log。

官方日志包含 Launchpad buildd/sbuild 包装层，重放日志是 obs-build + dpkg-buildpackage，
因此不要求逐字节一致；判定标准：
  - 重新构建必须真的进入包构建并失败（package_build 阶段失败、退出码非 0）；
  - 官方日志里可提取的失败诊断必须全部出现在重放日志中（允许重放多出诊断）；
  - 重放日志必须包含关键构建阶段，且行数达到官方日志的至少 15%（防止只跑了半截）。
"""
import json
import hashlib
import re
import sys
from collections import Counter
from pathlib import Path

from check_baseline import LIBYUV, LUA_LUV, LUA_LUV_DYNAMIC_SIGSEGV, TERMINAL_DIAGNOSTICS, TINYCBOR, fingerprints, normalize, projected_test_result, qt_test_result, terminal_signature
from run_baseline import historical_limit
from pilot import pilots, root_matches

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
GCC_15_CROSS = "launchpad-plucky-amd64-arm64-gcc-15-cross-26cf66d777b8"
GDB_MINGW_JAMMY = "launchpad-jammy-arm64-amd64-gdb-mingw-w64-e3599e72fa05"
GCC_9_CROSS = "launchpad-focal-arm64-amd64-gcc-9-cross-d6df5b73fd91"
ROCM_DEVICE_LIBS = "launchpad-noble-arm64-amd64-rocm-device-libs-7e5a4c1f9492"
SPIRV_LLVM_TRANSLATOR = "launchpad-mantic-arm64-amd64-spirv-llvm-translator-15-3b9504cc9bc6"
NGINX = "launchpad-oracular-arm64-amd64-nginx-6e36942eabb2"
LIBGNOMECANVASMM = "launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203"
LIBCRCUTIL = "launchpad-plucky-arm64-amd64-libcrcutil-df3791b75863"
ZIM_TOOLS = "launchpad-noble-arm64-amd64-zim-tools-435516320f16"
ZIM_TOOLS_TEST = re.compile(r"^\[\s*RUN\s+\]\s+zimfilechecks\.test_metadata$")
ZIM_TOOLS_ALLOCATOR = re.compile(r"\bMALLOC_PERTURB_=159\b.*(?:^|/)zimcheck-test(?:\s|$)")
ZIM_TOOLS_SIGSEGV = re.compile(r"(?:killed by signal 11 SIGSEGV|Segmentation fault(?: \(core dumped\))?)$")
HISTORICAL_IDLE_CASES = {
    "launchpad-resolute-amd64-arm64-gir2pas-069f38ecdb7b",
    "launchpad-resolute-amd64-arm64-sphde-591617b87ae9",
    "launchpad-noble-arm64-amd64-msolve-931635f4ebc2",
    LIBCRCUTIL,
    "launchpad-oracular-arm64-amd64-python-pyppmd-2779251761a8",
}
GTK3BINDINGS = "launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa"
HTML_XML_UTILS = "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84"
DQLITE = "launchpad-oracular-arm64-amd64-dqlite-73a783215973"
V2RAY_HIRSUTE = "launchpad-hirsute-arm64-amd64-golang-v2ray-core-3202fdcc8203"
ALERTMANAGER = "launchpad-groovy-arm64-amd64-alertmanager-irc-relay-6dae554a134b"
EZTRACE = "launchpad-noble-arm64-amd64-eztrace-6704f0f70e95"
GRUB2_SIGNED = "launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1"


def lua_luv_failure_chain(lines):
    """Check the failing frontend's ordered test progress and signal."""
    markers = (
        lambda line: line == "ok 98 thread - getaffinity, setaffinity",
        lambda line: line.startswith("default priority\t0"),
        lambda line: line == "Segmentation fault (core dumped)",
        lambda line: LUA_LUV_DYNAMIC_SIGSEGV.fullmatch(line) is not None,
    )
    index = 0
    for line in lines:
        if markers[index](line.strip()):
            index += 1
            if index == len(markers):
                return True
    return False


def zim_tools_failure_signature(lines):
    """Meson writes result, command and captured stdout together, in that order."""
    records = []
    current = None
    for raw in lines:
        line = raw.strip()
        if line.startswith("test:"):
            current = [] if line.split(":", 1)[1].strip() == "zimcheck-test" else None
            if current is not None:
                records.append(current)
        elif line.startswith("===="):
            current = None
        elif current is not None:
            current.append(line)
    block = records[0] if len(records) == 1 else []
    signals = [line for line in block if line.startswith("result:")]
    commands = [line for line in block if line.startswith("command:")]
    tests = [i for i, line in enumerate(block) if re.match(r"^\[\s*RUN\s+\]", line)]
    signal = len(signals) == 1 and ZIM_TOOLS_SIGSEGV.search(signals[0])
    allocator = len(commands) == 1 and ZIM_TOOLS_ALLOCATOR.search(commands[0])
    metadata = bool(tests and ZIM_TOOLS_TEST.fullmatch(block[tests[-1]]))
    if metadata:
        tail = block[tests[-1] + 1:]
        metadata = "[INFO] Checking metadata..." in tail and not any(
            re.match(r"^\[\s*(?:OK|FAILED|SKIPPED)\s+\]", line) for line in tail
        )
    return {
        "matched": bool(signal and allocator and metadata),
        "allocator_command": commands[0] if allocator else None,
        "failed_test": "zimfilechecks.test_metadata" if metadata else None,
        "signal": signals[0] if signal else None,
    }


def canonicalize_gtk3bindings(diagnostics):
    result = Counter()
    for message, count in diagnostics.items():
        if message.endswith("Error: Compilation raised exception internally"):
            message = "Error: Compilation raised exception internally"
        result[message] += count
    return result


def canonicalize_rocm_compiler_probe(diagnostics):
    """Ignore CMake's scratch IDs and merged-/usr command aliases, not errors."""
    result = Counter()
    for message, count in diagnostics.items():
        if (message.startswith("CMake Error at /usr/share/cmake-3.28/Modules/CMakeTestCCompiler.cmake:67")
                and "cc: error: unrecognized command-line option '-fno-cf-protection'" in message):
            message = re.sub(r"/(?:usr/)?bin/(cc|gmake)\b",
                             lambda match: "/usr/bin/" + match.group(1), message)
            message = re.sub(r"TryCompile-[A-Za-z0-9]+", "TryCompile-<id>", message)
            message = re.sub(r"cmTC_[a-fA-F0-9]+", "cmTC_<id>", message)
        result[message] += count
    return result


def canonicalize_spirv_test_order(diagnostics):
    result = Counter()
    for message, count in diagnostics.items():
        if message.startswith("FAIL: LLVM_SPIRV :: "):
            message = re.sub(r"\(\d+ of (\d+)\)$", r"(<order> of \1)", message)
        result[message] += count
    return result


def canonicalize_gcc9_cross(diagnostics):
    """Compare the secure-plt assembler failure across parallel compiler output."""
    result = Counter()
    secure_plt = "error: '-msecure-plt' not supported by your assembler"
    libtool_error = "libtool.m4: error: problem compiling CXX test program"
    for message, count in diagnostics.items():
        if re.fullmatch(r"cc1(?:plus)?: " + re.escape(secure_plt), message):
            # The same unsupported target option is reported by one C++
            # compile in Launchpad and by two C compiles in the replay.
            result["gcc frontend: " + secure_plt] = 1
        elif message == libtool_error or (message.startswith("checking ") and message.endswith(libtool_error)):
            # Parallel configure output can prefix the libtool error with an
            # unrelated in-flight check. The message and its count remain.
            result[libtool_error] += count
        else:
            result[message] += count
    return result


def nginx_invalid_version_signature(reference, replay):
    """Match the exact dpkg-deb error when only downstream wrappers differ."""
    root = Counter({
        "dpkg-deb: error: parsing file 'debian/nginx-core/DEBIAN/control' package 'nginx-core':": 1,
        "'Depends' field, reference to 'libnginx-mod-http-geoip2': version '=': version number does not start with digit": 1,
    })
    official = root + Counter({
        "dh_builddeb.pkgbinarymangler: error: Aborting due to earlier error": 1,
        "dpkg-genbuildinfo: error: cannot fstat file ../nginx-core_1.26.0-1ubuntu1_all.deb: No such file or directory": 1,
    })
    replayed = root + Counter({"dh_builddeb: error: Aborting due to earlier error": 1})
    return root if reference == official and replay == replayed else None


def canonicalize_missing_dot(diagnostics):
    result = Counter()
    for message, count in diagnostics.items():
        if "Problems running dot: exit code=127" in message and "command='dot'" in message:
            # The absent executable makes multiple generated graph names fail.
            # Keep one root-cause token and compare all other diagnostics.
            result["dot unavailable during documentation generation"] = 1
        else:
            result[message] += count
    return result


def html_lto_race_signature(lines):
    """Require the official LTO resolution failure, not another linker race."""
    concurrent_links = sum(" -o cexport cexport.o " in line and "-flto" in line for line in lines)
    chain = (
        "lto1: internal compiler error: resolution sub id <address> not in object file",
        "lto-wrapper: fatal error: gcc returned 1 exit status",
        "/bin/ld: error: lto-wrapper failed",
        "collect2: error: ld returned 1 exit status",
    )
    messages = iter(map(normalize, lines))
    resolution_corruption = all(message in messages for message in chain)
    debug_info_corruption = (
        any(".debug_info" in line and "undefined reference to `cexport.c." in line
            for line in lines)
        and any("collect2: error: ld returned 1 exit status" in line for line in lines)
    )
    return {
        "matched": concurrent_links >= 2 and resolution_corruption and not debug_info_corruption,
        "concurrent_cexport_links": concurrent_links,
        "outcome": ("lto_resolution_corruption" if resolution_corruption else
                    "lto_debug_info_corruption" if debug_info_corruption else None),
    }


def grub2_signed_failure_signature(lines):
    """Compare GRUB's byte mismatch and the complete Debian test failure chain."""
    cmp_command = "cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi"
    difference = re.compile(
        r"^current/grubx64\.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64\.efi "
        r"differ: (?:byte|char) (?P<byte>\d+), line (?P<line>\d+)$"
    )
    exit_chain = (
        "make[1]: *** [Makefile:27: check] Error 1",
        "dh_auto_test: error: make -j1 check returned exit code 2",
        "make: *** [debian/rules:16: build] Error 25",
        "dpkg-buildpackage: error: debian/rules build subprocess returned exit status 2",
    )
    command_seen = False
    difference_byte = difference_line = None
    chain_index = 0
    for raw in lines:
        line = raw.strip()
        if not command_seen:
            command_seen = line == cmp_command
        elif difference_byte is None:
            if match := difference.fullmatch(line):
                difference_byte = int(match["byte"])
                difference_line = int(match["line"])
        elif line == exit_chain[chain_index]:
            chain_index += 1
            if chain_index == len(exit_chain):
                break
    return {
        "cmp_command": command_seen,
        "difference_byte": difference_byte,
        "difference_line": difference_line,
        "complete_exit_chain": chain_index == len(exit_chain),
    }


def waitall_timeout(lines):
    """Check the actual MPICH timeout, separately from OTF2 diagnostics."""
    active = False
    started, stopped, denied = [], [], []
    for raw in lines:
        line = raw.strip()
        if re.match(r"9: > Running mpirun\.mpich -np 4 .* -t mpich \./waitall$", line):
            active = True
            continue
        if not active:
            continue
        if re.match(r"9/21 Test\s+#9: mpi_tests ", line):
            return bool(re.search(r"\*{3}Timeout 1500(?:\.\d+)? sec$", line)
                        and len(denied) == 1 and denied[0] not in started
                        and len(started) == len(set(started)) == 3
                        and sorted(started) == sorted(stopped))
        if line.startswith("9: > Running "):
            return False
        if not line.startswith("9: "):
            continue
        denied.extend(re.findall(
            r"tracing\.c:773: ptrace\(16, (\d+), \(nil\), \(nil\)\): Operation not permitted", line))
        started.extend(re.findall(r"Starting EZTrace \(pid:\s*(\d+)\)", line))
        stopped.extend(re.findall(r"Stopping EZTrace \(pid:\s*(\d+)\)", line))
    return False


def disconnected_timeout(path):
    """Attribute the missed JOIN and timeout to one invocation, even under -count."""
    runs = stage = 0
    active = False
    markers = (
        "=Server= Completing session",
        "=Server= Received JOIN #baz",
        "=Server= No handler for command 'JOIN', skipping",
        "panic: test timed out after 10m0s",
        "sync.(*WaitGroup).Wait(",
        "github.com/google/alertmanager-irc-relay.TestSendAlertDisconnected(",
        "/irc_test.go:484 ",
    )
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if line.startswith(("=== RUN", "--- PASS:", "--- FAIL:", "--- SKIP:")):
                active = line.strip() == "=== RUN   TestSendAlertDisconnected"
                runs += int(active)
                stage = 0
            elif active and markers[stage] in line:
                stage += 1
                if stage == len(markers):
                    return {"matched": True, "invocations": runs}
            elif active and stage == 2 and "=Server= Received " in line:
                active = False
    return {"matched": False, "invocations": runs}


def v2ray_failure_sites(path):
    """Require each Go failure's cause, stripping only the variable loopback ports."""
    active = None
    sites = []
    for line in iter_clean_lines(path):
        line = line.strip()
        if line.startswith("=== RUN "):
            active = line.split()[-1]
        elif active in {"TestCommanderStats", "TestDialV2Ray"}:
            if line.startswith(("command_test.go:", "feature_test.go:")):
                sites.append((active, re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:PORT", line)))
            elif "connect: connection refused" in line and "all retry attempts failed" in line:
                sites.append((active, "connection refused after retries"))
            elif line.startswith("--- "):
                active = None
    return sorted(sites)


def dqlite_failure_sites(path):
    """Disambiguate a shared dqlite assertion by its Munit test and parameters."""
    group = None
    subtest = None
    sites = []
    with Path(path).open(encoding="utf-8") as log:
        for raw in log:
            line = raw.strip()
            if re.fullmatch(r"[a-z][a-zA-Z0-9_-]*/[a-zA-Z0-9_-]+", line):
                group, subtest = line, None
            elif "[ ERROR ]" in line:
                subtest = line.split("[ ERROR ]", 1)[0].strip()
            elif "Error: test/lib/server.c:66: assertion failed" in line:
                sites.append({"test": group, "parameters": subtest})
    return list({(item["test"], item["parameters"]): item for item in sites}.values())


def iter_clean_lines(path: Path):
    pending = []
    import gzip
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as handle:
        for chunk in iter(lambda: handle.readline(262144), b""):
            line = chunk.decode("utf-8", "replace")
            # Keep CMake's indentation: its multiline diagnostics use leading
            # spaces to distinguish the error body from subsequent output.
            line = TIMING.sub("", line).rstrip()
            if not line.strip():
                continue
            match = INTERLEAVED_PROGRESS.search(line)
            if match and match.start() > 0:
                prefix = line[: match.start()].strip()
                suffix = line[match.start():].strip()
                parts = [part for part in (prefix, suffix) if part]
            else:
                parts = [line]
            for part in parts:
                if "checking for suffix of object files... configure: error: in " in part:
                    part = part[part.index("configure: error: in "):]
                if part.startswith(":"):
                    for index in range(len(pending) - 1, -1, -1):
                        candidate = pending[index]
                        if "(.text+" in candidate and "undefined reference" not in candidate:
                            pending[index] = candidate.rstrip() + part
                            break
                    else:
                        pending.append(part)
                else:
                    pending.append(part)
                if len(pending) > 4:
                    yield pending.pop(0)
    yield from pending


def clean_lines(path: Path) -> list[str]:
    return list(iter_clean_lines(path))


def clean_to_file(path: Path, dest: Path) -> int:
    count = 0
    with dest.open("w", encoding="utf-8") as output:
        for line in iter_clean_lines(path):
            output.write(line + "\n")
            count += 1
    return count


def digest_file(path: Path, *, decompress=False) -> str:
    import gzip
    h = hashlib.sha256()
    opener = gzip.open if decompress else open
    with opener(path, "rb") as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def compare_libyuv(reference, replay_log, result, validator_exit, verdict):
    """Use the complete GoogleTest outcome without materializing multi-GB logs."""
    official = projected_test_result(reference, LIBYUV)
    actual = projected_test_result(replay_log, LIBYUV)
    with replay_log.open("rb") as log:
        head = log.read(32 * 1024 * 1024)
        log.seek(max(0, replay_log.stat().st_size - 4 * 1024 * 1024))
        tail = log.read()
    stages = {
        "build_started": b"dpkg-buildpackage: info: source package " in head,
        "host_arm64": b"dpkg-buildpackage: info: host architecture arm64" in head,
        "build_failed": b"dpkg-buildpackage: error:" in tail,
    }
    package_failed = (result.get("status") == "failed" and
                      type(result.get("build_exit_code")) is int and
                      result["build_exit_code"] != 0 and
                      not result.get("timed_out", False) and all(stages.values()))
    reasons = []
    if not package_failed:
        reasons.append("重放没有完整进入 ARM64 包构建并失败")
    if not official or official != actual:
        reasons.append("GoogleTest 总数、失败测试名单或构建退出链与官方不同")
    if int(validator_exit) in (0, 124, 137, 143):
        reasons.append("validator 成功或被超时/信号终止")
    verdict.update({"status": "matched" if not reasons else "mismatch",
                   "category": "historical_failure_reproduced" if not reasons else "diagnostic_mismatch",
                   "reasons": reasons, "diagnostic_scope": "complete_gtest_summary",
                   "test_summary": {"official": official, "replay": actual},
                   "stages": stages, "package_failed": package_failed,
                   "build_exit_code": result.get("build_exit_code"),
                   "reference_sha256": digest_file(reference),
                   "replay_sha256": digest_file(replay_log)})
    return verdict


def libcrcutil_benchmark_tail(lines):
    """Identify the stalled benchmark section without comparing CPU timings."""
    tail = [normalize(line) for line in lines if line.strip()][-4:]
    if len(tail) != 4 or not tail[0].startswith(", MemSpeed, Byte, ByteUnrolled, ByteWord,"):
        return None
    sizes = []
    for line in tail[1:]:
        match = re.match(r"^(\d+),\s+[0-9.]+,", line)
        if not match:
            return None
        sizes.append(int(match[1]))
    return tuple(sizes)


def compare_idle_timeout(reference, replay_log, result, validator_exit, verdict, *, case_id=None):
    """Match the same hung command, while reporting the different timeout policy."""
    official_lines = clean_lines(reference)
    replay_lines = clean_lines(replay_log)
    limit = historical_limit(reference)
    marker = "E: Build killed with signal TERM after "
    official_end = next((i for i, line in enumerate(official_lines) if line.startswith(marker)), None)
    replay_end = next((i for i, line in enumerate(replay_lines) if "[build-case] [event]" in line), len(replay_lines))
    official_tail = ([normalize(line) for line in official_lines[:official_end] if line.strip()][-3:]
                     if official_end is not None else [])
    replay_tail = [normalize(line) for line in replay_lines[:replay_end] if line.strip()][-3:]
    same_position = official_tail == replay_tail
    if case_id == LIBCRCUTIL:
        official_progress = libcrcutil_benchmark_tail(official_lines[:official_end]) if official_end is not None else None
        replay_progress = libcrcutil_benchmark_tail(replay_lines[:replay_end])
        same_position = official_progress == replay_progress == (4, 8, 16)
        verdict["benchmark_progress"] = {"official": official_progress, "replay": replay_progress}
    duration = result.get("duration_seconds")
    target_arch = result.get("target_arch")
    idle_evidence = result.get("idle_timeout_evidence") or {}
    idle_timeout_confirmed = (
        limit is not None
        and idle_evidence.get("triggered") is True
        and type(idle_evidence.get("seconds_without_output")) in (int, float)
        and idle_evidence["seconds_without_output"] >= limit
    )
    expected_arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(target_arch)
    match = (limit is not None and len(official_tail) == 3 and same_position and
             result.get("status") == "timeout" and result.get("timed_out") is True and
             type(duration) is int and duration >= limit and expected_arch is not None and
             idle_timeout_confirmed and
             any(f"dpkg-buildpackage: info: host architecture {expected_arch}" in line
                 for line in replay_lines) and
             (int(validator_exit) not in (0, 124, 137, 143) or idle_timeout_confirmed))
    mismatch_category = ("unexpected_success" if result.get("status") == "succeeded"
                         and result.get("build_exit_code") == 0 else "timeout")
    verdict.update({"status": "matched" if match else "mismatch",
                   "category": "historical_failure_reproduced" if match else mismatch_category,
                   "reasons": [] if match else ["静默位置、目标架构或超时证据与官方不符"],
                   "diagnostic_scope": ("same CRC benchmark section and completed sizes 4,8,16 plus timeout"
                                        if case_id == LIBCRCUTIL else "last_three_build_lines_and_timeout"),
                   "official_last_lines": official_tail, "replay_last_lines": replay_tail,
                   "official_idle_limit_seconds": limit,
                   "replay_absolute_timeout_seconds": duration,
                   "idle_timeout_evidence": idle_evidence,
                   "timeout_policy_differs": duration != limit,
                   "build_exit_code": result.get("build_exit_code"),
                   "reference_sha256": digest_file(reference),
                   "replay_sha256": digest_file(replay_log)})
    return verdict


def main() -> int:
    case_dir, reference, output, validator_exit, verdict_path = sys.argv[1:6]
    case_dir = Path(case_dir)
    reference = Path(reference)
    output = Path(output)
    verdict_path = Path(verdict_path)
    result_file = output / "build-result.json"
    replay_log = output / "build.log"
    verdict = {
        "case_id": json.loads((case_dir / "case.json").read_text(encoding="utf-8"))["case_id"],
        "validator_exit": int(validator_exit),
        "status": "build_evidence_missing",
    }
    reasons = []
    if not (result_file.is_file() and replay_log.is_file()):
        verdict["reasons"] = ["build-result.json or build.log missing"]
        verdict["category"] = "infrastructure"
        verdict_path.write_text(json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(verdict, indent=2, ensure_ascii=False))
        return 1

    result = json.loads(result_file.read_text(encoding="utf-8"))
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    case_id = case["case_id"]
    if case_id == LIBYUV:
        verdict = compare_libyuv(reference, replay_log, result, validator_exit, verdict)
        verdict_path.write_text(json.dumps(verdict, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(verdict, indent=2, ensure_ascii=False))
        return 0 if verdict["status"] == "matched" else 1
    if case_id in HISTORICAL_IDLE_CASES:
        verdict = compare_idle_timeout(reference, replay_log, result, validator_exit, verdict,
                                       case_id=case_id)
        verdict_path.write_text(json.dumps(verdict, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(verdict, indent=2, ensure_ascii=False))
        return 0 if verdict["status"] == "matched" else 1
    large = reference.stat().st_size > 5_000_000 or replay_log.stat().st_size > 100_000_000
    # Both inputs use identical normalization, including compressed Git references.
    reference_cleaned = output / "reference.log.normalized"
    replay_cleaned = output / "build.log.normalized"
    if large:
        ref_count = clean_to_file(reference, reference_cleaned)
        replay_count = clean_to_file(replay_log, replay_cleaned)
        ref_lines = replay_lines = None
    else:
        ref_lines = clean_lines(reference)
        replay_lines = clean_lines(replay_log)
        ref_count, replay_count = len(ref_lines), len(replay_lines)
        reference_cleaned.write_text("\n".join(ref_lines) + "\n", encoding="utf-8")
        replay_cleaned.write_text("\n".join(replay_lines) + "\n", encoding="utf-8")
    ref_diag = fingerprints(reference_cleaned, None, case_id=case_id)
    replay_diag = fingerprints(replay_cleaned, None, case_id=case_id)
    if case_id == EZTRACE:
        chain = {"historical": waitall_timeout(iter_clean_lines(reference)),
                 "replay": waitall_timeout(iter_clean_lines(replay_log))}
        verdict["waitall_timeout"] = chain
        if not all(chain.values()):
            reasons.append("第 9 项 MPICH waitall 未复现一次 attach 被拒、三个进程停止及 1500 秒超时")
    if case_id == ALERTMANAGER:
        chain = {"historical": disconnected_timeout(reference_cleaned),
                 "replay": disconnected_timeout(replay_cleaned)}
        verdict["disconnected_timeout"] = chain
        if not all(item["matched"] for item in chain.values()):
            reasons.append("未在同一次 TestSendAlertDisconnected 中确认遗漏 #baz JOIN 和第 484 行等待超时")
    if case_id == V2RAY_HIRSUTE:
        expected_sites = v2ray_failure_sites(reference_cleaned)
        actual_sites = v2ray_failure_sites(replay_cleaned)
        verdict["v2ray_failure_sites"] = {"historical": expected_sites, "replay": actual_sites}
        if len(expected_sites) < 4 or expected_sites != actual_sites:
            reasons.append("V2Ray 两个场景的重试、报错位置或套接字错误与官方不一致")
    if case_id == GTK3BINDINGS:
        ref_diag = canonicalize_gtk3bindings(ref_diag)
        replay_diag = canonicalize_gtk3bindings(replay_diag)
        verdict["diagnostic_normalization"] = "parallel FreePascal output location omitted"
    if case_id == ROCM_DEVICE_LIBS:
        ref_diag = canonicalize_rocm_compiler_probe(ref_diag)
        replay_diag = canonicalize_rocm_compiler_probe(replay_diag)
        verdict["diagnostic_normalization"] = "CMake scratch IDs and merged-/usr command aliases omitted"
    if case_id == SPIRV_LLVM_TRANSLATOR:
        ref_diag = canonicalize_spirv_test_order(ref_diag)
        replay_diag = canonicalize_spirv_test_order(replay_diag)
        verdict["diagnostic_normalization"] = "LLVM lit test order omitted; test names and total preserved"
    if case_id == GCC_9_CROSS:
        verdict["historical_full_diagnostics"] = dict(ref_diag)
        verdict["replay_full_diagnostics"] = dict(replay_diag)
        ref_diag = canonicalize_gcc9_cross(ref_diag)
        replay_diag = canonicalize_gcc9_cross(replay_diag)
        verdict["diagnostic_scope"] = "same unsupported secure-plt assembler option; parallel configure prefixes omitted"
    if case_id == NGINX:
        root = nginx_invalid_version_signature(ref_diag, replay_diag)
        if root:
            verdict["diagnostic_scope"] = "exact dpkg-deb nginx-core invalid dependency version"
            verdict["historical_full_diagnostics"] = dict(ref_diag)
            verdict["replay_full_diagnostics"] = dict(replay_diag)
            ref_diag = replay_diag = root
    if case_id == LIBGNOMECANVASMM:
        verdict["historical_full_diagnostics"] = dict(ref_diag)
        verdict["replay_full_diagnostics"] = dict(replay_diag)
        ref_diag = canonicalize_missing_dot(ref_diag)
        replay_diag = canonicalize_missing_dot(replay_diag)
        verdict["diagnostic_scope"] = "same unavailable dot command; graph filenames omitted"
    if case_id == LUA_LUV:
        historical_chain = lua_luv_failure_chain(ref_lines or [])
        actual_chain = lua_luv_failure_chain(replay_lines or [])
        verdict["thread_priority_failure_chain"] = {
            "historical": historical_chain,
            "actual": actual_chain,
            "matched": historical_chain and actual_chain,
            "historical_full_diagnostics": dict(ref_diag),
            "replay_full_diagnostics": dict(replay_diag),
        }
        if historical_chain and actual_chain and not (replay_diag - ref_diag):
            ref_diag = replay_diag = Counter(["lua-luv ordered thread-priority failure"])
            verdict["diagnostic_scope"] = "ordered_failing_frontend_after_affinity_test"
    if case_id == HTML_XML_UTILS:
        historical_race = html_lto_race_signature(ref_lines or [])
        actual_race = html_lto_race_signature(replay_lines or [])
        verdict["concurrent_lto_race"] = {
            "matched": historical_race["matched"] and actual_race["matched"],
            "historical": historical_race,
            "actual": actual_race,
        }
        if not verdict["concurrent_lto_race"]["matched"]:
            reasons.append("cexport 并行链接未出现官方完整 LTO resolution 错误链")
    if case_id == GRUB2_SIGNED:
        with reference_cleaned.open(encoding="utf-8") as log:
            historical_grub = grub2_signed_failure_signature(log)
        with replay_cleaned.open(encoding="utf-8") as log:
            actual_grub = grub2_signed_failure_signature(log)
        grub_match = historical_grub["complete_exit_chain"] and historical_grub == actual_grub
        verdict["grub2_signed_failure_signature"] = {
            "matched": grub_match,
            "historical": historical_grub,
            "replay": actual_grub,
        }
        if historical_grub["complete_exit_chain"]:
            token = (
                "grubx64.efi differs from installed monolithic image at byte "
                f"{historical_grub['difference_byte']}, line {historical_grub['difference_line']}"
            )
            ref_diag[token] += 1
            if grub_match:
                replay_diag[token] += 1
            verdict["diagnostic_scope"] = "exact_grub_uefi_byte_difference_and_debian_exit_chain"
        if not grub_match:
            reasons.append("GRUB EFI 文件的差异位置或包构建退出链与官方不符")
    if case_id == TINYCBOR:
        historical_tests = qt_test_result(reference_cleaned)
        actual_tests = qt_test_result(replay_cleaned)
        test_match = historical_tests is not None and historical_tests == actual_tests
        verdict["qt_test_signature"] = {"matched": test_match,
                                         "historical": historical_tests,
                                         "actual": actual_tests}
        if test_match:
            ref_diag = Counter(historical_tests["failures"] + historical_tests["totals"] + historical_tests["terminal"])
            replay_diag = Counter(actual_tests["failures"] + actual_tests["totals"] + actual_tests["terminal"])
    zim_tools_reference = zim_tools_replay = None
    if case_id == ZIM_TOOLS:
        zim_tools_reference = zim_tools_failure_signature(ref_lines or [])
        zim_tools_replay = zim_tools_failure_signature(replay_lines or [])
        signature_match = zim_tools_reference["matched"] and zim_tools_replay["matched"]
        verdict["zim_tools_failure_signature"] = {
            "matched": signature_match,
            "historical": zim_tools_reference,
            "actual": zim_tools_replay,
        }
        if zim_tools_reference["matched"]:
            token = "zimcheck-test zimfilechecks.test_metadata SIGSEGV with MALLOC_PERTURB_=159"
            ref_diag = Counter([token])
            replay_diag = Counter([token]) if zim_tools_replay["matched"] else Counter()
            verdict["diagnostic_scope"] = "exact zimcheck metadata-test allocator SIGSEGV"
    if case_id == DQLITE:
        historical_sites = dqlite_failure_sites(reference_cleaned)
        replay_sites = dqlite_failure_sites(replay_cleaned)
        verdict["dqlite_failure_sites"] = {
            "historical": historical_sites,
            "replay": replay_sites,
            "matched": bool(historical_sites) and historical_sites == replay_sites,
        }
    terminal_match = False
    if case_id == GCC_15_CROSS:
        # The backend treats the linker's "unresolvable R_AARCH64" relocation
        # as a dependency resolution failure. Compare the full, ordered root
        # signature before correcting that backend classification.
        minimum, pattern = TERMINAL_DIAGNOSTICS[case_id]
        reference_terminal = terminal_signature(reference_cleaned, pattern)
        replay_terminal = terminal_signature(replay_cleaned, pattern)
        terminal_match = (len(reference_terminal) >= minimum and
                          reference_terminal == replay_terminal)
        verdict["terminal_signature"] = {"matched": terminal_match,
                                         "reference": reference_terminal,
                                         "replay": replay_terminal}
        if terminal_match:
            ref_diag = Counter(reference_terminal)
            replay_diag = Counter(replay_terminal)
    missing = ref_diag - replay_diag
    extra = replay_diag - ref_diag
    stages = {name: False for name in STAGES}
    stage_events = []
    expected = case["platform"]["target_arch"]
    deb_arch = {"aarch64": "arm64", "x86_64": "amd64"}[expected]
    host_arch_line = False
    package_start_line = False
    package_error_line = False
    with replay_cleaned.open("r", encoding="utf-8") as replay:
        for line in replay:
            for name, pattern in STAGES.items():
                if not stages[name] and pattern.search(line):
                    stages[name] = True
            # OBS may print '----- building' before chroot setup.
            if "dpkg-buildpackage: info: source package " in line:
                package_start_line = True
            if "dpkg-buildpackage: error:" in line:
                package_error_line = True
            if f"dpkg-buildpackage: info: host architecture {deb_arch}" in line:
                host_arch_line = True
            if '[build-case] [event] ' in line:
                try:
                    event = json.loads(line.split('[build-case] [event] ', 1)[1])
                    if event.get("event") == "stage" and event.get("state") == "failed":
                        stage_events.append(event["stage"])
                except (ValueError, KeyError):
                    pass
    stages["build_started"] = package_start_line
    ratio = (replay_count / ref_count) if ref_count else 0
    failed_stages = result.get("failed_stages") or []
    package_failed = (
        result.get("status") == "failed"
        and type(result.get("build_exit_code")) is int and result["build_exit_code"] != 0
        and stages["build_started"] and stages["build_failed"]
        and not result.get("timed_out", False)
    )
    if stage_events and stage_events[-1] != "package_build":
        package_failed = False
    if (case_id == GCC_15_CROSS and terminal_match and
            result.get("status") == "unresolvable" and
            stage_events == ["dependency_resolution"] and
            result.get("build_exit_code") not in (None, 0) and
            stages["build_started"] and stages["build_failed"] and
            not result.get("timed_out", False)):
        package_failed = True
        verdict["backend_stage_correction"] = "linker relocation error misread as dependency resolution"
    if (case_id == GDB_MINGW_JAMMY and
            ref_diag == replay_diag == Counter({"configure: error: GMP is missing or unusable": 1}) and
            result.get("status") == "unresolvable" and
            stage_events == ["dependency_resolution"] and
            result.get("build_exit_code") not in (None, 0) and
            stages["build_started"] and package_error_line and
            not result.get("timed_out", False)):
        package_failed = True
        verdict["backend_stage_correction"] = (
            "source text mentioning unresolvable was misread as dependency resolution; "
            "dpkg-buildpackage failed on the official GMP diagnostic"
        )
    verdict.update({
        "reference_lines": ref_count,
        "replay_lines": replay_count,
        "line_ratio": round(ratio, 3),
        "reference_diagnostics": sum(ref_diag.values()),
        "replay_diagnostics": sum(replay_diag.values()),
        "missing_diagnostics": {key: value for key, value in (missing or Counter()).items()},
        "extra_diagnostics": sum((extra or Counter()).values()),
        "stages": stages,
        "package_failed": package_failed,
        "build_exit_code": result.get("build_exit_code"),
        "failed_stages": stage_events or failed_stages,
        "replay_sha256": digest_file(replay_log),
        "reference_sha256": digest_file(reference, decompress=reference.suffix == ".gz"),
    })

    if not package_failed:
        reasons.append("重放没有在包构建阶段失败（基线不会失败）")
    if not ref_diag:
        reasons.append("官方诊断为空，不能以空集合匹配判定复现成功")
    if int(validator_exit) in (0, 124, 137, 143) or result.get("timed_out"):
        reasons.append("validator 成功或被超时/信号终止，不是完整的预期失败")
    if missing:
        reasons.append(f"官方日志里有 {sum(missing.values())} 条失败诊断在重放中缺失")
    if case_id == DQLITE and not verdict["dqlite_failure_sites"]["matched"]:
        reasons.append("dqlite 断言未发生在官方的 Munit 子测试及参数组合")
    if case_id == ZIM_TOOLS and not verdict["zim_tools_failure_signature"]["matched"]:
        reasons.append("zimcheck 未以 MALLOC_PERTURB_=159 在 zimfilechecks.test_metadata 中触发 SIGSEGV")
    if case_id == LUA_LUV and not verdict["thread_priority_failure_chain"]["matched"]:
        reasons.append("线程优先级测试的官方失败顺序未重现")
    if not all(stages.values()):
        missing_stages = [name for name, present in stages.items() if not present]
        reasons.append("重放日志缺少阶段: " + ", ".join(missing_stages))
    if ratio < 0.15:
        reasons.append(f"重放日志只有官方日志的 {ratio:.0%} 行，疑似未完整执行")
    # A historical match is not valid when replay added failures absent from the
    # official log, even for cases without a hand-audited ISA root signature.
    unexpected = {key: value for key, value in replay_diag.items() if key not in ref_diag}
    verdict["unexpected_diagnostics"] = unexpected
    if unexpected:
        reasons.append("出现官方日志以外的失败诊断，需要排查环境干扰")
    if result.get("target_arch") != expected or not host_arch_line:
        reasons.append("构建结果或实际包构建架构与目标不符")
    spec = pilots().get(case_id)
    if spec:
        if replay_lines is None:
            matches = [False] * len(spec["root_patterns"])
            with replay_cleaned.open(encoding="utf-8") as replay:
                for line in replay:
                    for i, pattern in enumerate(spec["root_patterns"]):
                        if not matches[i] and re.search(pattern, line):
                            matches[i] = True
        else:
            matches = root_matches(replay_lines, spec["root_patterns"])
        verdict["root_cause"] = spec["root_cause"]
        verdict["root_signature_matches"] = matches
        if not all(matches):
            reasons.append("缺少试点的架构根因诊断")
    verdict["status"] = "matched" if not reasons else "mismatch"
    verdict["category"] = ("isa_failure_reproduced" if spec else "historical_failure_reproduced") if not reasons else (
        "infrastructure" if not stages["build_started"] or result.get("status") in {"unresolvable", "infrastructure_error"}
        else "timeout" if result.get("timed_out") or int(validator_exit) in (124, 137, 143)
        else "unexpected_success" if result.get("build_exit_code") == 0
        else "diagnostic_mismatch")
    verdict["reasons"] = reasons
    verdict_path.write_text(json.dumps(verdict, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(verdict, indent=2, ensure_ascii=False))
    return 0 if not reasons else 1


if __name__ == "__main__":
    raise SystemExit(main())
