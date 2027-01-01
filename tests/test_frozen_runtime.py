import json
import shlex
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import prepare_frozen_runtime
from collect_evidence import distinct_cores


class HistoricalTestRuntimeTests(unittest.TestCase):
    def test_buildd_keeps_recorded_path_after_switching_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "input").mkdir()
            cwd = "/build/demo-b24kZI/demo-1.2"
            prepare_frozen_runtime.launchpad_user_command(
                root, "dpkg-buildpackage -b", {"DEB_BUILD_OPTIONS": "parallel=4"}, directory=cwd)
            script = root / "input/buildbench-runtime"
            subprocess.run(["sh", "-n", script], check=True)
            text = script.read_text()
            self.assertIn("cd -P " + cwd + "\nexec runuser", text)
            self.assertIn('test "$(pwd -P)" = ' + cwd, text)
            self.assertIn("DEB_BUILD_OPTIONS=parallel=4", text)
            self.assertIn("exec dpkg-buildpackage -b", text)

    def test_recorded_build_path_validates_sbuild_header_and_unprivileged_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "input").mkdir()
            ref = root / "target.log"
            parse = prepare_frozen_runtime.recorded_build_path
            path = "build/foo-bar-Ak_Z4n/foo-bar-5.0~git.1+dfsg1"
            line = "I: NOTICE: Log filtering will replace '{}' with '<<PKGBUILDDIR>>'\n"
            for text in ("", line.format(path) * 2, line.format(path + "/.."),
                         line.format(path + ";true"), line.format(path.replace("foo-bar", "other"))):
                ref.write_text(text)
                with self.assertRaises(ValueError):
                    parse(ref, "foo-bar")
            ref.write_text(line.format(path))
            cwd = parse(ref, "foo-bar")
            self.assertEqual(cwd, "/" + path)
            inner = prepare_frozen_runtime.unprivileged_build_command(root, "dpkg-buildpackage -B", directory=cwd)
            outer = prepare_frozen_runtime.launchpad_path_command(root, cwd, inner)
            su = (root / "input/buildbench-runtime").read_text().splitlines()[-1]
            self.assertEqual(shlex.split(shlex.split(su)[-1])[:3], ["cd", cwd, "&&"])
            self.assertEqual(shlex.split(outer), ["/usr/src/packages/SOURCES/buildbench-path", cwd, inner])
            subprocess.run(["sh", "-n", root / "input/buildbench-path"], check=True)
            self.assertIn('test .. -ef /usr/src/packages', (root / "input/buildbench-path").read_text())

    def test_rocm_documentation_environment_requires_release_and_shared_tool(self):
        case = dict(case_id=prepare_frozen_runtime.HIPRAND, package=dict(name="hiprand", version="6.4.3-1~exp1"))
        tool = dict(package="python3-rocm-docs", version="1.31.1-3", arch="all",
                    sha256="652d8cc6d61d306020a11063d57df02dc73c2686791638d71d96c0e0ca6f7ebe")
        configure = prepare_frozen_runtime.rocm_documentation_env
        env = configure(case, [tool], "-b")
        self.assertEqual(env["rocm_data_versions"], "rocm:6.4.3")
        self.assertEqual(set(env), {"rocm_data_versions", "ROCM_DOCS_SKIP_UPDATE_THEME_CONFIGS",
                                    "google_site_verification"})
        with tempfile.TemporaryDirectory() as root:
            runtime = Path(root)
            (runtime / "input").mkdir()
            cmd = "dpkg-buildpackage --sanitize-env -b"
            entry = prepare_frozen_runtime.rocm_documentation_command(runtime, env, cmd)
            self.assertEqual(entry, "/usr/src/packages/SOURCES/buildbench-rocm-env " + cmd)
            process = subprocess.run([runtime / "input/buildbench-rocm-env", "sh", "-uc",
                                      'printf "%s|%s|%s|" "$rocm_data_versions" "$google_site_verification" "$1"; exit 17',
                                      "test", "two words"], capture_output=True, text=True)
            self.assertEqual((process.returncode, process.stdout), (17, "rocm:6.4.3||two words|"))
        for args in [(case, [tool], "-B"), (dict(case, case_id="other"), [tool], "-b"),
                     (case, [], "-b"), (case, [dict(tool, sha256="bad")], "-b")]:
            with self.assertRaises(ValueError):
                configure(*args)

    def test_native_tmpfs_keeps_command_and_parent_outside_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            (runtime / "input").mkdir()
            control = prepare_frozen_runtime.tmpfs_build_command
            with self.assertRaises(ValueError):
                control(runtime, "unmeasured", "false")
            command = "dpkg-buildpackage -us -uc -b -rfakeroot"
            self.assertEqual(control(runtime, prepare_frozen_runtime.LIBSELINUX, command),
                             "/usr/src/packages/SOURCES/buildbench-tree " + command)
            helper = runtime / "input/buildbench-tree"
            subprocess.run(["sh", "-n", helper], check=True)
            body = helper.read_text()
            self.assertIn("tree=/usr/src/packages/BUILD\n", body)
            self.assertLess(body.index("diff -qr"), body.index("mount --bind"))
            self.assertIn("trap cleanup EXIT", body)
            self.assertTrue(body.endswith('"$@"\n'))

    def test_setup_tool_requires_a_unique_diagnostic_omitted_declaration_and_lock(self):
        check = prepare_frozen_runtime.independent_tool
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "log"
            tools = {"gtk-doc-tools", "python3-pytest-runner"}
            log.write_text("Build-Depends-Indep: python3-pytest-runner\n")
            with self.assertRaises(ValueError):
                check(log, tools, tools)
            log.write_text("""Can't exec "gtkdocize": No such file or directory""")
            self.assertEqual(check(log, tools, tools), "gtk-doc-tools")
            for args in (([], tools), (tools, [])):
                with self.assertRaises(ValueError):
                    check(log, *args)
            log.write_text(log.read_text() + "\nCalledProcessError: pip 'wheel', 'pytest-runner'")
            with self.assertRaises(ValueError):
                check(log, tools, tools)

    def test_native_munit_seed_only_changes_the_logged_integration_invocation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "input").mkdir()
            reference = root / "log"
            line = "Running test suite with seed 0xdb5e5b3c...\n"
            for bad in ("", line * 2, line.replace("db5e", "0000")):
                reference.write_text(bad)
                with self.assertRaises(ValueError):
                    prepare_frozen_runtime.native_munit_seed(root, reference, "build")
            reference.write_text(line)
            cmd, seed = prepare_frozen_runtime.native_munit_seed(root, reference, "build")
            self.assertTrue(cmd.endswith(" build"))
            for name in ("integration-test", "raft-uv-integration-test", "unit-test"):
                tool = root / name
                tool.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 17\n')
                tool.chmod(0o755)
                run = subprocess.run([root / "input/buildbench-munit-seed", tool, "a b"],
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, 17)
                expected = ["--seed", seed] if name == "integration-test" else []
                self.assertEqual(run.stdout.splitlines(), ["a b"] + expected)

    def test_noble_paired_bootstrap_needs_both_locked_packages(self):
        check = prepare_frozen_runtime.paired_python_bootstrap
        cid = prepare_frozen_runtime.URWID
        deps = [dict(package=name) for name in ("libpython3.11-minimal", "libssl3t64")]
        self.assertTrue(check(cid, dict(dependencies=deps)))
        self.assertFalse(check(cid.replace("noble", "jammy"), dict(dependencies=deps)))
        for item in deps:
            self.assertFalse(check(cid, dict(dependencies=[item])))

    def test_two_cores_rejects_smt_siblings_and_unknown_placement(self):
        one = dict(cpu="0", core="0", socket="0", online="yes")
        two = dict(cpu=3, core=1, socket=0, online=True)
        for layout in ((0, 0, 1, 1), (0, 1, 0, 1), (0, 1, 2, 3)):
            self.assertTrue(distinct_cores({"cpus": [dict(two, cpu=i, core=core)
                                                      for i, core in enumerate(layout)]}))
        self.assertTrue(distinct_cores({"cpus": [one, two]}))
        for change in (dict(core=0), dict(core=None), dict(cpu=1), dict(socket=1),
                       dict(cpu=0), dict(online="no")):
            self.assertFalse(distinct_cores({"cpus": [one, dict(two, **change)]}))
        self.assertFalse(distinct_cores({}))

    def test_python_intbitset_uses_native_bootstrap_even_when_source_auto_skips_wrappers(self):
        # prepare() removes this pool's nonhistorical fallback wget while
        # source auto suppresses target-only replay wrappers. The engine
        # choice must remain independent of replay_case; otherwise bootstrap
        # still demands the package that was just removed.
        case_id = prepare_frozen_runtime.PYTHON_INTBITSET
        historical = {"jobs": 4, "mode": "-b", "packages": {}, "variants": {}}
        manifest = {
            "case_id": case_id,
            "build": {
                "jobs": 2,
                "mode": "-b",
                "buildconfig": "config/buildconfig",
                "dependency_lock": "config/dependency-lock.json",
                "dependency_dirs": ["deps-amd64", "deps-arm64"],
                "recipe": "input/intbitset.dsc",
                "timeout_seconds": 60,
            },
            "patch_policy": {},
        }
        original_read_json = prepare_frozen_runtime.read_json
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_dir = root / "case"
            runtime = root / "runtime"
            (case_dir / "logs").mkdir(parents=True)
            (case_dir / "logs/target-failure.log").write_text("", encoding="utf-8")
            (runtime / "config").mkdir(parents=True)
            (runtime / "input").mkdir()
            (runtime / "deps-amd64").mkdir()
            (runtime / "deps-arm64").mkdir()
            (runtime / "deps-amd64/wget.deb").write_bytes(b"test fixture")
            (runtime / "config/buildconfig").write_text(
                "buildengine: debootstrap\n", encoding="utf-8",
            )
            (runtime / "config/dependency-lock.json").write_text(json.dumps({
                "dependencies": [{
                    "package": "wget", "role": "bootstrap_fallback",
                    "version": "1.0", "arch": "amd64", "filename": "wget.deb",
                }],
                "dependency_count": 1,
            }), encoding="utf-8")
            settings_path = root / "runtime-settings.json"

            def fake_read_json(path):
                if Path(path).name == "manifest.json":
                    return manifest
                if Path(path).name == "cases.json":
                    return {case_id: historical}
                return original_read_json(path)

            with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json), \
                    patch.object(prepare_frozen_runtime, "build_flags", return_value=([], "test")), \
                    patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]), \
                    patch.object(prepare_frozen_runtime, "historical_limit", return_value=None), \
                    patch.object(prepare_frozen_runtime, "historical_package_time", return_value=None):
                prepare_frozen_runtime.prepare(
                    case_dir, runtime, settings_path, runtime_profile="auto", side="source",
                )

            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(settings["build_engine_override"], "none")
            self.assertIn("buildengine: none\n", (runtime / "config/buildconfig").read_text())
            lock = original_read_json(runtime / "config/dependency-lock.json")
            self.assertNotIn("wget", [item["package"] for item in lock["dependencies"]])
            self.assertFalse((runtime / "input/buildbench-runtime").exists())

    def test_buildd_requires_recorded_nonroot_identity_and_parallelism(self):
        header = """User Environment
----------------
DEB_BUILD_OPTIONS=parallel=8
HOME=/sbuild-nonexistent
LANG=C.UTF-8
LC_ALL=C.UTF-8
LOGNAME=buildd
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/games
SCHROOT_GID=2501
SCHROOT_GROUP=buildd
SCHROOT_UID=2001
SCHROOT_USER=buildd
SHELL=/bin/sh
TERM=unknown
USER=buildd
V=1
"""
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "build.log"
            log.write_text(header + "UNRELATED=value\n")
            env = prepare_frozen_runtime.launchpad_builder(log, 8)
            self.assertNotIn("UNRELATED", env)
            with self.assertRaises(ValueError):
                prepare_frozen_runtime.launchpad_builder(log, 4)
            log.write_text(header.replace("UID=2001", "UID=0"))
            with self.assertRaises(ValueError):
                prepare_frozen_runtime.launchpad_builder(log, 8)

    def test_upload_suite_requires_matching_launchpad_distribution(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "build.log"
            log.write_text("Distribution: oracular-proposed\nDistribution: unstable\n")
            self.assertEqual(prepare_frozen_runtime.launchpad_distribution(log, "oracular"), "oracular-proposed")
            with self.assertRaises(ValueError):
                prepare_frozen_runtime.launchpad_distribution(log, "questing")

    def test_lintian_keeps_binary_mode_and_uses_package_maintainer_on_both_sides(self):
        locked = {"dependencies": [{"package": "lintian"}]}
        for mode in ("-b", "-B"):
            flags = ["--sanitize-env", "-us", "-uc", mode, "-rfakeroot"]
            private = [*flags[:3], "-mLaunchpad Build Daemon <buildd@host-1.buildd>", *flags[3:]]
            self.assertEqual(prepare_frozen_runtime.replay_maintainer(private, locked), flags)
            self.assertEqual(prepare_frozen_runtime.replay_maintainer(private, {"dependencies": []}), private)
            public = [*flags, "-mMaintainer <person@example.org>"]
            self.assertEqual(prepare_frozen_runtime.replay_maintainer(public, locked), public)

    def test_prepare_applies_a_requested_catalogued_runtime_profile(self):
        historical = {
            "jobs": 4,
            "mode": "-b",
            "packages": {},
            "variants": {"fd-96": {"nofile": 96, "attempts": 2}},
        }
        manifest = {
            "case_id": prepare_frozen_runtime.COWSQL,
            "build": {
                "jobs": 2,
                "mode": "-b",
                "buildconfig": "config/buildconfig",
                "dependency_lock": "config/dependency-lock.json",
                "dependency_dirs": [],
                "recipe": "input/cowsql.dsc",
                "timeout_seconds": 60,
            },
            "patch_policy": {},
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_dir = root / "case"
            runtime = root / "runtime"
            (case_dir / "logs").mkdir(parents=True)
            (case_dir / "logs/target-failure.log").write_text("", encoding="utf-8")
            (runtime / "config").mkdir(parents=True)
            (runtime / "input").mkdir()
            (runtime / "config/buildconfig").write_text(
                "buildengine: debootstrap\n", encoding="utf-8",
            )
            (runtime / "config/dependency-lock.json").write_text(
                '{"dependencies": []}\n', encoding="utf-8",
            )
            settings_path = root / "runtime-settings.json"

            def fake_read_json(path):
                if Path(path).name == "manifest.json":
                    return manifest
                if Path(path).name == "cases.json":
                    return {prepare_frozen_runtime.COWSQL: historical}
                if Path(path).name == "case.json":
                    return {"platform": {"source_arch": "aarch64", "target_arch": "x86_64"}}
                return {"dependencies": []}

            with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json), \
                    patch.object(prepare_frozen_runtime, "build_flags", return_value=([], "test")), \
                    patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]), \
                    patch.object(prepare_frozen_runtime, "historical_limit", return_value=None), \
                    patch.object(prepare_frozen_runtime, "historical_package_time", return_value=None):
                prepare_frozen_runtime.prepare(
                    case_dir, runtime, settings_path, runtime_profile="fd-96",
                )

            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertEqual(settings["runtime_profile"], "fd-96")
            self.assertEqual(settings["reproduction_conditions"]["nofile"], 96)
            self.assertEqual(settings["reproduction_conditions"]["attempts"], 2)
            helper = (runtime / "input/buildbench-runtime").read_text(encoding="utf-8")
            self.assertIn("ulimit -n 96", helper)
            self.assertNotIn("ulimit -n 112", helper)

            # An independent native control must neither carry the descriptor
            # cap nor claim to reproduce the target scheduler configuration.
            (runtime / "input/buildbench-runtime").unlink()
            (runtime / "config/buildconfig").write_text("buildengine: debootstrap\n")
            with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json), \
                    patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                for profile in ("source-native-probe", "source-archive-native-probe",
                                "source-archive-mode-probe", "source-pins-mode-probe", "source-recipe-probe",
                                "source-setup-probe", "source-tmpfs-probe", "source-serial-probe",
                                "source-no-lto-probe", "source-ssl-dev-probe", "source-gnat-link-probe"):
                    with self.assertRaises(ValueError):
                        prepare_frozen_runtime.prepare(case_dir, runtime, settings_path, profile)
                prepare_frozen_runtime.prepare(case_dir, runtime, settings_path, "source-native-probe", "source")
            native = json.loads(settings_path.read_text())
            self.assertEqual(native["build_mode"], "-b")
            self.assertIn("omitted_target_probe", native)
            self.assertNotIn("nofile", native["reproduction_conditions"])
            self.assertNotIn("runtime_scheduler_perturbation", native)
            self.assertNotIn("ulimit -n", (runtime / "input/buildbench-runtime").read_text())

            # A source-side auto run is the control architecture for a target
            # experiment. It must not execute the target-only recorded-seed
            # wrapper even though the profile name stays auto.
            (runtime / "input/buildbench-runtime").unlink()
            (runtime / "config/buildconfig").write_text("buildengine: debootstrap\n")
            with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json), \
                    patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                prepare_frozen_runtime.prepare(case_dir, runtime, settings_path, "auto", "source")
            source_auto = json.loads(settings_path.read_text())
            self.assertIsNone(source_auto["runtime_scheduler_perturbation"])
            self.assertFalse((runtime / "input/buildbench-runtime").exists())
            self.assertEqual(source_auto["build_mode"], "-b")

            # The successful Launchpad arm64 build of cowsql used binary-arch
            # (-B), whereas the recorded failed amd64 target used -b.  The
            # explicit history profile follows that native log and retains its
            # provenance without weakening an auto run that already succeeds
            # under the target's exact invocation.
            (case_dir / "input").mkdir()
            (case_dir / "input/cowsql.dsc").write_text("Build-Depends: libc6\n")
            (runtime / "config/buildconfig").write_text("buildengine: debootstrap\n")
            with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json), \
                    patch.object(prepare_frozen_runtime, "build_flags",
                                 return_value=(["-us", "-uc", "-b", "-rfakeroot"], "test")), \
                    patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                prepare_frozen_runtime.prepare(
                    case_dir, runtime, settings_path, "source-history-auto", "source",
                )
            source_history = json.loads(settings_path.read_text())
            self.assertEqual(source_history["build_mode"], "-B")
            self.assertEqual(source_history["build_command_source"], "source_historical_log")
            self.assertIn("log_sha256", source_history["source_historical_build_mode"])
            self.assertEqual(source_history["reproduction_conditions"], {"build_user": "abuild"})
            self.assertNotIn("ulimit -n", (runtime / "input/buildbench-runtime").read_text())

            affinity = {"paired-native-cpu0": "0", "paired-native-cpu0-1": "0-1",
                        "paired-native-cpu0-2": "0-2", "paired-native-cpu0-serial": "0",
                        "paired-native-two-cores": "0,3", "paired-native-batch-cpu0": "0"}
            for profile in ("paired-native", "paired-native-2", "paired-native-4", "paired-native-one-cpu",
                            "paired-native-layout", "paired-native-batch", *affinity):
                settings_by_side = []
                for side in ("source", "target"):
                    if (runtime / "input/buildbench-runtime").exists():
                        (runtime / "input/buildbench-runtime").unlink()
                    (runtime / "config/buildconfig").write_text("buildengine: debootstrap\n")
                    manifest["build"]["jobs"] = 2
                    with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json), \
                            patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                        prepare_frozen_runtime.prepare(case_dir, runtime, settings_path, profile, side)
                    detail = json.loads(settings_path.read_text())
                    self.assertNotIn("omitted_target_probe", detail)
                    self.assertNotIn("nofile", detail["reproduction_conditions"])
                    self.assertEqual(detail["reproduction_conditions"].get("cpuset"),
                                     affinity.get(profile))
                    self.assertEqual(detail["reproduction_conditions"].get("cpus"),
                                     1 if profile == "paired-native-one-cpu" else None)
                    self.assertEqual(detail["target_recorded_jobs"], historical["jobs"])
                    jobs = {"paired-native-2": 2, "paired-native-4": 4, "paired-native-cpu0-serial": 1}
                    self.assertEqual(detail["historical_jobs"], jobs.get(profile, historical["jobs"]))
                    self.assertEqual(json.loads((runtime / "manifest.json").read_text())["build"]["jobs"],
                                     detail["historical_jobs"])
                    self.assertEqual("/usr/bin/chrt --batch 0 /usr/src/packages/SOURCES/" in
                                     (runtime / "config/buildconfig").read_text(),
                                     profile in {"paired-native-batch", "paired-native-batch-cpu0"})
                    if profile == "paired-native-layout":
                        arch = "aarch64" if side == "source" else "x86_64"
                        self.assertIn(f"/usr/bin/setarch {arch} -R /usr/src/packages/SOURCES/",
                                      (runtime / "config/buildconfig").read_text())
                    self.assertNotIn("ulimit -n", (runtime / "input/buildbench-runtime").read_text())
                    settings_by_side.append(detail)
                self.assertEqual(*settings_by_side)

    def test_prepare_rejects_a_runtime_profile_missing_from_case_catalog(self):
        historical = {"jobs": 4, "mode": "-b", "packages": {}, "variants": {}}
        manifest = {
            "case_id": prepare_frozen_runtime.COWSQL,
            "build": {
                "jobs": 2,
                "mode": "-b",
                "buildconfig": "config/buildconfig",
                "dependency_lock": "config/dependency-lock.json",
                "dependency_dirs": [],
                "recipe": "input/cowsql.dsc",
                "timeout_seconds": 60,
            },
            "patch_policy": {},
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_dir = root / "case"
            runtime = root / "runtime"
            (case_dir / "logs").mkdir(parents=True)
            (case_dir / "logs/target-failure.log").write_text("", encoding="utf-8")
            (runtime / "config").mkdir(parents=True)
            (runtime / "input").mkdir()
            (runtime / "config/buildconfig").write_text(
                "buildengine: debootstrap\n", encoding="utf-8",
            )
            (runtime / "config/dependency-lock.json").write_text(
                '{"dependencies": []}\n', encoding="utf-8",
            )

            def fake_read_json(path):
                if Path(path).name == "manifest.json":
                    return manifest
                if Path(path).name == "cases.json":
                    return {prepare_frozen_runtime.COWSQL: historical}
                return {"dependencies": []}

            with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json):
                with self.assertRaisesRegex(ValueError, "unknown runtime profile"):
                    prepare_frozen_runtime.prepare(
                        case_dir, runtime, root / "runtime-settings.json",
                        runtime_profile="missing",
                    )

    def test_prepare_applies_urwid_variant_to_frozen_build_command(self):
        historical = {
            "jobs": 4,
            "mode": "-b",
            "packages": {},
            "variants": {"historical-test-order": {"urwid_test_order": True}},
        }
        manifest = {
            "case_id": prepare_frozen_runtime.URWID,
            "build": {
                "jobs": 4,
                "mode": "-b",
                "buildconfig": "config/buildconfig",
                "dependency_lock": "config/dependency-lock.json",
                "dependency_dirs": [],
                "recipe": "input/urwid_2.1.2-4.1.dsc",
                "timeout_seconds": 60,
            },
            "patch_policy": {},
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_dir = root / "case"
            runtime = root / "runtime"
            (case_dir / "logs").mkdir(parents=True)
            (case_dir / "logs/target-failure.log").write_text("", encoding="utf-8")
            (runtime / "config").mkdir(parents=True)
            (runtime / "input").mkdir()
            (runtime / "config/buildconfig").write_text(
                "buildengine: debootstrap\n", encoding="utf-8",
            )
            (runtime / "config/dependency-lock.json").write_text(
                '{"dependencies": []}\n', encoding="utf-8",
            )
            settings_path = root / "runtime-settings.json"

            def fake_read_json(path):
                if Path(path).name == "manifest.json":
                    return manifest
                if Path(path).name == "cases.json":
                    return {prepare_frozen_runtime.URWID: historical}
                return {"dependencies": []}

            with patch.object(prepare_frozen_runtime, "read_json", side_effect=fake_read_json), \
                    patch.object(prepare_frozen_runtime, "build_flags",
                                 return_value=([], "test")), \
                    patch.object(prepare_frozen_runtime, "historical_limit", return_value=None), \
                    patch.object(prepare_frozen_runtime, "historical_package_time", return_value=None):
                prepare_frozen_runtime.prepare(case_dir, runtime, settings_path)

            buildconfig = (runtime / "config/buildconfig").read_text(encoding="utf-8")
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertIn(
                "PYTHONPATH=/usr/src/packages/SOURCES",
                buildconfig,
            )
            self.assertTrue(settings["reproduction_conditions"]["urwid_test_order"])
            self.assertTrue((runtime / "input/sitecustomize.py").is_file())
            self.assertFalse((runtime / "input/buildbench-urwid-test-order").exists())

            for side in ("target", "source"):
                (runtime / "config/buildconfig").write_text("buildengine: debootstrap\n")
                (runtime / "input/sitecustomize.py").unlink()
                lock = {"dependencies": [
                    dict(package=name, version="1", arch="amd64")
                    for name in ("libpython3.11-minimal", "libssl3t64")
                ]}
                def paired_json(path):
                    return lock if Path(path).name == "dependency-lock.json" else fake_read_json(path)
                with patch.object(prepare_frozen_runtime, "read_json", side_effect=paired_json), \
                        patch.object(prepare_frozen_runtime, "build_flags", return_value=([], "test")), \
                        patch.object(prepare_frozen_runtime, "select_historical_versions", return_value=[]):
                    prepare_frozen_runtime.prepare(case_dir, runtime, settings_path, "historical-test-order", side)
                settings = json.loads(settings_path.read_text())
                self.assertEqual(settings["build_engine_override"], "none")
                self.assertTrue((runtime / "input/sitecustomize.py").is_file())


if __name__ == "__main__":
    unittest.main()
