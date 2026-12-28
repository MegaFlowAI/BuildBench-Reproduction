import contextlib
import gzip
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_failure_log as compare
import check_baseline
import frozen_release
import pilot
import prepare_frozen_runtime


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

        self.lines[self.lines.index("client/execSql")] = "cluster/restart"
        self.lines[self.lines.index("disk_mode=0 [ ERROR ]")] = (
            "num_records=256, disk_mode=1 [ ERROR ]")
        verdict = self.run_verdict()
        self.assertEqual(verdict["status"], "mismatch")
        self.assertFalse(verdict["dqlite_failure_sites"]["matched"])
        self.assertEqual(verdict["dqlite_failure_sites"]["replay"][0]["parameters"],
                         "num_records=256, disk_mode=1")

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
                  "target_arch": "aarch64", "build_exit_code": -13}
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
                  "target_arch": "x86_64", "build_exit_code": -13}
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

    def test_libcrcutil_idle_matches_progress_not_machine_benchmark_values(self):
        header = ", MemSpeed, Byte, ByteUnrolled, ByteWord, Word, Blockword, Multiword,, BestTime, BestMethod"
        self.ref.write_text(header + "\n4, 3.060, 5.819\n8, 1.325, 2.273\n16, 0.711, 1.200\n"
                            "E: Build killed with signal TERM after 150 minutes of inactivity\n")
        replay = self.root / "libcrcutil-replay.log"
        replay.write_text("dpkg-buildpackage: info: host architecture amd64\n" + header +
                          "\n4, 2.826, 5.048\n8, 1.333, 2.223\n16, 0.672, 1.933\n")
        result = {"status": "timeout", "timed_out": True, "duration_seconds": 14400,
                  "target_arch": "x86_64", "build_exit_code": -13}
        verdict = compare.compare_idle_timeout(self.ref, replay, result, 1, {}, case_id=compare.LIBCRCUTIL)
        self.assertEqual(verdict["category"], "historical_failure_reproduced")
        self.assertEqual(verdict["benchmark_progress"], {"official": (4, 8, 16),
                                                          "replay": (4, 8, 16)})
        replay.write_text(replay.read_text().replace("16, 0.672", "32, 0.672"))
        self.assertEqual(compare.compare_idle_timeout(self.ref, replay, result, 1, {},
                                                       case_id=compare.LIBCRCUTIL)["category"], "timeout")

    def test_gnome_shell_signature_requires_assertion_in_failed_test(self):
        official = [
            "13/15 gnome-shell:shell / closeWithActiveWindows FAIL exit status 1",
            "test:         gnome-shell:shell / closeWithActiveWindows",
            "GLib-CRITICAL: g_hash_table_iter_next: assertion "
            "'ri->version == ri->hash_table->version' failed",
        ]
        warning_only = official[:2] + ["FileNotFoundError: wireplumber"]
        self.assertTrue(compare.gnome_shell_failure_signature(official)["close_test_glib_assertion"])
        self.assertFalse(compare.gnome_shell_failure_signature(warning_only)["close_test_glib_assertion"])

    def test_inetutils_signature_keeps_root_error_and_test_counts(self):
        official = ["FAIL: libls.sh", 'Failed to disable sorting with "-f".',
                    "# TOTAL: 16", "# PASS: 10", "# SKIP: 5", "# FAIL: 1", "# ERROR: 0"]
        actual = official.copy()
        self.assertEqual(compare.inetutils_failure_signature(official),
                         compare.inetutils_failure_signature(actual))
        actual[1] = "Failed to reverse sorting with -r."
        self.assertNotEqual(compare.inetutils_failure_signature(official),
                            compare.inetutils_failure_signature(actual))
        actual = official.copy()
        actual[3] = "# PASS: 9"
        self.assertNotEqual(compare.inetutils_failure_signature(official),
                            compare.inetutils_failure_signature(actual))


class InputTests(unittest.TestCase):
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
            self.assertIn("Substitute: dsc:build_cmd rm -f /usr/bin/wget && dpkg-buildpackage", config)
            self.assertEqual(pilot.read_json(settings)["omitted_nonhistorical_fallback"]["package"], "wget")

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
                settings = root / "settings.json"
                prepare_frozen_runtime.prepare(case, runtime, settings)
                effective = pilot.read_json(settings)
                config = next((runtime / "config").glob("*buildconfig")).read_text()
                self.assertEqual(effective["build_engine_override"], "none")
                self.assertIn("buildengine: none", config)
                self.assertEqual(pilot.read_json(runtime / "config/dependency-lock.json"), original_lock)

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

    def test_qtcontacts_affinity_probe_keeps_source_and_dependencies(self):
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
            self.assertEqual(effective["reproduction_conditions"]["attempts"], 3)
            self.assertEqual(effective["reproduction_conditions"]["cpuset"], "0-1")
            self.assertNotIn("cpus", effective["reproduction_conditions"])
            self.assertEqual(effective["runtime_scheduler_probe"]["profile"], "cpuset-0-1")
            self.assertIsNone(effective["runtime_scheduler_perturbation"])
            self.assertFalse((runtime / "input/buildbench-qtcontacts-race.cpp").exists())
            self.assertFalse((runtime / "input/buildbench-runtime").exists())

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

    def test_html_lto_links_are_synchronized_without_source_edit(self):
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
            helper = (runtime / "input/buildbench-runtime").read_text()
            effective = pilot.read_json(settings)
            self.assertIn("first cexport linker waiting for peer", helper)
            self.assertIn("BUILD_BENCH_ATTEMPT", helper)
            self.assertIn("delay=0.010", helper)
            self.assertIn("delay=0.060", helper)
            self.assertIn("-B/tmp/buildbench-html-tools/", helper)
            self.assertIn("without changing package sources",
                          effective["runtime_scheduler_perturbation"])

    def test_frozen_runner_exports_attempt_number(self):
        runner = (Path(__file__).resolve().parents[1] / "scripts/run_frozen_case.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn('attempt_number=${label#baseline-}', runner)
        self.assertIn('-e BUILD_BENCH_ATTEMPT="$attempt_number"', runner)

    def test_mlmmj_test_fixture_patch_is_recorded(self):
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
            self.assertIn("ATF_TC_BODY(mod_get_addr_type, tc)", (runtime / "input/buildbench-runtime").read_text())
            self.assertIn("initialize ml.dir", pilot.read_json(settings)["runtime_source_patch"])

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

    def test_html_lto_race_accepts_both_corruption_outcomes(self):
        official = [
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "lto1: internal compiler error: resolution sub id 0x1 not in object file",
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "lto-wrapper: fatal error: gcc returned 1 exit status",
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
        self.assertTrue(actual["matched"])
        self.assertEqual(actual["outcome"], "lto_debug_info_corruption")

    def test_html_lto_race_accepts_partial_executable_etxtbsy(self):
        replay = [
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            '[buildbench-html] first cexport linker waiting for peer',
            '[buildbench-html] second cexport linker delay 0.020s on attempt 3',
            './cexport -I. -I. -Wdate-time -D_FORTIFY_SOURCE=3 -c "gcc -E" <dtd.c >dtd.e',
            "/bin/bash: line 1: ./cexport: Text file busy",
            "make[1]: *** [Makefile:3108: dtd.e] Error 126",
        ]
        race = compare.html_lto_race_signature(replay)
        self.assertTrue(race["matched"])
        self.assertEqual(race["concurrent_cexport_links"], 2)
        self.assertEqual(race["outcome"], "cexport_text_file_busy")

        # The outcome token alone is not enough: the two concurrent cexport
        # links must actually be present in the log.
        race_without_concurrent_links = compare.html_lto_race_signature(
            [line for line in replay if " -o cexport " not in line]
        )
        self.assertFalse(race_without_concurrent_links["matched"])
        self.assertIsNone(race_without_concurrent_links["outcome"])

    def test_html_lto_match_requires_the_official_failure_mode(self):
        official = compare.html_lto_race_signature([
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "lto1: internal compiler error: resolution sub id 0x1 not in object file",
            "lto-wrapper: fatal error: gcc returned 1 exit status",
        ])
        same_failure = compare.html_lto_race_signature([
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "lto1: internal compiler error: resolution sub id 0x2 not in object file",
            "lto-wrapper: fatal error: gcc returned 1 exit status",
        ])
        different_failure = compare.html_lto_race_signature([
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "gcc -flto=auto -o cexport cexport.o -lcurl",
            "./cexport: Text file busy",
        ])
        self.assertTrue(compare.html_lto_same_failure(official, same_failure))
        self.assertFalse(compare.html_lto_same_failure(official, different_failure))

    def test_eztrace_requires_mpich_timeout_without_archive_collision(self):
        common = [
            "2: [OTF2] src/OTF2_Archive.c:2137: error: Parameter value out of range: Invalid archive handle!",
            "\t  6 - mpi_tests (Failed)",
        ]
        official = compare.eztrace_failure_signature([
            " 9/21 Test  #9: mpi_tests ........................***Timeout 1500.10 sec",
            "Test project /build/build-openmpi",
            *common,
        ])
        replay = compare.eztrace_failure_signature([
            " 9/21 Test  #9: mpi_tests ........................***Failed    2.21 sec",
            "[OTF2] src/otf2_archive_int.c:3948: error: File does already exist: Could not create archive trace directory!",
            "Test project /build/build-openmpi",
            *common,
        ])
        self.assertTrue(official["mpich_test9_timeout"])
        self.assertTrue(official["openmpi_invalid_archive"])
        self.assertFalse(official["archive_directory_collision"])
        self.assertFalse(replay["mpich_test9_timeout"])
        self.assertTrue(replay["archive_directory_collision"])
        self.assertNotEqual(official, replay)

    def test_fenics_doxygen_rule_must_exit_one_not_134(self):
        failure = [
            "error: Failed to extract bounding box from generated diagram file "
            "/build/cpp/doc/latex/d2/d97/"
            "classdolfinx_1_1io_1_1FidesWriter__inherit__graph.pdf",
            " (warning treated as error, aborting now)",
        ]
        rule = "make[1]: *** [debian/rules:168: override_dh_auto_install-indep] Error "
        self.assertTrue(compare.fenics_doxygen_signature([*failure, rule + "1"]))
        self.assertFalse(compare.fenics_doxygen_signature([
            *failure, "terminate called after throwing an instance of 'std::bad_alloc'",
            rule + "134",
        ]))
        self.assertEqual(compare.fenics_unexpected_termination(failure), {
            "uncaught_exception": False, "bad_alloc": False, "core_dump": False,
        })
        self.assertEqual(compare.fenics_unexpected_termination([
            "terminate called after throwing an instance of 'std::bad_alloc'",
            "Aborted (core dumped)",
        ]), {"uncaught_exception": True, "bad_alloc": True, "core_dump": True})

    def test_grub2_signed_uses_frozen_signed_block_and_historical_apt_package(self):
        cid = "launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1"
        original = pilot.case_path(cid)
        records = pilot.read_json(Path(__file__).resolve().parents[1] / "cases/recovered-packages.json")
        recovered = [item for item in records if item["package"] == "grub2-common" and cid in item["cases"]]
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["version"], "2.04-1ubuntu26.11")
        self.assertEqual(recovered[0]["architecture"], "amd64")
        self.assertEqual(recovered[0]["bytes"], 590400)
        self.assertEqual(recovered[0]["sha256"],
                         "e1f42780f24dc81d614f6085957d18cd3c6ff9569af30e9c77358a5add73c5ee")
        self.assertEqual(frozen_release.GRUB2_SIGNATURE_ASSET["file"],
                         "grub2-focal-updates-uefi-2.04-1ubuntu44.tar.gz")
        self.assertEqual(frozen_release.GRUB2_SIGNATURE_ASSET["bytes"], 3135070)
        self.assertEqual(frozen_release.GRUB2_SIGNATURE_ASSET["sha256"],
                         "e0f26e07effe1800c66b3c2f8c70b2c6a198edef4e55f118b73d49940b8e7f77")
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
            (runtime / "input/buildbench-grub2-uefi.tar.gz").write_bytes(b"archive fixture")
            settings = root / "settings.json"
            prepare_frozen_runtime.prepare(case, runtime, settings)
            effective = pilot.read_json(settings)
            wrapper = (runtime / "input/buildbench-runtime").read_text(encoding="utf-8")
            self.assertIn("cp /usr/src/packages/SOURCES/buildbench-grub2-download-signed ./download-signed",
                          wrapper)
            self.assertIn("exec dpkg-buildpackage", wrapper)
            downloader = (runtime / "input/buildbench-grub2-download-signed").read_text(encoding="utf-8")
            self.assertIn("buildbench-grub2-uefi.tar.gz", downloader)
            self.assertIn("sha256sum --check", downloader)
            self.assertEqual(effective["runtime_signature_assets"]["asset"],
                             "grub2-focal-updates-uefi-2.04-1ubuntu44.tar.gz")
            self.assertNotIn("runtime_source_patch", [k for k, v in effective.items() if v])

            # Missing archive must fail before the long build starts.
            (runtime / "input/buildbench-grub2-uefi.tar.gz").unlink()
            (runtime / "input/buildbench-runtime").unlink()
            (runtime / "input/buildbench-grub2-download-signed").unlink()
            with self.assertRaisesRegex(ValueError, "Missing frozen GRUB UEFI signature archive"):
                prepare_frozen_runtime.prepare(case, runtime, settings)

    def test_grub2_signed_fetch_stages_hash_verified_release_asset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_root, work = root / "case", root / "work"
            (case_root / "source/input").mkdir(parents=True)
            work.mkdir()
            archive = work / frozen_release.GRUB2_SIGNATURE_ASSET["file"]
            archive.write_bytes(b"signed block fixture")
            with patch.object(frozen_release, "download", return_value=archive) as download:
                frozen_release.recover_signed_assets(frozen_release.GRUB2_SIGNED, case_root, work)
            download.assert_called_once_with(frozen_release.GRUB2_SIGNATURE_ASSET, work,
                                             frozen_release.GRUB2_SIGNATURE_ASSET["file"])
            self.assertEqual((case_root / "source/input/buildbench-grub2-uefi.tar.gz").read_bytes(),
                             b"signed block fixture")
            provenance = pilot.read_json(work / "signed-asset-recoveries.json")
            self.assertEqual(provenance[0]["target"], "source/input/buildbench-grub2-uefi.tar.gz")
            with patch.object(frozen_release, "download") as download:
                frozen_release.recover_signed_assets("another-case", case_root, work)
            download.assert_not_called()

    def test_grub2_signed_cmp_signature_accepts_coreutils_byte_or_char_at_same_offset(self):
        command = "cmp current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi"
        tail = [
            "make[1]: *** [Makefile:27: check] Error 1",
            "dh_auto_test: error: make -j1 check returned exit code 2",
        ]
        official = [
            command,
            "current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi differ: byte 162, line 2",
            *tail,
        ]
        replay = [
            command,
            "current/grubx64.efi /usr/lib/grub/x86_64-efi/monolithic/grubx64.efi differ: char 162, line 2",
            *tail,
        ]
        self.assertTrue(compare.grub2_signed_cmp_signature(official)["matched"])
        self.assertTrue(compare.grub2_signed_cmp_signature(replay)["matched"])
        wrong_offset = list(replay)
        wrong_offset[1] = wrong_offset[1].replace("162", "163")
        self.assertFalse(compare.grub2_signed_cmp_signature(wrong_offset)["matched"])
        missing_command = replay[1:]
        self.assertFalse(compare.grub2_signed_cmp_signature(missing_command)["matched"])


if __name__ == "__main__":
    unittest.main()
