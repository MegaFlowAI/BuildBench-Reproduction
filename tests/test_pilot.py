import contextlib
import gzip
import io
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_failure_log as compare
import check_baseline
import collect_evidence
import pilot
import prepare_frozen_runtime
import run_baseline


class VerdictTests(unittest.TestCase):
    """Synthetic unit fixtures are deliberately separate from observed run evidence."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cid = "launchpad-questing-amd64-arm64-golf-baef926efdc3"
        self.case = self.root / "case"
        self.case.mkdir()
        (self.case / "case.json").write_text(json.dumps({"case_id": self.cid, "platform": {"target_arch": "aarch64"}}))
        self.out = self.root / "output"
        self.out.mkdir()
        self.ref = self.root / "reference.log"
        self.diagnostic = "cc1: error: '-fcf-protection=full' is not supported for this target"
        self.ref.write_text(self.diagnostic + "\n", encoding="utf-8")
        self.lines = ["Using BUILD_ROOT=/tmp/root", "installing gcc...", "dpkg-source: info: extracting golf",
                      "dpkg-buildpackage: info: source package golf", "dpkg-buildpackage: info: host architecture arm64",
                      self.diagnostic, "dpkg-buildpackage: error: debian/rules binary-arch subprocess returned exit status 2",
                      '[build-case] [event] {"event":"stage","stage":"package_build","state":"failed"}']
        self.result = {"status": "failed", "build_exit_code": 1, "target_arch": "aarch64", "timed_out": False}

    def run_verdict(self, code=1):
        (self.out / "build.log").write_text("\n".join("[ 1s] " + line for line in self.lines) + "\n", encoding="utf-8")
        (self.out / "build-result.json").write_text(json.dumps(self.result), encoding="utf-8")
        dest = self.root / "verdict.json"
        with patch.object(sys, "argv", ["compare", str(self.case), str(self.ref), str(self.out), str(code), str(dest)]), contextlib.redirect_stdout(io.StringIO()):
            compare.main()
        return json.loads(dest.read_text(encoding="utf-8"))

    def test_architecture_failure_matches(self):
        self.assertEqual(self.run_verdict()["category"], "isa_failure_reproduced")

    def test_infrastructure_is_not_package_failure(self):
        self.lines = ["Using BUILD_ROOT=/tmp/root", "installing gcc...", "----- building golf",
                      "dpkg: error while loading shared libraries: libmd.so.0", 'failed "build golf"',
                      '[build-case] [event] {"event":"stage","stage":"build_setup","state":"failed"}']
        r = self.run_verdict()
        self.assertFalse(r["package_failed"])
        self.assertEqual(r["category"], "infrastructure")

    def test_extra_failure_rejected(self):
        self.lines.append("other.c:2: fatal error: missing_environment.h: No such file or directory")
        self.assertEqual(self.run_verdict()["category"], "diagnostic_mismatch")

    def test_inetutils_requires_the_original_libls_assertion(self):
        case_id = "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d"
        (self.case / "case.json").write_text(json.dumps({
            "case_id": case_id, "platform": {"target_arch": "x86_64"}}))
        assertion = 'Failed to disable sorting with "-f".'
        self.ref.write_text(
            f'FAIL: libls.sh\n+ echo {assertion}\n{assertion}\nFAIL libls.sh (exit status: 1)\n',
            encoding="utf-8",
        )
        self.result["target_arch"] = "x86_64"
        self.lines = ["Using BUILD_ROOT=/tmp/root", "installing gcc...",
                      "dpkg-source: info: extracting inetutils",
                      "dpkg-buildpackage: info: source package inetutils",
                      "dpkg-buildpackage: info: host architecture amd64",
                      "FAIL: libls.sh", 'Failed to reverse sorting with "-r".',
                      "FAIL libls.sh (exit status: 1)",
                      "dpkg-buildpackage: error: debian/rules binary subprocess returned exit status 2"]
        with self.subTest("different libls assertion"):
            verdict = self.run_verdict()
            self.assertEqual(verdict["missing_diagnostics"], {assertion: 1})
            self.assertEqual(verdict["unexpected_diagnostics"], {'Failed to reverse sorting with "-r".': 1})
        self.lines[6] = assertion
        with self.subTest("historical libls assertion"):
            self.assertEqual(self.run_verdict()["category"], "historical_failure_reproduced")

    def test_gnome_shell_preserves_the_named_meson_failure_and_glib_assertion(self):
        case_id = "launchpad-oracular-arm64-amd64-gnome-shell-c7d8316b3552"
        log = self.root / "gnome-shell.log"
        log.write_text(
            "13/15 gnome-shell:shell / closeWithActiveWindows FAIL 7.16s exit status 1\n"
            "(gnome-shell:19523): GLib-CRITICAL **: 09:51:08.774: "
            "g_hash_table_iter_next: assertion 'ri->version == ri->hash_table->version' failed\n"
            "Ok:                 1\n"
            "Fail:               0\n",
            encoding="utf-8",
        )
        self.assertEqual(check_baseline.fingerprints(log, None, case_id=case_id), {
            "gnome-shell:shell / closeWithActiveWindows FAIL exit status 1": 1,
            "GLib-CRITICAL: g_hash_table_iter_next: assertion 'ri->version == ri->hash_table->version' failed": 1,
        })

    def test_zim_tools_requires_the_recorded_allocator_fault_in_metadata_test(self):
        official = [
            "4/4 zimcheck-test FAIL 0.20s killed by signal 11 SIGSEGV",
            "test:         zimcheck-test",
            "result:       killed by signal 11 SIGSEGV",
            "command: MALLOC_PERTURB_=159 /build/test/zimcheck-test",
            "[ RUN      ] zimfilechecks.test_metadata",
            "[INFO] Checking metadata...",
        ]
        self.assertTrue(compare.zim_tools_failure_signature(official)["matched"])
        wrong_test = official.copy()
        wrong_test[4] = "[ RUN      ] zimfilechecks.test_checksum"
        self.assertFalse(compare.zim_tools_failure_signature(wrong_test)["matched"])
        wrong_perturb = official.copy()
        wrong_perturb[3] = "command: MALLOC_PERTURB_=158 /build/test/zimcheck-test"
        self.assertFalse(compare.zim_tools_failure_signature(wrong_perturb)["matched"])
        success = official.copy()
        success[2] = "result: exit status 0"
        self.assertFalse(compare.zim_tools_failure_signature(success)["matched"])
        for bad in (official + ["[       OK ] zimfilechecks.test_metadata (1 ms)"],
                    official + ["[ RUN      ] zimfilechecks.test_favicon"],
                    official[:3] + ["test: tools-test"] + official[3:]):
            self.assertFalse(compare.zim_tools_failure_signature(bad)["matched"])

    def test_v2ray_socket_errors_are_not_interchangeable(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "build.log"
            def extract(port, cause):
                log.write_text("=== RUN   TestCommanderStats\n"
                               f"    command_test.go:457: write tcp 127.0.0.1:{port}: write: {cause}\n"
                               "--- FAIL: TestCommanderStats (6.94s)\n")
                return compare.v2ray_failure_sites(log)
            official = extract(54790, "broken pipe")
            self.assertEqual(official, extract(60938, "broken pipe"))
            self.assertNotEqual(official, extract(60938, "connection reset by peer"))

    def test_dqlite_same_assertion_in_wrong_subtest_is_rejected(self):
        self.cid = compare.DQLITE
        (self.case / "case.json").write_text(json.dumps({
            "case_id": self.cid, "platform": {"target_arch": "x86_64"}}))
        assertion = "Error: test/lib/server.c:66: assertion failed: rv == 0 (1 == 0)"
        self.ref.write_text("\n".join([
            "FAIL: integration-test", "cluster/restart",
            "num_records=993, disk_mode=0 [ ERROR ]", assertion,
        ]) + "\n", encoding="utf-8")
        self.lines = ["Using BUILD_ROOT=/tmp/root", "installing gcc...",
                      "dpkg-source: info: extracting dqlite",
                      "dpkg-buildpackage: info: source package dqlite",
                      "dpkg-buildpackage: info: host architecture amd64",
                      "FAIL: integration-test", "client/execSql",
                      "disk_mode=0 [ ERROR ]", assertion,
                      "dpkg-buildpackage: error: debian/rules binary subprocess returned exit status 2",
                      '[build-case] [event] {"event":"stage","stage":"package_build","state":"failed"}']
        verdict = self.run_verdict()
        self.assertEqual(verdict["status"], "mismatch")
        self.assertFalse(verdict["dqlite_failure_sites"]["matched"])
        self.assertEqual(verdict["dqlite_failure_sites"]["historical"][0]["test"],
                         "cluster/restart")
        self.assertEqual(verdict["dqlite_failure_sites"]["replay"][0]["test"],
                         "client/execSql")

    def test_missing_architecture_error_rejected(self):
        self.lines.remove(self.diagnostic)
        self.assertEqual(self.run_verdict()["status"], "mismatch")

    def test_wrong_target_rejected(self):
        self.result["target_arch"] = "x86_64"
        self.assertEqual(self.run_verdict()["status"], "mismatch")

    def test_timeout_rejected_despite_matching_error(self):
        self.result["timed_out"] = True
        self.assertEqual(self.run_verdict(124)["category"], "timeout")

    def test_success_rejected_despite_error_text(self):
        self.result.update(status="succeeded", build_exit_code=0)
        self.assertEqual(self.run_verdict(0)["category"], "unexpected_success")

    def test_empty_reference_rejected(self):
        self.ref.write_text("no diagnostic\n")
        self.assertEqual(self.run_verdict()["status"], "mismatch")

    def test_gzip_reference(self):
        raw = self.ref.read_bytes()
        self.ref = self.ref.with_suffix(".log.gz")
        self.ref.write_bytes(gzip.compress(raw))
        self.assertEqual(self.run_verdict()["category"], "isa_failure_reproduced")

    def test_compiler_source_excerpt_is_not_diagnostic(self):
        source = self.root / "excerpt.log"
        source.write_text('5955 | asprintf(&message, "RXTX Error: Unable");\nRawImp.c:131:12: error: implicit declaration of function ioperm\n')
        signatures = check_baseline.fingerprints(source, None)
        self.assertEqual(len(signatures), 1)
        self.assertIn("RawImp.c:131:12", next(iter(signatures)))

    def test_cmake_multiline_error_is_preserved(self):
        self.cid = "launchpad-noble-amd64-arm64-ectrans-50e45e72102d"
        (self.case / "case.json").write_text(json.dumps({"case_id": self.cid, "platform": {"target_arch": "aarch64"}}))
        diagnostic = 'CMake Error in src/trans/CMakeLists.txt:\n  Imported target "fiat" includes non-existent path\n    "/missing/fiat"'
        self.ref.write_text(diagnostic + "\n", encoding="utf-8")
        self.lines = [*self.lines[:5], *diagnostic.splitlines(), *self.lines[6:]]
        verdict = self.run_verdict()
        self.assertGreater(verdict["reference_diagnostics"], 0)
        self.assertEqual(verdict["category"], "historical_failure_reproduced")

    def test_obs_timing_and_merged_usr_linker_path(self):
        case_id = "launchpad-plucky-amd64-arm64-gcc-15-cross-26cf66d777b8"
        _, pattern = check_baseline.TERMINAL_DIAGNOSTICS[case_id]
        self.ref.write_text("/usr/bin/ld: final link failed: bad value\n")
        replay = self.root / "replay.log"
        replay.write_text("[ 1557s] /bin/ld: final link failed: bad value\n")
        self.assertEqual(check_baseline.terminal_signature(self.ref, pattern),
                         check_baseline.terminal_signature(replay, pattern))
        self.assertEqual(
            check_baseline.normalize("error: command '/usr/bin/x86_64-linux-gnu-gcc' failed with exit code 1"),
            check_baseline.normalize("error: command '/bin/x86_64-linux-gnu-gcc' failed with exit code 1"),
        )

    def test_libunwind_parallel_link_output_preserves_collect2_diagnostics(self):
        case_id = "launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91"
        diagnostic = "collect2: error: ld returned 1 exit status"
        other_error = "/bin/ld: error: cannot open linker script"
        self.ref.write_text(f"{diagnostic}\n/bin/ld: {diagnostic}\n{other_error}\n", encoding="utf-8")

        self.assertEqual(check_baseline.fingerprints(self.ref, None, case_id=case_id),
                         {diagnostic: 2, other_error: 1})

    def test_lua_luv_dynamic_frontends_share_the_same_sigsegv_signature(self):
        cid = "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8"
        official = self.root / "lua-luv-official.log"
        replay = self.root / "lua-luv-replay.log"
        prefix = "ok 98 thread - getaffinity, setaffinity\nSegmentation fault (core dumped)\n"
        official.write_text(
            prefix + "make[2]: *** [/usr/share/dh-lua/make/dh-lua.Makefile.single:343: "
            "test-app-dynamic-real] Error 139\n",
            encoding="utf-8",
        )
        replay.write_text(
            prefix + "make[2]: *** [/usr/share/dh-lua/make/dh-lua.Makefile.single:317: "
            "test-lua-dynamic-real] Error 139\n",
            encoding="utf-8",
        )
        expected = check_baseline.fingerprints(official, None, case_id=cid)
        actual = check_baseline.fingerprints(replay, None, case_id=cid)
        self.assertEqual(expected, actual)
        self.assertIn("lua-luv dynamic frontend failed with Error 139", actual)

    def test_lua_luv_parallel_progress_does_not_change_failing_chain(self):
        ordered = [
            "ok 98 thread - getaffinity, setaffinity",
            "default priority\t0",
            "Segmentation fault (core dumped)",
            "make[2]: *** [/usr/share/dh-lua/make/dh-lua.Makefile.single:317: test-lua-dynamic-real] Error 139",
        ]
        self.assertTrue(compare.lua_luv_failure_chain(ordered))
        self.assertTrue(compare.lua_luv_failure_chain(
            [ordered[0], "Uncaught Error: Error: thread arg not support type 'table' at 1", *ordered]
        ))
        self.assertFalse(compare.lua_luv_failure_chain(ordered[:-1]))
        self.assertFalse(compare.lua_luv_failure_chain([ordered[2], ordered[0], ordered[1], ordered[3]]))

    def test_interleaved_configure_error_is_separated(self):
        self.ref.write_text("checking for suffix of object files... configure: error: in `/tmp/build/libgcc':\n")
        self.assertEqual(compare.clean_lines(self.ref), ["configure: error: in `/tmp/build/libgcc':"])

    def test_gtk3bindings_parallel_location_is_normalized(self):
        official = {"42) Error: Compilation raised exception internally": 1,
                    "Fatal: I/O error: File not found": 1}
        replay = {"glib2.pas(12744) Error: Compilation raised exception internally": 1,
                  "Fatal: I/O error: File not found": 1}
        self.assertEqual(compare.canonicalize_gtk3bindings(official),
                         compare.canonicalize_gtk3bindings(replay))

    def test_rocm_cmake_probe_ignores_only_scratch_paths_and_command_aliases(self):
        prefix = "CMake Error at /usr/share/cmake-3.28/Modules/CMakeTestCCompiler.cmake:67 (message): "
        suffix = "cc: error: unrecognized command-line option '-fno-cf-protection'"
        official = prefix + "/usr/bin/cc TryCompile-6EsjEG /usr/bin/gmake cmTC_d26f3 " + suffix
        replay = prefix + "/bin/cc TryCompile-1s5IhG /bin/gmake cmTC_c8561 " + suffix
        self.assertEqual(compare.canonicalize_rocm_compiler_probe({official: 1}),
                         compare.canonicalize_rocm_compiler_probe({replay: 1}))
        unrelated = replay.replace("'-fno-cf-protection'", "'-march=armv9-a'")
        self.assertNotEqual(compare.canonicalize_rocm_compiler_probe({official: 1}),
                            compare.canonicalize_rocm_compiler_probe({unrelated: 1}))

    def test_spirv_lit_order_preserves_failing_test_name(self):
        official = {"FAIL: LLVM_SPIRV :: GroupAndSubgroupInstructions.spvasm (174 of 643)": 1}
        replay = {"FAIL: LLVM_SPIRV :: GroupAndSubgroupInstructions.spvasm (176 of 643)": 1}
        other = {"FAIL: LLVM_SPIRV :: different.spvasm (176 of 643)": 1}
        self.assertEqual(compare.canonicalize_spirv_test_order(official),
                         compare.canonicalize_spirv_test_order(replay))
        self.assertNotEqual(compare.canonicalize_spirv_test_order(official),
                            compare.canonicalize_spirv_test_order(other))

    def test_nginx_scope_requires_exact_root_and_expected_wrapper_errors(self):
        root = {
            "dpkg-deb: error: parsing file 'debian/nginx-core/DEBIAN/control' package 'nginx-core':": 1,
            "'Depends' field, reference to 'libnginx-mod-http-geoip2': version '=': version number does not start with digit": 1,
        }
        official = root | {
            "dh_builddeb.pkgbinarymangler: error: Aborting due to earlier error": 1,
            "dpkg-genbuildinfo: error: cannot fstat file ../nginx-core_1.26.0-1ubuntu1_all.deb: No such file or directory": 1,
        }
        replay = root | {"dh_builddeb: error: Aborting due to earlier error": 1}
        self.assertEqual(compare.nginx_invalid_version_signature(official, replay), root)
        self.assertIsNone(compare.nginx_invalid_version_signature(official,
                          replay | {"unrelated build error": 1}))

    def test_missing_dot_scope_keeps_unrelated_diagnostics(self):
        official = {"error: Problems running dot: exit code=127, command='dot', arguments='a.dot'": 1,
                    "rm: missing operand": 1}
        replay = {"sh: 1: error: Problems running dot: exit code=127, command='dot', arguments='b.dot'": 1,
                  "error: Problems running dot: exit code=127, command='dot', arguments='c.dot'": 1,
                  "rm: missing operand": 1}
        self.assertEqual(compare.canonicalize_missing_dot(official),
                         compare.canonicalize_missing_dot(replay))
        self.assertNotEqual(compare.canonicalize_missing_dot(official),
                            compare.canonicalize_missing_dot(replay | {"new error": 1}))

    def test_gcc9_secure_plt_root_keeps_unrelated_diagnostics(self):
        official = {
            "libtool.m4: error: problem compiling CXX test program": 1,
            "checking for fesetround in -lm... libtool.m4: error: problem compiling CXX test program": 1,
            "cc1plus: error: '-msecure-plt' not supported by your assembler": 1,
            "other error": 1,
        }
        replay = {
            "checking whether build environment is sane... libtool.m4: error: problem compiling CXX test program": 1,
            "checking something else... libtool.m4: error: problem compiling CXX test program": 1,
            "cc1: error: '-msecure-plt' not supported by your assembler": 2,
            "other error": 1,
        }
        self.assertEqual(compare.canonicalize_gcc9_cross(official),
                         compare.canonicalize_gcc9_cross(replay))
        self.assertNotEqual(compare.canonicalize_gcc9_cross(official),
                            compare.canonicalize_gcc9_cross(replay | {"new error": 1}))

    def test_idle_timeout_requires_the_same_last_command(self):
        self.ref.write_text("a\nb\nc\nE: Build killed with signal TERM after 150 minutes of inactivity\n")
        replay = self.root / "replay.log"
        replay.write_text("dpkg-buildpackage: info: host architecture arm64\n[ 100s] a\n[ 100s] b\n[ 100s] c\n")
        result = {"status": "timeout", "timed_out": True, "duration_seconds": 14400,
                  "target_arch": "aarch64", "build_exit_code": -13,
                  "idle_timeout_evidence": {"triggered": True, "seconds_without_output": 9000}}
        verdict = compare.compare_idle_timeout(self.ref, replay, result, 1, {})
        self.assertEqual(verdict["category"], "historical_failure_reproduced")
        self.assertTrue(verdict["timeout_policy_differs"])
        replay.write_text(replay.read_text().replace("[ 100s] c", "[ 100s] other"))
        self.assertEqual(compare.compare_idle_timeout(self.ref, replay, result, 1, {})["category"], "timeout")

    def test_idle_timeout_accepts_amd64_architecture(self):
        self.ref.write_text("a\nb\nc\nE: Build killed with signal TERM after 150 minutes of inactivity\n")
        replay = self.root / "replay-amd64.log"
        replay.write_text("dpkg-buildpackage: info: host architecture amd64\na\nb\nc\n")
        result = {"status": "timeout", "timed_out": True, "duration_seconds": 9000,
                  "target_arch": "x86_64", "build_exit_code": -13,
                  "idle_timeout_evidence": {"triggered": True, "seconds_without_output": 9000}}
        verdict = compare.compare_idle_timeout(self.ref, replay, result, 1, {})
        self.assertEqual(verdict["category"], "historical_failure_reproduced")

    def test_idle_timeout_does_not_label_success_as_timeout(self):
        self.ref.write_text("a\nb\nc\nE: Build killed with signal TERM after 150 minutes of inactivity\n")
        replay = self.root / "replay-success.log"
        replay.write_text("dpkg-buildpackage: info: host architecture amd64\na\nb\nc\n")
        result = {"status": "succeeded", "timed_out": False, "duration_seconds": 240,
                  "target_arch": "x86_64", "build_exit_code": 0}
        verdict = compare.compare_idle_timeout(self.ref, replay, result, 0, {})
        self.assertEqual(verdict["category"], "unexpected_success")

    def test_only_expired_unpatched_quota_host_is_rejected(self):
        check = collect_evidence.check_counter_window
        env = {"BUILD_SIDE": "target", "RUNTIME_PROFILE": "native-750m"}
        expired = {"counter": 1000 << 32}
        self.assertEqual(check(compare.LIBCRCUTIL, expired, env)["tsc_high"], 1000)
        for reading in (None, {"unavailable": "no clock"}, {"counter": (1000 << 32) - 1}):
            self.assertIsNone(check(compare.LIBCRCUTIL, reading, env))
        for change in ({"PATCH_PR": "5"}, {"BUILD_SIDE": "source"}, {"RUNTIME_PROFILE": "auto"}):
            self.assertIsNone(check(compare.LIBCRCUTIL, expired, {**env, **change}))
        self.assertIsNone(check(self.cid, expired, env))

    def test_libcrcutil_idle_matches_progress_not_machine_benchmark_values(self):
        header = ", MemSpeed, Byte, ByteUnrolled, ByteWord, Word, Blockword, Multiword,, BestTime, BestMethod"
        self.ref.write_text(header + "\n4, 3.060, 5.819\n8, 1.325, 2.273\n16, 0.711, 1.200\n"
                            "E: Build killed with signal TERM after 150 minutes of inactivity\n")
        replay = self.root / "libcrcutil-replay.log"
        replay.write_text("dpkg-buildpackage: info: host architecture amd64\n" + header +
                          "\n4, 2.826, 5.048\n8, 1.333, 2.223\n16, 0.672, 1.933\n")
        result = {"status": "timeout", "timed_out": True, "duration_seconds": 14400,
                  "target_arch": "x86_64", "build_exit_code": -13,
                  "idle_timeout_evidence": {"triggered": True, "seconds_without_output": 9000}}
        verdict = compare.compare_idle_timeout(self.ref, replay, result, 1, {}, case_id=compare.LIBCRCUTIL)
        self.assertEqual(verdict["category"], "historical_failure_reproduced")
        self.assertEqual(verdict["benchmark_progress"], {"official": (4, 8, 16),
                                                          "replay": (4, 8, 16)})
        replay.write_text(replay.read_text().replace("16, 0.672", "32, 0.672"))
        self.assertEqual(compare.compare_idle_timeout(self.ref, replay, result, 1, {},
                                                       case_id=compare.LIBCRCUTIL)["category"], "timeout")

    def test_idle_timeout_requires_monitor_evidence(self):
        self.ref.write_text("a\nb\nc\nE: Build killed with signal TERM after 150 minutes of inactivity\n")
        replay = self.root / "replay.log"
        replay.write_text("dpkg-buildpackage: info: host architecture amd64\na\nb\nc\n")
        result = {"status": "timeout", "timed_out": True, "duration_seconds": 9000,
                  "target_arch": "x86_64", "build_exit_code": -13}
        verdict = compare.compare_idle_timeout(self.ref, replay, result, 1, {})
        self.assertEqual(verdict["status"], "mismatch")

    def test_pyppmd_historical_idle_timeout_matches(self):
        self.cid = "launchpad-oracular-arm64-amd64-python-pyppmd-2779251761a8"
        (self.case / "case.json").write_text(json.dumps({
            "case_id": self.cid, "platform": {"target_arch": "x86_64"}}), encoding="utf-8")
        self.ref.write_text("\n".join([
            "PASS: test_a", "PASS: test_b", "PASS: test_c",
            "E: Build killed with signal TERM after 150 minutes of inactivity",
        ]) + "\n", encoding="utf-8")
        self.lines = [
            "dpkg-buildpackage: info: host architecture amd64",
            "PASS: test_a", "PASS: test_b", "PASS: test_c",
            '[build-case] [event] {"event":"stage","stage":"timeout","state":"failed"}',
        ]
        self.result = {
            "status": "timeout", "build_exit_code": -13, "target_arch": "x86_64",
            "timed_out": True, "duration_seconds": 9000,
            "idle_timeout_evidence": {"triggered": True, "seconds_without_output": 9000},
        }
        verdict = self.run_verdict()
        self.assertEqual(verdict["category"], "historical_failure_reproduced")
        self.result = {"status": "succeeded", "build_exit_code": 0,
                       "target_arch": "x86_64", "timed_out": False,
                       "duration_seconds": 9001}
        verdict = self.run_verdict(code=0)
        self.assertEqual(verdict["category"], "unexpected_success")


class InputTests(unittest.TestCase):
    def test_selector_accepts_a_catalogued_profile_for_one_case_only(self):
        cowsql = "launchpad-noble-arm64-amd64-cowsql-cfbcbf2fa889"
        command = [
            sys.executable, str(pilot.ROOT / "scripts/select_cases.py"),
            cowsql, "auto", "fd-96",
        ]
        valid = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertEqual(len(json.loads(valid.stdout)["include"]), 1)

        command[command.index(cowsql)] = "all-200"
        invalid = subprocess.run(command, capture_output=True, text=True)
        self.assertNotEqual(invalid.returncode, 0)

    def test_zim_tools_pins_official_malloc_perturbation(self):
        cid = "launchpad-noble-arm64-amd64-zim-tools-435516320f16"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            config = next((runtime / "config").glob("*buildconfig")).read_text(encoding="utf-8")
            self.assertNotIn("MALLOC_PERTURB_", config)
            self.assertNotIn("MALLOC_PERTURB_", pilot.read_json(settings)["reproduction_conditions"].get("vars", {}))
            helper = (runtime / "input/buildbench-meson.py").read_text()
            import random
            seed = int(helper.split("random.seed(")[1].split(")")[0])
            rng = random.Random(seed)
            values = [rng.randint(1, 255) for _ in range(4)]
            self.assertEqual(values[-1], 159)
            self.assertEqual(len(set(values)), 4)
            target = pilot.read_json(settings)
            launcher = (runtime / "input/buildbench-runtime").read_bytes()
            self.assertIn(b"ulimit -S -s 8192\n", launcher)
            self.assertIn("8192 KiB", target["runtime_environment_perturbation"])
            native = root / "native"
            (native / "input").mkdir(parents=True)
            shutil.copytree(original / "config", native / "config")
            prepare_frozen_runtime.prepare(case, native, settings, side="source")
            self.assertEqual(pilot.read_json(settings), target)
            self.assertEqual((native / "input/buildbench-runtime").read_bytes(), launcher)
            self.assertEqual((native / "input/buildbench-meson.py").read_text(), helper)

    def test_runner_default_preserves_architecture_and_allows_explicit_comparison(self):
        xsimd = "launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889"
        inetutils = "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d"
        libinsane = "launchpad-focal-arm64-amd64-libinsane-d2cacbf5f310"
        pyfftw = "launchpad-focal-arm64-amd64-pyfftw-f9b533c96808"
        for selection, version, expected in (
            ("all-200", "auto", {
                xsimd: "ubuntu-22.04-arm", inetutils: "ubuntu-24.04",
                libinsane: "ubuntu-22.04", pyfftw: "ubuntu-22.04",
            }),
            (f"{xsimd},{inetutils}", "24.04", {xsimd: "ubuntu-24.04-arm", inetutils: "ubuntu-24.04"}),
            (f"{xsimd},{inetutils}", "22.04", {xsimd: "ubuntu-22.04-arm", inetutils: "ubuntu-22.04"}),
        ):
            with self.subTest(selection=selection, version=version):
                matrix = json.loads(subprocess.check_output([
                    sys.executable, str(pilot.ROOT / "scripts/select_cases.py"), selection, version,
                ]))["include"]
                runners = {row["case"]: row["runner"] for row in matrix}
                self.assertEqual({case: runners[case] for case in expected}, expected)
                if selection == "all-200":
                    self.assertEqual(len(runners), 200)

    def test_focal_race_cases_allow_more_independent_attempts(self):
        for cid in (
            "launchpad-focal-arm64-amd64-libinsane-d2cacbf5f310",
            "launchpad-focal-arm64-amd64-pyfftw-f9b533c96808",
        ):
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                original = pilot.case_path(cid)
                case, runtime = root / "case", root / "runtime"
                (case / "logs").mkdir(parents=True)
                (runtime / "input").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz")
                )
                shutil.copyfile(original / "manifest.json", case / "manifest.json")
                shutil.copytree(original / "config", runtime / "config")
                settings = root / "settings.json"
                with patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                    prepare_frozen_runtime.prepare(case, runtime, settings)
                conditions = pilot.read_json(settings)["reproduction_conditions"]
                self.assertEqual(conditions["attempts"], 20)
                if cid.endswith("libinsane-d2cacbf5f310"):
                    self.assertEqual(conditions["cpus"], 1)

    def test_auto_replays_same_resources_and_test_schedule_on_native_source(self):
        for cid in (prepare_frozen_runtime.MSOLVE, prepare_frozen_runtime.LIBINSANE,
                    prepare_frozen_runtime.PYFFTW):
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                original = pilot.case_path(cid)
                (root / "logs").mkdir()
                (root / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz"))
                shutil.copyfile(original / "manifest.json", root / "manifest.json")
                profiles = []
                for side in ("target", "source"):
                    run = root / side
                    (run / "input").mkdir(parents=True)
                    shutil.copytree(original / "config", run / "config")
                    prepare_frozen_runtime.prepare(root, run, run / "settings.json", "auto", side)
                    profiles.append((pilot.read_json(run / "settings.json"),
                                     next((run / "config").glob("*buildconfig")).read_bytes(),
                                     {p.name: p.read_bytes() for p in (run / "input").iterdir()}))
                self.assertEqual(*profiles)
                if cid == prepare_frozen_runtime.MSOLVE:
                    self.assertIn("buildbench-msolve.mk", profiles[1][2])
                    self.assertIn("buildbench-msolve-seed.c", profiles[1][2])

    def test_qtpim_deterministically_recreates_its_recorded_timeout(self):
        cid = prepare_frozen_runtime.QTPIM
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copyfile(original / "case.json", case / "case.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            with patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                prepare_frozen_runtime.prepare(case, runtime, settings)
            effective = pilot.read_json(settings)
            self.assertIn("--changes-option=-DDistribution=oracular-proposed", effective["dpkg_buildpackage_arguments"])
            self.assertEqual(effective["reproduction_conditions"]["attempts"], 1)
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            self.assertIn(
                "Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-runtime",
                config,
            )
            interposer = (runtime / "input/buildbench-qtpim-align.cpp").read_text()
            self.assertIn('std::strcmp(base, "qcontactmanager")', interposer)
            self.assertIn("call != 15", interposer)
            self.assertIn(">> 3) % 131", interposer)
            self.assertIn("(bucket(frame) + 78) % 131", interposer)
            self.assertIn("attempt <= 2048", interposer)
            helper = (runtime / "input/buildbench-runtime").read_text()
            self.assertIn("LD_PRELOAD=/tmp/buildbench-qtpim-align.so", helper)
            self.assertIn("/usr/bin/setarch x86_64 -R", helper)
            self.assertNotIn("QTEST_FUNCTION_TIMEOUT", helper)
            self.assertEqual(effective["runtime_scheduler_probe"]["call"], 15)
            self.assertEqual(
                effective["runtime_scheduler_probe"]["bucket_formula"],
                "((uint32_t)pointer >> 3) % 131",
            )
            self.assertEqual(effective["runtime_scheduler_probe"]["watchdog_seconds"], 300)
            self.assertIn("ASLR disabled", effective["runtime_scheduler_perturbation"])
            self.assertIn("source and tests are unchanged",
                          effective["runtime_scheduler_perturbation"])
            selected = subprocess.run(
                [sys.executable, "scripts/select_cases.py", cid],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(
                json.loads(selected.stdout),
                {"include": [{"case": cid, "runner": "ubuntu-24.04"}]},
            )

    def test_fair_build_failures_use_recorded_runtime_mechanisms(self):
        cases = {
            prepare_frozen_runtime.FENICS: {
                "file": "buildbench-fakeroot-make.c",
                "tokens": (
                    "if (use_fakeroot_msg_queue_id)",
                    "return fakeroot_msg_queue_id;",
                    "SYS_msgget, IPC_PRIVATE, IPC_CREAT | 0600",
                    "(void)stat(\"/usr/bin/make\", &info);",
                    "semop(1) return EINVAL",
                ),
                "field": "runtime_environment_perturbation",
                "description": "real semop(1) return EINVAL",
            },
            prepare_frozen_runtime.EZTRACE: {
                "file": "buildbench-fork.c",
                "tokens": (
                    "request == PTRACE_ATTACH",
                    'getenv("BUILDBENCH_EZTRACE_TARGET")',
                    'getenv("PMI_RANK")',
                    'strcmp(rank, "2") == 0',
                    "errno = EPERM",
                    "stagger_launch",
                    "return real_ptrace(request, pid, address, data);",
                ),
                "field": "runtime_scheduler_perturbation",
                "description": "injects one EPERM into MPICH rank 2",
            },
            prepare_frozen_runtime.MSOLVE: {
                "file": "buildbench-msolve.mk",
                "tokens": (
                    "test/diff/diff_nf_31.sh.log: |",
                    "test/diff/diff_nf_lm_bug.sh.log: | test/diff/diff_nf_31.sh.log",
                ),
                "field": "runtime_scheduler_perturbation",
                "description": "preserve -j4",
            },
        }
        for cid, expected in cases.items():
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                original = pilot.case_path(cid)
                root = Path(temp)
                case, runtime = root / "case", root / "runtime"
                (case / "logs").mkdir(parents=True)
                (runtime / "input").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz")
                )
                shutil.copyfile(original / "manifest.json", case / "manifest.json")
                shutil.copytree(original / "config", runtime / "config")
                settings = root / "settings.json"
                with patch.object(
                    prepare_frozen_runtime, "select_historical_versions", return_value=[]
                ):
                    prepare_frozen_runtime.prepare(case, runtime, settings)
                effective = pilot.read_json(settings)
                self.assertEqual(effective["reproduction_conditions"]["attempts"], 1)
                self.assertIn(expected["description"], effective[expected["field"]])
                source = (runtime / "input" / expected["file"]).read_text()
                for token in expected["tokens"]:
                    self.assertIn(token, source)
                if cid == prepare_frozen_runtime.FENICS:
                    doxygen = (runtime / "input/buildbench-doxygen").read_text()
                    self.assertIn("DOT_NUM_THREADS = 1", doxygen)
                    self.assertIn(
                        "unrelated allocator exhaustion",
                        effective["runtime_scheduler_perturbation"],
                    )
                if cid == prepare_frozen_runtime.EZTRACE:
                    self.assertEqual(
                        effective["runtime_scheduler_probe"]["result_source"],
                        "LD_PRELOAD fault injection at PTRACE_ATTACH",
                    )
                    wrapper = (runtime / "input/buildbench-mpirun-mpich").read_text()
                    self.assertIn("*/build-mpich/src/eztrace)", wrapper)
                    self.assertIn('mkdir "$state/2"', wrapper)
                    self.assertIn("export LD_PRELOAD=/tmp/buildbench-fork.so", wrapper)
                    self.assertIn('export BUILDBENCH_EZTRACE_RUN="$run_id"', wrapper)
                    self.assertIn("export BUILDBENCH_EZTRACE_TARGET=1", wrapper)
                    interposer = (runtime / "input/buildbench-fork.c").read_text()
                    self.assertIn('getenv("PMI_RANK")', interposer)
                    self.assertIn('strcmp(rank, "2") == 0', interposer)
                    openmpi = (runtime / "input/buildbench-mpirun-openmpi").read_text()
                    self.assertNotIn("BUILDBENCH_EZTRACE_TARGET", openmpi)
                    self.assertIn("export LD_PRELOAD=/tmp/buildbench-fork.so", openmpi)
                    self.assertIn('export BUILDBENCH_EZTRACE_RUN="$run_id"', openmpi)
                    self.assertIn("Operation not permitted", openmpi)
                    self.assertIn("Invalid archive handle!", openmpi)
                    self.assertIn("each rank emits one recorded communicator/archive diagnostic", effective["runtime_scheduler_perturbation"])
                    self.assertIn('while [ "$attempt" -le 8 ]', openmpi)
                    self.assertIn('"./mpi_ping"', openmpi)
                    helper = (runtime / "input/buildbench-runtime").read_text()
                    self.assertIn("PATH=/tmp/buildbench-eztrace-bin:$PATH", helper)
                    self.assertIn("/tmp/buildbench-eztrace-bin/mpirun.openmpi", helper)
                    self.assertNotIn("BASH_ENV=", helper)
                config = next((runtime / "config").glob("*buildconfig")).read_text()
                self.assertIn(
                    "Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-runtime",
                    config,
                )
                if cid == prepare_frozen_runtime.MSOLVE:
                    helper = (runtime / "input/buildbench-runtime").read_text()
                    self.assertIn("MAKEFILES=/usr/src/packages/SOURCES/buildbench-msolve.mk", helper)
                    self.assertIn("historical seed unknown", effective["runtime_environment_perturbation"])

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("gcc") and shutil.which("make"),
                         "requires Linux, gcc and GNU make")
    def test_msolve_parallel_check_isolates_clock_seed_and_honors_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "input").mkdir()
            prepare_frozen_runtime.msolve_test_order_command(root, "true")
            helper = (root / "input/buildbench-runtime").read_text()
            rules = root / "input/buildbench-msolve.mk"
            rules.write_text(rules.read_text().replace("/tmp/", temp + "/"))
            (root / "probe.c").write_text("""
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
int main(void) {
    unsigned now = (unsigned)time(NULL);
    srand(now);
    int actual = rand();
    srandom(EXPECTED_SEED);
    printf("%d", actual == random());
    srand(42U);
    int explicit_seed = rand();
    srandom(42U);
    return explicit_seed != random();
}
""")
            subprocess.run(["gcc", f"-DEXPECTED_SEED={prepare_frozen_runtime.MSOLVE_CHGVAR_SEED}",
                            "probe.c", "-o", "msolve"], cwd=root, check=True)
            names = ["reals_dim0-chgvar", "input-overflow-16", "nf_31", "nf_lm_bug"]
            logs = ["test/diff/diff_" + name + ".sh.log" for name in names]
            (root / "Makefile").write_text(
                "all: $(TEST_LOGS)\n"
                "%.sh.log:\n"
                "\t@result=$$(./msolve) && echo $@ $$result\n"
            )
            command = helper.replace("/tmp/", temp + "/").replace(
                "/usr/src/packages/SOURCES", str(root / "input")
            ).replace("exec true", 'exec make -j4 all "TEST_LOGS=$*"')

            def run(selection):
                output = subprocess.check_output(
                    ["sh", "-c", command, "check", *selection], cwd=root, text=True
                )
                return [line.split() for line in output.splitlines() if line.startswith("test/")]

            first = run(logs)
            self.assertEqual([row[0] for row in first if row[0] != logs[0]], logs[1:])
            self.assertEqual(dict(first), dict(zip(logs, ["1", "0", "0", "0"])))
            self.assertEqual([row[0] for row in run(logs[-2:])], logs[-2:])

    def test_waitall_requires_one_denied_tracer_three_stops_and_ctest_timeout(self):
        log = pilot.case_path(compare.EZTRACE) / "logs/target-failure.log.gz"
        lines = compare.clean_lines(log)
        self.assertTrue(compare.waitall_timeout(lines))
        for token in ("9: > Running mpirun.mpich -np 4", "tracing.c:773:", "Stopping EZTrace", "***Timeout"):
            with self.subTest(omitted=token):
                self.assertFalse(compare.waitall_timeout(line for line in lines if token not in line))

    def test_disconnected_timeout_must_lose_join_in_the_same_iteration(self):
        original = pilot.case_path(compare.ALERTMANAGER) / "logs/target-failure.log.gz"
        raw = pilot.reference_bytes(original)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.log"
            path.write_bytes(raw)
            self.assertEqual(compare.disconnected_timeout(path), {"matched": True, "invocations": 1})
            path.write_bytes(raw.replace(b"panic: test timed", b"--- PASS: TestSendAlertDisconnected\n"
                                        b"=== RUN   TestSendAlertDisconnected\npanic: test timed"))
            self.assertEqual(compare.disconnected_timeout(path), {"matched": False, "invocations": 2})
            path.write_bytes(raw.replace(b"irc_test.go:484 ", b"irc_test.go:470 "))
            self.assertFalse(compare.disconnected_timeout(path)["matched"])

    def test_go_scheduler_profiles(self):
        expectations = {
            compare.ALERTMANAGER: ("4", 1),
            "launchpad-hirsute-arm64-amd64-golang-v2ray-core-3202fdcc8203": ("4", 1),
        }
        for cid, (threads, attempts) in expectations.items():
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                original = pilot.case_path(cid)
                case, runtime = root / "case", root / "runtime"
                (case / "logs").mkdir(parents=True)
                (runtime / "input").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz")
                )
                shutil.copyfile(original / "manifest.json", case / "manifest.json")
                shutil.copytree(original / "config", runtime / "config")
                settings = root / "settings.json"
                with patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                    prepare_frozen_runtime.prepare(case, runtime, settings)
                conditions = pilot.read_json(settings)["reproduction_conditions"]
                self.assertEqual(conditions.get("vars", {}).get("GOMAXPROCS"), threads)
                self.assertEqual(conditions["attempts"], attempts)

    def test_dqlite_seed_wrapper_is_exported_as_log_compiler(self):
        cid = "launchpad-oracular-arm64-amd64-dqlite-73a783215973"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            helper = (runtime / "input/buildbench-runtime").read_text(encoding="utf-8")
            self.assertIn(
                "mv /usr/bin/make /usr/bin/make.buildbench-real",
                helper,
            )
            self.assertIn(
                "exec /usr/bin/make.buildbench-real "
                "LOG_COMPILER=/usr/src/packages/SOURCES/buildbench-dqlite-log-compiler",
                helper,
            )
            self.assertIn("chmod 0755 /usr/bin/make", helper)
            self.assertIn("[buildbench-dqlite] make invoked: $*", helper)
            self.assertIn(
                "-n|--just-print|--dry-run|--recon) dry_run=1",
                helper,
            )
            self.assertIn(
                'if [ "$dry_run" -eq 0 ]; then\n'
                '  echo "[buildbench-dqlite] make invoked: $*" >&2\n'
                "fi\n",
                helper,
            )
            compiler = (runtime / "input/buildbench-dqlite-log-compiler").read_text()
            self.assertIn("[buildbench-dqlite] compiler invoked: $*", compiler)
            self.assertIn("exec 9>/tmp/buildbench-dqlite-tests.lock", compiler)
            self.assertIn("flock 9", compiler)
            self.assertIn('[ "${arg##*/}" = integration-test ]', compiler)
            self.assertIn("--seed 3680394044", compiler)
            self.assertIn("--param num_records 993 --param disk_mode 0 cluster/restart", compiler)
            self.assertIn("aio exhaustion window $attempt/3", compiler)
            self.assertIn("aio slots occupied: $used/$limit", compiler)
            self.assertIn("running full recorded suite", compiler)
            self.assertLess(
                compiler.index("--param num_records 993 --param disk_mode 0 cluster/restart"),
                compiler.index("running full recorded suite"),
            )
            self.assertIn(
                'gcc -O2 -o "$helper" '
                "/usr/src/packages/SOURCES/buildbench-dqlite-aio-fill.c",
                compiler,
            )
            aio_fill = (runtime / "input/buildbench-dqlite-aio-fill.c").read_text()
            self.assertIn("/proc/sys/fs/aio-max-nr", aio_fill)
            self.assertIn("/proc/sys/fs/aio-nr", aio_fill)
            self.assertIn("syscall(__NR_io_setup", aio_fill)
            subprocess.run(
                ["sh", "-n", str(runtime / "input/buildbench-dqlite-log-compiler")],
                check=True,
            )
            manifest = pilot.read_json(settings)
            self.assertEqual(manifest["reproduction_conditions"]["cpus"], 4)
            self.assertIsNone(manifest["runtime_statistical_repetition"])
            aio = manifest["runtime_aio_exhaustion"]
            self.assertEqual(aio["test"], "cluster/restart")
            self.assertEqual(aio["parameters"], {"num_records": 993, "disk_mode": 0})
            self.assertEqual(aio["seed"], 3680394044)
            self.assertEqual(aio["target_attempts"], 3)
            self.assertEqual(aio["target_timeout_seconds"], 60)
            self.assertTrue(aio["test_execution_serialized"])
            self.assertEqual(aio["full_suite_runs"], 1)
            self.assertEqual(aio["full_suite_timeout_seconds"], 900)
            self.assertIn("io_setup", aio["historical_trigger"])
            self.assertIn("released before the full suite", aio["mechanism"])

    def test_grub2_signed_uses_frozen_runtime_assets(self):
        cid = "launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            assets = case / "runtime-assets/grub2-signed"
            assets.mkdir(parents=True)
            (assets / "SHA256SUMS").write_text("fixture checksum\n", encoding="utf-8")
            (assets / "control").mkdir()
            (assets / "control/uefi.crt").write_bytes(b"fixture certificate")

            prepare_frozen_runtime.prepare(case, runtime, root / "settings.json")

            command = next((runtime / "config").glob("*buildconfig")).read_text()
            helper = (runtime / "input/buildbench-runtime").read_text()
            self.assertTrue((runtime / "input/buildbench-grub2-download").is_file())
            with tarfile.open(runtime / "input/buildbench-grub2-uefi.tar.gz") as archive:
                self.assertEqual(set(archive.getnames()), {"SHA256SUMS", "control/uefi.crt"})
            self.assertIn("/usr/src/packages/SOURCES/buildbench-grub2-download ", helper)
            self.assertIn("/usr/src/packages/BUILD/download-signed", helper)
            self.assertIn("frozen focal GRUB UEFI artifacts", pilot.read_json(root / "settings.json")["runtime_build_assets"])
            self.assertIn("Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-runtime", command)
            for side, profile, version in (
                ("source", "auto", "2.04-1ubuntu44.2"),
                ("source", "grub-uefi-44", "2.04-1ubuntu44"),
                ("target", "grub-uefi-44-2", "2.04-1ubuntu44.2"),
            ):
                run = root / profile
                (run / "input").mkdir(parents=True)
                shutil.copytree(original / "config", run / "config")
                (assets / "version").write_text(version + "\n")
                if profile != "auto":
                    (assets / "version").write_text("wrong\n")
                    with self.assertRaisesRegex(ValueError, "Wrong GRUB"):
                        prepare_frozen_runtime.prepare(case, run, root / "settings.json", profile, side)
                    (assets / "version").write_text(version + "\n")
                prepare_frozen_runtime.prepare(case, run, root / "settings.json", profile, side)
                self.assertTrue((run / "input/buildbench-grub2-download").is_file())
                self.assertIn(version, pilot.read_json(root / "settings.json")["runtime_build_assets"])

    def test_qtorganizer_recurrence_race_retries_independently(self):
        cid = "launchpad-oracular-arm64-amd64-qtorganizer-eds-3a12a7097a09"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"

            prepare_frozen_runtime.prepare(case, runtime, settings)

            conditions = pilot.read_json(settings)["reproduction_conditions"]
            self.assertEqual(conditions["cpuset"], "0-1")
            self.assertNotIn("cpus", conditions)
            self.assertEqual(conditions["attempts"], 1)
            helper = (runtime / "input/buildbench-runtime").read_text()
            self.assertIn("exec su -s /bin/sh abuild", helper)
            self.assertIn("/usr/src/packages/SOURCES/buildbench-qtorganizer-retry", helper)
            retry = (runtime / "input/buildbench-qtorganizer-retry").read_text()
            self.assertIn("-R '^recurrence-test$' --output-on-failure", retry)
            self.assertIn("targeted recurrence-test repeat", retry)
            self.assertIn('exec "$binary" testCreateDailyEvent "\\$@"', retry)
            self.assertIn('sed -i "s|$binary|$wrapper|g" "$testfile"', retry)
            self.assertIn("BUILDBENCH_QTED_DELAY_START_MS=1000", retry)
            self.assertIn("/tmp/buildbench-qtorganizer-view-start.so", retry)
            interposer = (
                runtime / "input/buildbench-qtorganizer-view-start.c"
            ).read_text(encoding="utf-8")
            self.assertIn('strstr(caller.dli_fname, "libedata-cal")', interposer)
            self.assertIn("usleep(start->delay_ms * 1000)", interposer)
            subprocess.run(
                ["sh", "-n", str(runtime / "input/buildbench-runtime"),
                 str(runtime / "input/buildbench-qtorganizer-retry")],
                check=True,
            )
            settings_data = pilot.read_json(settings)
            self.assertEqual(
                settings_data["runtime_statistical_repetition"],
                {
                    "test": "recurrence-test",
                    "full_suite_runs": 1,
                    "targeted_max_runs": 16,
                    "target_test_function": "testCreateDailyEvent",
                    "fresh_dbus_and_eds_per_run": True,
                    "temporary_generated_ctest_wrapper": True,
                    "view_start_worker_delay_ms": 1000,
                },
            )

    def test_gnome_shell_retries_full_suite_with_slow_animations(self):
        cid = "launchpad-oracular-arm64-amd64-gnome-shell-c7d8316b3552"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"

            prepare_frozen_runtime.prepare(case, runtime, settings)

            wrapper = (runtime / "input/buildbench-runtime").read_text(encoding="utf-8")
            helper = (runtime / "input/buildbench-meson.py").read_text(encoding="utf-8")
            compile(helper, "buildbench-meson.py", "exec")
            self.assertIn("buildbench-meson.py", wrapper)
            self.assertIn("targeted_repeats = 0", helper)
            self.assertIn("full_suite_repeats = 8", helper)
            self.assertIn("slowdown_factor = 16", helper)
            self.assertIn(
                'env["GNOME_SHELL_SLOWDOWN_FACTOR"] = str(slowdown_factor)', helper,
            )
            self.assertIn("stdout=subprocess.PIPE", helper)
            self.assertIn("stderr=subprocess.STDOUT", helper)
            self.assertIn("if completed.returncode:", helper)
            self.assertIn("sys.stdout.buffer.write(completed.stdout)", helper)
            self.assertIn('"test", "--no-rebuild", "--timeout-multiplier", "3"', helper)
            self.assertIn('random.seed(146316)', helper)
            subprocess.run(["sh", "-n", str(runtime / "input/buildbench-runtime")], check=True)
            self.assertEqual(
                pilot.read_json(settings)["runtime_statistical_repetition"],
                {
                    "test": "full-suite",
                    "full_suite_runs": 1,
                    "full_suite_repeats_if_passes": 8,
                    "meson_seed": 146316,
                    "recorded_close_with_active_windows_malloc_perturb": 227,
                    "experimental_animation_slowdown_factor": 16,
                },
            )

    def test_gloo_cuda_restores_recorded_path(self):
        cid = "launchpad-mantic-amd64-arm64-gloo-cuda-4c238c853c4d"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            prepare_frozen_runtime.prepare(case, runtime, root / "settings.json")
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            self.assertIn(
                "Substitute: dsc:build_cmd env "
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/games "
                "dpkg-buildpackage", config,
            )

    def test_go_cpu_emulator_is_staged_inside_the_chroot_command(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = Path(temp)
            (runtime / "input").mkdir()
            (runtime / "input/buildbench-qemu-x86_64").write_bytes(b"emulator fixture")
            command = prepare_frozen_runtime.go_test_command(runtime, "dpkg-buildpackage -b")
            script = (runtime / "input/buildbench-runtime").read_text(encoding="utf-8")
            self.assertEqual(command, "/usr/src/packages/SOURCES/buildbench-runtime")
            self.assertIn("cp /usr/src/packages/SOURCES/buildbench-qemu-x86_64", script)
            self.assertIn("GOFLAGS=-exec=/tmp/buildbench-go-test", script)
            self.assertIn("-cpu max,-fma,-bmi2", script)

    def test_biopython_cpu_emulation_wraps_only_recorded_blast_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = Path(temp)
            (runtime / "input").mkdir()
            (runtime / "input/buildbench-qemu-x86_64").write_bytes(b"emulator fixture")
            command = prepare_frozen_runtime.biopython_blast_command(runtime, "dpkg-buildpackage -b")
            script = (runtime / "input/buildbench-runtime").read_text(encoding="utf-8")
            self.assertEqual(command, "/usr/src/packages/SOURCES/buildbench-runtime")
            self.assertIn("for tool in blastn blastp tblastn", script)
            self.assertIn("-cpu qemu64", script)
            self.assertIn('"\\$@"', script)

    def test_binary_arch_build_omits_independent_dependencies(self):
        cid = "launchpad-jammy-amd64-arm64-python-hug-c0ae7695bec4"
        dsc = next((pilot.case_path(cid) / "source/input").glob("*.dsc"))
        omitted = prepare_frozen_runtime.independent_build_deps(dsc)
        self.assertIn("python3-falcon", omitted)
        self.assertIn("python3-pytest-cov", omitted)
        self.assertNotIn("python3-setuptools", omitted)
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / dsc.name
            shutil.copyfile(dsc, target)
            before = pilot.digest(dsc)
            adjustment = prepare_frozen_runtime.arch_only_recipe(dsc, target)
            self.assertEqual(pilot.digest(dsc), before)
            self.assertEqual(adjustment["original_sha256"], before)
            effective = target.read_text(encoding="utf-8")
            self.assertNotIn("Build-Depends-Indep:", effective)
            self.assertIn("Build-Depends: debhelper-compat", effective)
            self.assertNotIn("-----BEGIN PGP", effective)

    def test_fontconfig_bootstrap_preserves_dependency_bytes(self):
        cid = "launchpad-resolute-amd64-arm64-qmidiarp-273b2ab7f12b"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            self.assertIn("libharfbuzz0b", pilot.read_json(settings)["bootstrap_preinstall"])
            self.assertEqual(pilot.read_json(runtime / "config/dependency-lock.json"), pilot.read_json(original / "config/dependency-lock.json"))

    def test_recovered_jpeg_package_resolves_provider_ambiguity(self):
        cid = "launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            lock_path = runtime / "config/dependency-lock.json"
            lock = pilot.read_json(lock_path)
            lock["dependencies"].append({"package": "libjpeg-dev", "version": "8c-2ubuntu11", "arch": "arm64", "filename": "libjpeg-dev.deb", "sha256": "unit-fixture"})
            lock_path.write_text(json.dumps(lock))
            prepare_frozen_runtime.prepare(case, runtime, root / "settings.json")
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            self.assertRegex(config, r"Prefer: libjpeg-dev(?:\s|$)")
            self.assertTrue(any(i["package"] == "libjpeg-turbo8-dev" for i in pilot.read_json(lock_path)["dependencies"]))

    def test_ten_official_sources_and_root_signatures(self):
        self.assertEqual(len(pilot.pilots()), 10)
        for cid in pilot.pilots():
            self.assertEqual(pilot.audit(cid)["status"], "inputs_verified_build_not_run")

    def test_uutils_bootstrap_keeps_historical_sources_and_versions(self):
        cid = "launchpad-resolute-amd64-arm64-rust-hamming-rs-d570e1d85c81"
        original = pilot.case_path(cid)
        before = pilot.digest(original / "manifest.json")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = root / "case"
            runtime = root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            result = pilot.read_json(settings)
            self.assertEqual(result["build_engine_override"], "none")
            self.assertIn("rust-coreutils", result["bootstrap_preinstall"])
            self.assertIn("libmd0", result["bootstrap_preinstall"])
            self.assertEqual(pilot.read_json(runtime / "config/dependency-lock.json"), pilot.read_json(original / "config/dependency-lock.json"))
        self.assertEqual(pilot.digest(original / "manifest.json"), before)

    def test_gnu_coreutils_transition_bootstraps_recorded_provider_on_both_arches(self):
        for cid in (
            "launchpad-questing-amd64-arm64-xmbmon-ad2ecb4e1183",
            "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d",
        ):
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                original = pilot.case_path(cid)
                root = Path(temp)
                case, runtime = root / "case", root / "runtime"
                (case / "logs").mkdir(parents=True)
                (runtime / "input").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
                shutil.copyfile(original / "manifest.json", case / "manifest.json")
                shutil.copytree(original / "config", runtime / "config")
                before = pilot.read_json(runtime / "config/dependency-lock.json")
                settings = root / "settings.json"
                prepare_frozen_runtime.prepare(case, runtime, settings)
                result = pilot.read_json(settings)
                self.assertEqual(result["build_engine_override"], "none")
                self.assertIn("coreutils-from-gnu", result["bootstrap_preinstall"])
                self.assertIn("gnu-coreutils", result["bootstrap_preinstall"])
                self.assertEqual(pilot.read_json(runtime / "config/dependency-lock.json"), before)

    def test_sdpa_hides_bootstrap_wget_only_during_package_build(self):
        cid = "launchpad-resolute-amd64-arm64-sdpa-be248a545b17"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            changed = pilot.read_json(runtime / "config/dependency-lock.json")
            recorded = pilot.read_json(original / "config/dependency-lock.json")
            self.assertEqual(changed, recorded)
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            self.assertIn("Substitute: dsc:build_cmd rm -f /usr/bin/wget /bin/wget && dpkg-buildpackage", config)
            self.assertEqual(pilot.read_json(settings)["omitted_nonhistorical_fallback"]["package"], "wget")
            source = root / "native"
            (source / "input").mkdir(parents=True)
            shutil.copytree(original / "config", source / "config")
            native_settings = root / "native-settings.json"
            prepare_frozen_runtime.prepare(case, source, native_settings, side="source")
            self.assertEqual(next((source / "config").glob("*buildconfig")).read_text(), config)
            self.assertEqual(pilot.read_json(source / "config/dependency-lock.json"), recorded)
            self.assertEqual(pilot.read_json(native_settings), pilot.read_json(settings))

    def test_python_intbitset_omits_nonhistorical_wget_fallback(self):
        cid = "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            manifest = pilot.read_json(original / "manifest.json")
            for name in manifest["build"]["dependency_dirs"]:
                source = original / name
                target = runtime / name
                target.mkdir(parents=True)
                lock = pilot.read_json(original / "config/dependency-lock.json")
                arch = name.rsplit("-", 1)[1]
                for item in lock["dependencies"]:
                    if item["arch"] == arch:
                        (target / item["filename"]).touch()
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            effective = pilot.read_json(settings)
            lock = pilot.read_json(runtime / "config/dependency-lock.json")
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            self.assertEqual(effective["build_engine_override"], "none")
            self.assertNotIn("wget", {item["package"] for item in lock["dependencies"]})
            self.assertEqual(effective["omitted_nonhistorical_fallback"]["package"], "wget")
            self.assertIn("buildengine: none", config)

    def test_amd64_wget_bootstrap_repair_preserves_frozen_lock(self):
        for cid in sorted(prepare_frozen_runtime.AMD64_NATIVE_BOOTSTRAP):
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                original = pilot.case_path(cid)
                root = Path(temp)
                case, runtime = root / "case", root / "runtime"
                (case / "logs").mkdir(parents=True)
                (runtime / "input").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz")
                )
                shutil.copyfile(original / "manifest.json", case / "manifest.json")
                shutil.copytree(original / "config", runtime / "config")
                original_lock = pilot.read_json(runtime / "config/dependency-lock.json")
                if cid == "launchpad-groovy-arm64-amd64-golang-github-mmcloughlin-avo-472bebf32a26":
                    (runtime / "input/buildbench-qemu-x86_64").write_bytes(b"emulator fixture")
                settings = root / "settings.json"
                prepare_frozen_runtime.prepare(case, runtime, settings)
                effective = pilot.read_json(settings)
                config = next((runtime / "config").glob("*buildconfig")).read_text()
                self.assertEqual(effective["build_engine_override"], "none")
                self.assertIn("buildengine: none", config)
                self.assertEqual(pilot.read_json(runtime / "config/dependency-lock.json"), original_lock)
                if cid == "launchpad-groovy-arm64-amd64-golang-github-mmcloughlin-avo-472bebf32a26":
                    self.assertIn("Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-runtime", config)
                    helper = (runtime / "input/buildbench-runtime").read_text(encoding="utf-8")
                    self.assertIn("GOFLAGS=-exec=/tmp/buildbench-go-test", helper)

    def test_geis_allows_frozen_pkgconf_provider(self):
        cid = prepare_frozen_runtime.GEIS
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            original_lock = pilot.read_json(runtime / "config/dependency-lock.json")
            old = next(item for item in original_lock["dependencies"] if item["package"] == "pkg-config")
            old_dir = runtime / f"dependencies/ubuntu-plucky-{old['arch']}"
            old_dir.mkdir(parents=True)
            (old_dir / old["filename"]).touch()
            prepare_frozen_runtime.prepare(case, runtime, root / "settings.json")
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            self.assertNotIn("Ignore: pkgconf", config)
            self.assertIn("Prefer: mawk libfreetype-dev perl perl-base pkgconf", config)
            self.assertNotIn(old, pilot.read_json(runtime / "config/dependency-lock.json")["dependencies"])
            self.assertFalse((old_dir / old["filename"]).exists())
            self.assertEqual(pilot.read_json(original / "config/dependency-lock.json"), original_lock)

    def test_qtcontacts_runtime_probe_is_recorded(self):
        cid = "launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            effective = pilot.read_json(settings)
            self.assertEqual(effective["reproduction_conditions"]["attempts"], 1)
            self.assertEqual(effective["runtime_scheduler_probe"]["delay_call"], 48)
            self.assertIn("third manager construction in signalEmission",
                          effective["runtime_scheduler_perturbation"])
            self.assertIn("fromUri call", (runtime / "input/buildbench-qtcontacts-race.cpp").read_text())
            self.assertIn("LD_PRELOAD", (runtime / "input/buildbench-runtime").read_text())
            for side in ("source", "target"):
                clean = root / side
                (clean / "input").mkdir(parents=True)
                shutil.copytree(original / "config", clean / "config")
                prepare_frozen_runtime.prepare(case, clean, settings, "paired-native-rebuild", side)
                control = pilot.read_json(settings)
                self.assertNotIn("runtime_scheduler_probe", control)
                self.assertEqual(control["build_mode"], effective["build_mode"])
                self.assertFalse((clean / "input/buildbench-qtcontacts-race.cpp").exists())
                self.assertFalse((clean / "input/buildbench-runtime").exists())

    def test_lua_luv_flaky_failure_gets_ten_attempts(self):
        cid = "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            effective = pilot.read_json(settings)
            self.assertEqual(effective["reproduction_conditions"]["attempts"], 10)
            self.assertEqual(effective["reproduction_conditions"]["cpuset"], "0-1")
            interposer = (runtime / "input/buildbench-lua-luv-race.c").read_text()
            self.assertIn("uv_thread_setpriority", interposer)
            self.assertIn('dlopen("libuv.so.1"', interposer)
            self.assertIn("usleep(100000)", interposer)
            self.assertIn("test sequence are unchanged",
                          effective["runtime_thread_priority_window"])

    def test_html_lto_scheduler_allows_a_serial_build(self):
        cid = "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            effective = pilot.read_json(settings)
            (root / "cexport.c").write_text("int main(void) {return 0;}")
            serial = ("sh -ec 'gcc -flto -c -o cexport.o cexport.c && "
                      "gcc -flto -o cexport cexport.o && ./cexport'")
            prepare_frozen_runtime.html_xml_utils_command(runtime, serial)
            helper = (runtime / "input/buildbench-runtime").read_text().replace(
                "/tmp/buildbench-html.", str(root / "buildbench-html."))
            subprocess.run(["sh", "-ec", helper], cwd=root, check=True, timeout=10)
            self.assertIn("without changing package sources",
                          effective["runtime_scheduler_perturbation"])

    def test_frozen_runner_exports_attempt_number(self):
        runner = (Path(__file__).resolve().parents[1] / "scripts/run_frozen_case.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn('attempt_number=${label#baseline-}', runner)
        self.assertIn('-e BUILD_BENCH_ATTEMPT="$attempt_number"', runner)

    def test_crc_benchmark_uses_original_executable_on_both_architectures(self):
        original = pilot.case_path(prepare_frozen_runtime.LIBCRCUTIL)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "case"
            (case / "logs").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            for side in ("source", "target"):
                runtime = root / side
                (runtime / "input").mkdir(parents=True)
                shutil.copytree(original / "config", runtime / "config")
                prepare_frozen_runtime.prepare(case, runtime, runtime / "settings.json", side=side)
                self.assertFalse(list((runtime / "input").iterdir()))
                info = pilot.read_json(runtime / "settings.json")
                self.assertIsNone(info["runtime_environment_perturbation"])
                self.assertNotIn("omitted_target_probe", info)

    def test_mlmmj_original_fixture_and_disclosed_build_control(self):
        cid = "launchpad-questing-amd64-arm64-mlmmj-67f08081ad07"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            self.assertIn("Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-runtime", config)
            helper = (runtime / "input/buildbench-runtime").read_text()
            self.assertNotIn("tests/mlmmj.c", helper)
            detail = pilot.read_json(settings)
            self.assertIsNone(detail["runtime_source_patch"])
            self.assertIn("DEB_CFLAGS_APPEND=" + detail["build_flag_control"]["DEB_CFLAGS_APPEND"], helper)

    def test_libselinux_native_cleanup_without_python_hooks(self):
        original = pilot.case_path(prepare_frozen_runtime.LIBSELINUX)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = root / "case"
            (case / "logs").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            results = []
            for side in ("source", "target"):
                runtime = root / side
                (runtime / "input").mkdir(parents=True)
                shutil.copytree(original / "config", runtime / "config")
                path = runtime / "settings.json"
                prepare_frozen_runtime.prepare(case, runtime, path, "auto", side)
                settings = pilot.read_json(path)
                self.assertEqual(settings["reproduction_conditions"], {"cpuset": "0", "attempts": 1})
                self.assertEqual(settings["historical_jobs"], 4)
                self.assertIsNone(settings["runtime_scheduler_perturbation"])
                self.assertFalse(list((runtime / "input").glob("buildbench*")))
                results.append(settings)
            self.assertEqual(*results)

    def test_mpi_rebuild_uses_same_unprivileged_builder_without_injection(self):
        original = pilot.case_path(prepare_frozen_runtime.EZTRACE)
        results = []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = root / "case"
            (case / "logs").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            for side in ("source", "target"):
                runtime = root / side
                (runtime / "input").mkdir(parents=True)
                shutil.copytree(original / "config", runtime / "config")
                path = runtime / "settings.json"
                prepare_frozen_runtime.prepare(case, runtime, path, "paired-native-rebuild", side)
                settings = pilot.read_json(path)
                self.assertEqual(settings["reproduction_conditions"], {"build_user": "abuild", "timeout": 3600})
                self.assertNotIn("runtime_scheduler_probe", settings)
                wrapper = (runtime / "input/buildbench-runtime").read_text()
                self.assertNotIn("LD_PRELOAD", wrapper)
                self.assertNotIn("BUILDBENCH_EZTRACE_TARGET", wrapper)
                results.append((wrapper, settings))
            self.assertEqual(*results)

    def test_libgovirt_replays_only_recorded_seeds_in_native_control(self):
        original = pilot.case_path(prepare_frozen_runtime.LIBGOVIRT)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = root / "case"
            (case / "logs").mkdir(parents=True)
            log = case / "logs/target-failure.log"
            log.write_bytes(pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            evidence = []
            for side in ("source", "target"):
                runtime = root / side
                (runtime / "input").mkdir(parents=True)
                shutil.copytree(original / "config", runtime / "config")
                settings = runtime / "settings.json"
                prepare_frozen_runtime.prepare(case, runtime, settings, "paired-native-glib", side)
                data = pilot.read_json(settings)
                helper = (runtime / "input/buildbench-runtime").read_text()
                self.assertEqual(data["reproduction_conditions"], {"cpuset": "0"})
                self.assertEqual(data["meson_test_environment"]["MALLOC_PERTURB_"], 246)
                self.assertIn("--test-args=--seed=R02S02fac592cf517baea613121e25a1f6de", helper)
                self.assertIn("export MALLOC_PERTURB_=246", helper)
                self.assertNotIn("LD_PRELOAD", helper)
                self.assertFalse((runtime / "input/buildbench-libgovirt-race.c").exists())
                evidence.append((data, helper))
            self.assertEqual(*evidence)
            for side in ("source", "target"):
                runtime = root / ("batch-" + side)
                (runtime / "input").mkdir(parents=True)
                shutil.copytree(original / "config", runtime / "config")
                settings = runtime / "settings.json"
                prepare_frozen_runtime.prepare(case, runtime, settings, "paired-native-batch-cpu0", side)
                data = pilot.read_json(settings)
                self.assertEqual(data["reproduction_conditions"], {"cpuset": "0"})
                self.assertEqual(data["meson_test_environment"], evidence[0][0]["meson_test_environment"])
                self.assertEqual(data["historical_jobs"], evidence[0][0]["historical_jobs"])
                self.assertEqual((runtime / "input/buildbench-runtime").read_text(), evidence[0][1])
                config = pilot.read_json(runtime / "manifest.json")["build"]["buildconfig"]
                self.assertIn("dsc:build_cmd /usr/bin/chrt --batch 0 /usr/src/packages/SOURCES/buildbench-runtime",
                              (runtime / config).read_text())
            log.write_bytes(log.read_bytes() * 2)
            with self.assertRaisesRegex(ValueError, "one recorded GLib seed"):
                prepare_frozen_runtime.glib_meson_command(runtime, "dpkg-buildpackage", log)

    def test_native_meson_preserves_parallelism_and_runs_once_on_both_sides(self):
        for cid in (prepare_frozen_runtime.GNOME_SHELL, prepare_frozen_runtime.LIBGOVIRT):
            original = pilot.case_path(cid)
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                case = root / "case"
                (case / "logs").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz"))
                shutil.copyfile(original / "manifest.json", case / "manifest.json")
                evidence = []
                for side in ("source", "target"):
                    runtime = root / side
                    (runtime / "input").mkdir(parents=True)
                    shutil.copytree(original / "config", runtime / "config")
                    settings = runtime / "settings.json"
                    prepare_frozen_runtime.prepare(case, runtime, settings, "paired-native-meson", side)
                    data = pilot.read_json(settings)
                    helper = (runtime / "input/buildbench-runtime").read_text()
                    self.assertNotIn("LD_PRELOAD", helper)
                    env = data["meson_test_environment"]
                    if cid == prepare_frozen_runtime.GNOME_SHELL:
                        self.assertEqual(data["reproduction_conditions"], {"build_user": "abuild"})
                        self.assertEqual(env["recorded_perturb"], {"basic": 105, "closeWithActiveWindows": 227})
                        driver = (runtime / "input/buildbench-meson.py").read_text()
                        self.assertIn("buildbench-meson.py", helper)
                        self.assertIn("random.seed(146316)", driver)
                        self.assertIn("full_suite_repeats = 0", driver)
                        self.assertIn("targeted_repeats = 0", driver)
                        self.assertIn("slowdown_factor = None", driver)
                    else:
                        self.assertFalse(data["reproduction_conditions"])
                        self.assertIn("--test-args=--seed=" + env["glib_seed"], helper)
                        self.assertIn("export MALLOC_PERTURB_=246", helper)
                    evidence.append((data, helper))
                self.assertEqual(*evidence)

    def test_meson_path_switches_to_buildd_before_starting_meson(self):
        for cid in (prepare_frozen_runtime.GNOME_SHELL, prepare_frozen_runtime.LIBGOVIRT):
            original = pilot.case_path(cid)
            with self.subTest(case=cid), tempfile.TemporaryDirectory() as temp:
                case = Path(temp) / "case"
                (case / "logs").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz"))
                for name in ("manifest.json", "case.json"):
                    shutil.copyfile(original / name, case / name)
                rows = []
                for side in ("source", "target"):
                    runtime = Path(temp) / side
                    (runtime / "input").mkdir(parents=True)
                    shutil.copytree(original / "config", runtime / "config")
                    settings = runtime / "settings.json"
                    prepare_frozen_runtime.prepare(case, runtime, settings, "paired-native-meson-path", side)
                    row = pilot.read_json(settings)
                    self.assertEqual(row["reproduction_conditions"], {"build_user": "buildd"})
                    user = (runtime / "input/buildbench-buildd").read_text()
                    self.assertIn("runuser -u buildd", user)
                    self.assertIn("exec /usr/src/packages/SOURCES/buildbench-runtime", user)
                    self.assertIn(row["recorded_build_directory"], user)
                    inner = (runtime / "input/buildbench-runtime").read_text()
                    self.assertIn("dpkg-buildpackage", inner)
                    self.assertNotIn("abuild", inner)
                    self.assertNotIn("LD_PRELOAD", inner)
                    config = pilot.read_json(runtime / "manifest.json")["build"]["buildconfig"]
                    line = next(s for s in (runtime / config).read_text().splitlines()
                                if s.startswith("Substitute: dsc:build_cmd "))
                    self.assertEqual(shlex.split(line)[2:], ["/usr/src/packages/SOURCES/buildbench-path",
                                                             row["recorded_build_directory"],
                                                             "/usr/src/packages/SOURCES/buildbench-buildd"])
                    self.assertEqual(len(row["meson_launcher_sha256"]),
                                     3 if cid == prepare_frozen_runtime.GNOME_SHELL else 2)
                    rows.append(row)
                self.assertEqual(*rows)

    def test_libgovirt_scheduler_race_is_recorded_without_source_edit(self):
        cid = "launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776"
        original = pilot.case_path(cid)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case, runtime = root / "case", root / "runtime"
            (case / "logs").mkdir(parents=True)
            (runtime / "input").mkdir(parents=True)
            (case / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz")
            )
            shutil.copyfile(original / "manifest.json", case / "manifest.json")
            shutil.copytree(original / "config", runtime / "config")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            config = next((runtime / "config").glob("*buildconfig")).read_text()
            effective = pilot.read_json(settings)
            self.assertIn("Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-runtime", config)
            self.assertIn("current == 2", (runtime / "input/buildbench-libgovirt-race.c").read_text())
            self.assertIn("LD_PRELOAD", (runtime / "input/buildbench-runtime").read_text())
            self.assertEqual(effective["reproduction_conditions"]["attempts"], 1)
            self.assertIn("listener/client race", effective["runtime_scheduler_perturbation"])

    def test_interleaved_fenics_diagnostic_preserves_diagram_and_other_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "log"
            def diagnostics(prefix, graph="FidesWriter", extra=""):
                path.write_text(prefix + check_baseline.DOXYGEN_BBOX + graph + ".pdf\n" + extra)
                return check_baseline.fingerprints(path, None, case_id=check_baseline.FENICS)
            target = diagnostics("t for file cell_ty")
            self.assertEqual(sum(target.values()), 1)
            self.assertEqual(target, diagnostics("Generate XML output for dir /build/"))
            self.assertNotEqual(target, diagnostics("", "AnotherWriter"))
            self.assertNotEqual(target, diagnostics("error: unrelated "))
            self.assertNotEqual(target, diagnostics("", extra="semop(1): encountered an error: Invalid argument\n"))

    def test_html_lto_race_requires_full_resolution_error_chain(self):
        official = [
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "lto1: internal compiler error: resolution sub id 0x1 not in object file",
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "lto-wrapper: fatal error: gcc returned 1 exit status",
            "/usr/bin/ld: error: lto-wrapper failed",
            "collect2: error: ld returned 1 exit status",
        ]
        replay = [
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "/bin/ld: /tmp/x.ltrans.o:(.debug_info+0x30): undefined reference to `cexport.c.1234'",
            "collect2: error: ld returned 1 exit status",
        ]
        historical = compare.html_lto_race_signature(official)
        actual = compare.html_lto_race_signature(replay)
        self.assertTrue(historical["matched"])
        self.assertEqual(historical["outcome"], "lto_resolution_corruption")
        self.assertFalse(compare.html_lto_race_signature(official[:-1])["matched"])
        self.assertFalse(actual["matched"])
        self.assertEqual(actual["outcome"], "lto_debug_info_corruption")

    def test_grub_cmp_signature_normalizes_byte_and_char_wording(self):
        official = [
            "cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi",
            "current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi differ: byte 162, line 2",
            "make[1]: *** [Makefile:27: check] Error 1",
            "dh_auto_test: error: make -j1 check returned exit code 2",
            "make: *** [debian/rules:16: build] Error 25",
            "dpkg-buildpackage: error: debian/rules build subprocess returned exit status 2",
        ]
        replay = [
            "cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi",
            "current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi differ: char 162, line 2",
            "make[1]: *** [Makefile:27: check] Error 1",
            "dh_auto_test: error: make -j1 check returned exit code 2",
            "make: *** [debian/rules:16: build] Error 25",
            "dpkg-buildpackage: error: debian/rules build subprocess returned exit status 2",
        ]

        historical = compare.grub2_signed_failure_signature(official)
        actual = compare.grub2_signed_failure_signature(replay)

        self.assertEqual(historical, actual)
        self.assertEqual(historical["difference_byte"], 162)
        self.assertEqual(historical["difference_line"], 2)
        self.assertTrue(historical["complete_exit_chain"])

    def test_grub_cmp_signature_rejects_different_byte_or_incomplete_exit_chain(self):
        official = [
            "cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi",
            "current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi differ: byte 162, line 2",
            "make[1]: *** [Makefile:27: check] Error 1",
            "dh_auto_test: error: make -j1 check returned exit code 2",
            "make: *** [debian/rules:16: build] Error 25",
            "dpkg-buildpackage: error: debian/rules build subprocess returned exit status 2",
        ]
        wrong_byte = [line.replace("byte 162", "byte 163") for line in official]
        incomplete = official[:-1]

        self.assertNotEqual(
            compare.grub2_signed_failure_signature(official),
            compare.grub2_signed_failure_signature(wrong_byte),
        )
        self.assertFalse(compare.grub2_signed_failure_signature(incomplete)["complete_exit_chain"])

    def test_grub_cmp_signature_requires_the_comparison_before_its_exit_chain(self):
        misplaced = [
            "current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi differ: byte 162, line 2",
            "make[1]: *** [Makefile:27: check] Error 1",
            "dh_auto_test: error: make -j1 check returned exit code 2",
            "make: *** [debian/rules:16: build] Error 25",
            "dpkg-buildpackage: error: debian/rules build subprocess returned exit status 2",
            "cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi",
        ]

        self.assertFalse(compare.grub2_signed_failure_signature(misplaced)["complete_exit_chain"])

class HistoricalTimeoutPreparationTests(unittest.TestCase):
    def test_frozen_build_event_starts_historical_idle_monitor(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "validator.log"
            log.write_text(
                '[build-case] [event] {"event":"stage","stage":"build","state":"started"}\n',
                encoding="utf-8",
            )
            self.assertTrue(run_baseline.build_started(log))
            log.write_text("validator setup complete\n", encoding="utf-8")
            self.assertFalse(run_baseline.build_started(log))

    def test_crc_cpu_control_preserves_unmodified_full_suite_on_both_sides(self):
        original = pilot.case_path(prepare_frozen_runtime.LIBCRCUTIL)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "logs").mkdir()
            (root / "logs/target-failure.log").write_bytes(
                pilot.reference_bytes(original / "logs/target-failure.log.gz"))
            shutil.copyfile(original / "manifest.json", root / "manifest.json")
            configs = []
            for profile, side in [("auto", "target"), ("native-750m", "target"), ("native-750m", "source")]:
                runtime = root / (profile + side)
                (runtime / "input").mkdir(parents=True)
                shutil.copytree(original / "config", runtime / "config")
                settings = runtime / "settings.json"
                prepare_frozen_runtime.prepare(root, runtime, settings, profile, side)
                build = pilot.read_json(runtime / "manifest.json")["build"]
                self.assertEqual(build["timeout_seconds"], 20200)
                self.assertFalse(list((runtime / "input").iterdir()))
                detail = pilot.read_json(settings)
                self.assertEqual(detail.pop("reproduction_conditions"), {} if profile == "auto" else {"cpus": "0.75"})
                self.assertEqual(detail.pop("runtime_profile"), profile)
                configs.append((detail, (runtime / build["buildconfig"]).read_bytes(),
                                (runtime / build["dependency_lock"]).read_bytes()))
            self.assertEqual(configs[0], configs[1])
            self.assertEqual(configs[1], configs[2])

    def test_historical_idle_cases_extend_validator_timeout_safety_budget(self):
        case_ids = [
            ("launchpad-noble-arm64-amd64-msolve-931635f4ebc2", 18866),
            ("launchpad-plucky-arm64-amd64-libcrcutil-df3791b75863", 20200),
            ("launchpad-oracular-arm64-amd64-python-pyppmd-2779251761a8", 18627),
            ("launchpad-resolute-amd64-arm64-sphde-591617b87ae9", 18845),
            ("launchpad-resolute-amd64-arm64-gir2pas-069f38ecdb7b", 18697),
        ]
        for case_id, expected_timeout in case_ids:
            with self.subTest(case=case_id), tempfile.TemporaryDirectory() as temp:
                original = pilot.case_path(case_id)
                root = Path(temp)
                case, runtime = root / "case", root / "runtime"
                (case / "logs").mkdir(parents=True)
                (runtime / "input").mkdir(parents=True)
                (case / "logs/target-failure.log").write_bytes(
                    pilot.reference_bytes(original / "logs/target-failure.log.gz")
                )
                shutil.copyfile(original / "manifest.json", case / "manifest.json")
                shutil.copytree(original / "config", runtime / "config")
                settings = root / "settings.json"

                prepare_frozen_runtime.prepare(case, runtime, settings)

                effective_manifest = pilot.read_json(runtime / "manifest.json")
                self.assertEqual(effective_manifest["build"]["timeout_seconds"], expected_timeout)


if __name__ == "__main__":
    unittest.main()
