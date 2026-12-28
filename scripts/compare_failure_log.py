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
HISTORICAL_IDLE_CASES = {
    "launchpad-resolute-amd64-arm64-gir2pas-069f38ecdb7b",
    "launchpad-resolute-amd64-arm64-sphde-591617b87ae9",
    "launchpad-noble-arm64-amd64-msolve-931635f4ebc2",
    LIBCRCUTIL,
}
GTK3BINDINGS = "launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa"
HTML_XML_UTILS = "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84"
GRUB2_SIGNED = "launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1"
DQLITE = "launchpad-oracular-arm64-amd64-dqlite-73a783215973"
RECEPTOR = "launchpad-noble-arm64-amd64-receptor-8f326a503236"
FENICS = "launchpad-mantic-arm64-amd64-fenics-dolfinx-d7bc0ff9f8a5"
GLOO_CUDA = "launchpad-mantic-amd64-arm64-gloo-cuda-4c238c853c4d"
GNOME_SHELL = "launchpad-oracular-arm64-amd64-gnome-shell-c7d8316b3552"
INETUTILS = "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d"
EZTRACE = "launchpad-noble-arm64-amd64-eztrace-6704f0f70e95"


def gnome_shell_failure_signature(lines):
    """Require the failing shell test's GLib assertion, not service warnings."""
    failed_tests = set()
    in_close_test = False
    glib_assertion = False
    for raw in lines:
        line = raw.strip()
        if match := re.match(r"\d+/\d+ (.+?)\s+FAIL\b", line):
            failed_tests.add(match[1])
        if line.startswith("test:"):
            in_close_test = (line.split(":", 1)[1].strip()
                             == "gnome-shell:shell / closeWithActiveWindows")
        if (in_close_test and "g_hash_table_iter_next: assertion " in line
                and "ri->version == ri->hash_table->version" in line):
            glib_assertion = True
    return {"failed_tests": sorted(failed_tests),
            "close_test_glib_assertion": glib_assertion}


def inetutils_failure_signature(lines):
    """Keep the actual libls error and the surrounding test coverage."""
    failed_tests = set()
    totals = {}
    sorting_failure = False
    for raw in lines:
        line = raw.strip()
        if match := re.fullmatch(r"FAIL: (\S+)", line):
            failed_tests.add(match[1])
        if match := re.fullmatch(r"# (TOTAL|PASS|SKIP|FAIL|ERROR):\s*(\d+)", line):
            totals[match[1]] = int(match[2])
        if line == 'Failed to disable sorting with "-f".':
            sorting_failure = True
    return {"failed_tests": sorted(failed_tests), "totals": totals,
            "sorting_failure": sorting_failure}


def eztrace_failure_signature(lines):
    """Check the MPICH timeout before the OpenMPI archive-handle failure."""
    text = "\n".join(line.strip() for line in lines)
    openmpi = re.search(r"Test project [^\n]*/build-openmpi\b", text)
    openmpi_log = text[openmpi.start():] if openmpi else ""
    return {
        "mpich_test9_timeout": bool(re.search(
            r"9/21 Test\s+#9: mpi_tests\s+\.\.+\*\*\*Timeout 1500\.", text)),
        "openmpi_invalid_archive": (
            "Invalid archive handle!" in openmpi_log
            and "6 - mpi_tests (Failed)" in openmpi_log),
        "archive_directory_collision": (
            "File does already exist: Could not create archive trace directory!" in text),
    }


def receptor_failure_signature(path):
    """Compare failed Go tests and assertions, excluding passing tests' network logs."""
    failed_tests = Counter()
    failed_packages = Counter()
    assertions = Counter()
    for raw in clean_lines(path):
        line = raw.strip()
        if test := re.match(r"--- FAIL: (\S+) \([^)]*\)$", line):
            failed_tests[test[1]] += 1
        if package := re.match(r"FAIL\s+(github\.com/ansible/receptor/\S+)(?:\s|$)", line):
            failed_packages[package[1]] += 1
        if line.startswith("ping_test.go:") and "Expected " in line:
            assertions[normalize(line)] += 1
    return {"failed_tests": failed_tests, "failed_packages": failed_packages,
            "ping_assertions": assertions}


def canonicalize_gloo_nvcc_path(diagnostics):
    """Omit only nvcc's verbose PATH field inside the compiler-ID error."""
    normalized = Counter()
    for diagnostic, count in diagnostics.items():
        if (diagnostic.startswith("CMake Error at ")
                and "CMakeDetermineCompilerId.cmake" in diagnostic
                and "CMakeCUDACompilerId.cu" in diagnostic):
            diagnostic = re.sub(r"(?<=#\$ )PATH=\S+", "PATH=<environment>", diagnostic)
        normalized[diagnostic] += count
    return normalized


def fenics_doxygen_signature(lines):
    """Identify the Doxygen error and the package rule that actually fails."""
    graph = "classdolfinx_1_1io_1_1FidesWriter__inherit__graph.pdf"
    return (
        any("error: Failed to extract bounding box from generated diagram file " in line
            and graph in line for line in lines)
        and any("(warning treated as error, aborting now)" in line for line in lines)
        and any(re.search(
            r"make\[1\]: \*\*\* \[debian/rules:168: override_dh_auto_install-indep\] Error 1(?:\s|$)",
            line) for line in lines)
    )


def fenics_unexpected_termination(lines):
    """Keep a local C++ abort separate from the Doxygen warning."""
    return {
        "uncaught_exception": any("terminate called after throwing an instance of" in line
                                  for line in lines),
        "bad_alloc": any("std::bad_alloc" in line for line in lines),
        "core_dump": any("Aborted (core dumped)" in line for line in lines),
    }


def fenics_primary_diagnostics(diagnostics):
    """Keep unrelated failures while removing known setup and cleanup noise."""
    ignored = {
        "update-alternatives: error: no alternatives for petsc",
        "update-alternatives: error: no alternatives for slepc",
        "semop(1): encountered an error: Invalid argument",
        "semop(2): encountered an error: Invalid argument",
        "semop(1): encountered an error: Identifier removed",
    }
    result = Counter()
    for message, count in diagnostics.items():
        if message in ignored:
            continue
        if ("error: Failed to extract bounding box from generated diagram file " in message
                and "classdolfinx_1_1io_1_1FidesWriter__inherit__graph.pdf" in message):
            continue
        result[message] += count
    result["fenics exact FidesWriter Doxygen PDF bounding-box failure"] = 1
    return result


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
    """Identify the observed outcomes of the parallel cexport build race.

    The Makefile's .c.e suffix rule recursively invokes ``make cexport`` from
    multiple jobs.  They compile the same cexport.o and link the same cexport
    concurrently.  Besides LTO record corruption this can leave the binary
    still open for writing when the next recipe line tries to execute it.
    """
    concurrent_links = sum(" -o cexport cexport.o " in line and "-flto" in line for line in lines)
    resolution_corruption = (
        any("lto1: internal compiler error: resolution sub id " in line and
            " not in object file" in line for line in lines)
        and any("lto-wrapper: fatal error:" in line for line in lines)
    )
    debug_info_corruption = (
        any(".debug_info" in line and "undefined reference to `cexport.c." in line
            for line in lines)
        and any("collect2: error: ld returned 1 exit status" in line for line in lines)
    )
    # The two concurrent linkers are still writing cexport when make executes
    # it for the next suffix-rule step.  This is a third manifestation of the
    # same missing serialization between the recursive ``make cexport`` jobs,
    # not the official LTO diagnostic chain.
    text_file_busy = any("./cexport: Text file busy" in line for line in lines)
    matched = concurrent_links >= 2 and (resolution_corruption or debug_info_corruption
                                          or text_file_busy)
    return {
        "matched": matched,
        "concurrent_cexport_links": concurrent_links,
        "outcome": (None if not matched else
                    "lto_resolution_corruption" if resolution_corruption else
                    "lto_debug_info_corruption" if debug_info_corruption else
                    "cexport_text_file_busy" if text_file_busy else None),
    }


def html_lto_same_failure(historical, actual):
    """A shared race is insufficient when the observed failure differs."""
    return (historical["matched"] and actual["matched"]
            and historical["outcome"] == actual["outcome"])


def grub2_signed_cmp_signature(lines):
    """Recognize the signed-binary mismatch that the generic extractor misses."""
    command = "cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi"
    mismatch = re.compile(
        r"^current/grubx64\.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64\.efi "
        r"differ: (?:byte|char) 162, line 2$"
    )
    return {
        "matched": (
            any(line.strip() == command for line in lines)
            and any(mismatch.fullmatch(line.strip()) for line in lines)
            and any(line.strip() == "make[1]: *** [Makefile:27: check] Error 1" for line in lines)
            and any(line.strip() == "dh_auto_test: error: make -j1 check returned exit code 2"
                    for line in lines)
        ),
        "mismatch_line": next((line.strip() for line in lines if mismatch.fullmatch(line.strip())), None),
    }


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
    expected_arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(target_arch)
    match = (limit is not None and len(official_tail) == 3 and same_position and
             result.get("status") == "timeout" and result.get("timed_out") is True and
             type(duration) is int and duration >= limit and expected_arch is not None and
             any(f"dpkg-buildpackage: info: host architecture {expected_arch}" in line
                 for line in replay_lines) and
             int(validator_exit) not in (0, 124, 137, 143))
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
    if case_id == GLOO_CUDA:
        ref_diag = canonicalize_gloo_nvcc_path(ref_diag)
        replay_diag = canonicalize_gloo_nvcc_path(replay_diag)
        verdict["diagnostic_normalization"] = "nvcc verbose PATH omitted from CUDA compiler-ID error"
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
            "matched": html_lto_same_failure(historical_race, actual_race),
            "historical": historical_race,
            "actual": actual_race,
        }
        if verdict["concurrent_lto_race"]["matched"]:
            # Resolution IDs vary between builds. Normalize only after the
            # concrete compiler failure mode has been verified on both sides.
            ref_diag = Counter(["concurrent cexport " + historical_race["outcome"]])
            replay_diag = Counter(["concurrent cexport " + actual_race["outcome"]])
            verdict["diagnostic_scope"] = "same_concurrent_cexport_failure_outcome"
    if case_id == GRUB2_SIGNED:
        historical_cmp = grub2_signed_cmp_signature(ref_lines or [])
        actual_cmp = grub2_signed_cmp_signature(replay_lines or [])
        verdict["grub2_signed_cmp_signature"] = {
            "matched": historical_cmp["matched"] and actual_cmp["matched"],
            "historical": historical_cmp,
            "actual": actual_cmp,
        }
        if verdict["grub2_signed_cmp_signature"]["matched"]:
            # GNU coreutils says "byte", while the frozen replay's cmp says
            # "char"; both report the same offset.  The generic diagnostic
            # regexes do not classify the cmp line as a failure at all, so
            # record the concrete cmp mismatch token for the generic checks.
            reference_cmp = Counter([
                "grub2-signed cmp mismatch: grubx64.efi differs from installed "
                "grub-efi-amd64-bin at byte 162, line 2"
            ])
            ref_diag = reference_cmp
            replay_diag = reference_cmp
            verdict["diagnostic_scope"] = "same_grub2_signed_cmp_mismatch_byte_162_line_2"
    if case_id == RECEPTOR:
        historical_failure = receptor_failure_signature(reference)
        replay_failure = receptor_failure_signature(replay_log)
        signature_matched = (
            historical_failure == replay_failure
            and historical_failure["failed_tests"].get("TestCreatePing") == 1
            and bool(historical_failure["failed_packages"])
            and bool(historical_failure["ping_assertions"])
        )
        verdict["receptor_failure_signature"] = {
            "matched": signature_matched,
            "historical": {key: dict(value) for key, value in historical_failure.items()},
            "replay": {key: dict(value) for key, value in replay_failure.items()},
        }
        if signature_matched:
            verdict["historical_full_diagnostics"] = dict(ref_diag)
            verdict["replay_full_diagnostics"] = dict(replay_diag)
            ref_diag = replay_diag = Counter(["receptor exact failed Go tests and ping assertions"])
            verdict["diagnostic_scope"] = "exact_failed_go_tests_packages_and_TestCreatePing_assertions"
    if case_id == FENICS:
        historical_root = fenics_doxygen_signature(ref_lines or [])
        replay_root = fenics_doxygen_signature(replay_lines or [])
        verdict["fenics_doxygen_signature"] = {
            "matched": historical_root and replay_root,
            "historical": historical_root,
            "replay": replay_root,
        }
        verdict["fenics_extra_termination"] = {
            "historical": fenics_unexpected_termination(ref_lines or []),
            "replay": fenics_unexpected_termination(replay_lines or []),
        }
        if historical_root and replay_root:
            verdict["historical_full_diagnostics"] = dict(ref_diag)
            verdict["replay_full_diagnostics"] = dict(replay_diag)
            ref_diag = fenics_primary_diagnostics(ref_diag)
            replay_diag = fenics_primary_diagnostics(replay_diag)
            verdict["diagnostic_scope"] = "same_Doxygen_PDF_and_override_dh_auto_install-indep_failure"
    if case_id == GNOME_SHELL:
        historical_shell = gnome_shell_failure_signature(ref_lines or [])
        replay_shell = gnome_shell_failure_signature(replay_lines or [])
        shell_matched = (
            historical_shell == replay_shell
            and historical_shell["failed_tests"] == ["gnome-shell:shell / closeWithActiveWindows"]
            and historical_shell["close_test_glib_assertion"]
        )
        verdict["gnome_shell_failure_signature"] = {
            "historical": historical_shell, "replay": replay_shell,
            "matched": shell_matched,
        }
        if shell_matched:
            verdict["historical_full_diagnostics"] = dict(ref_diag)
            verdict["replay_full_diagnostics"] = dict(replay_diag)
            ref_diag = replay_diag = Counter(["closeWithActiveWindows GLib iterator assertion"])
            verdict["diagnostic_scope"] = "same_failed_shell_test_and_GLib_iterator_assertion"
    if case_id == INETUTILS:
        historical_tests = inetutils_failure_signature(ref_lines or [])
        replay_tests = inetutils_failure_signature(replay_lines or [])
        verdict["inetutils_failure_signature"] = {
            "historical": historical_tests, "replay": replay_tests,
            "matched": (historical_tests == replay_tests
                        and historical_tests["failed_tests"] == ["libls.sh"]
                        and historical_tests["sorting_failure"]),
        }
    if case_id == EZTRACE:
        historical_trace = eztrace_failure_signature(ref_lines or [])
        replay_trace = eztrace_failure_signature(replay_lines or [])
        verdict["eztrace_failure_signature"] = {
            "historical": historical_trace,
            "replay": replay_trace,
            "matched": (
                historical_trace == replay_trace
                and historical_trace["mpich_test9_timeout"]
                and historical_trace["openmpi_invalid_archive"]
                and not historical_trace["archive_directory_collision"]),
        }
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
    if (case_id == HTML_XML_UTILS and historical_race["matched"] and actual_race["matched"]
            and not verdict["concurrent_lto_race"]["matched"]):
        reasons.append("cexport 并发发生了，但具体编译失败与官方不同")
    if case_id == DQLITE and not verdict["dqlite_failure_sites"]["matched"]:
        reasons.append("dqlite 断言未发生在官方的 Munit 子测试及参数组合")
    if case_id == GNOME_SHELL and not verdict["gnome_shell_failure_signature"]["matched"]:
        reasons.append("GNOME Shell 失败测试或 GLib 迭代器断言与官方不同")
    if case_id == INETUTILS and not verdict["inetutils_failure_signature"]["matched"]:
        reasons.append("inetutils 失败测试、-f 排序错误或测试覆盖与官方不同")
    if (case_id == FENICS and verdict["fenics_extra_termination"]["historical"]
            != verdict["fenics_extra_termination"]["replay"]):
        reasons.append("fenics 重放多出官方没有的 C++ 未捕获异常或进程中止")
    if case_id == EZTRACE and not verdict["eztrace_failure_signature"]["matched"]:
        reasons.append("eztrace 的 MPICH 超时或 OpenMPI 归档句柄故障链与官方不同")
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
