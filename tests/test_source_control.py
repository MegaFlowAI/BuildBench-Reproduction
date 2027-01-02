import gzip
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pair_controls import assess, build_command, diagnostic_counts, native_audit, profile_digest, verified_rebuild
from collect_evidence import source_diagnostics
from source_control import install, install_rebuilt, inventory, rebuilt_pins, require_shared, revision_binary, shared_toolchains
from rebuild_pins import PLANS, build_recipe, recipe_for, source_files
from source_control import check_native_pool, full_build_pins, logged_siblings, pool_digest, setup_pool
from fix_frozen_case import make_stub
from pilot import case_path, read_json
from source_control import (archive_probe, common_archive, exact_repairs, kinetic_ghc_pins,
                            nearest_native_version, native_edges, plan, pool_pins,
                            save, source_archive_fallback)


class Controls(unittest.TestCase):
    @unittest.skipUnless(shutil.which("bash"), "requires bash")
    def test_dependency_compiler_environments_are_isolated(self):
        script = (Path(__file__).resolve().parents[1] / "scripts/rebuild_pins.sh").read_text()
        setup = script.split("    cd src\n", 1)[1].split("    if dpkg-buildpackage", 1)[0]
        probe = r"""
        set -eu
        sleep() { return 1; }  # No background progress loop for this environment-only test.
        dpkg-buildflags() {
            if [[ ${DEB_BUILD_MAINT_OPTIONS:-} == hardening=-all* ]]; then
                local key=DEB_${2}_STRIP
                if [[ ${!key:-} == -mbranch-protection=none ]]; then
                    echo -O2
                else
                    echo -O2 -mbranch-protection=none
                fi
            else
                echo "-O2 ${DEB_CFLAGS_APPEND:-}"
            fi
        }
        """ + setup + r"""
        echo "${DEB_CFLAGS_APPEND:-}|${DEB_CFLAGS_STRIP:-}|${CMAKE_TOOLCHAIN_FILE:-}"
        """
        hip = "-D__HIP_ENABLE_PCH=OFF"
        for control, expected in [("default", "||"), (hip, "||./hip-options.cmake"),
                                  ("native-gcc12-c-cxx", "||"),
                                  ("native-gcc14-c-cxx", "||"),
                                  ("native-gcc14-j4-c-cxx", "||"),
                                  ("strip-target-mbranch-protection-none", "|-mbranch-protection=none|"),
                                  ("-mno-outline-atomics", "-mno-outline-atomics||")]:
            with self.subTest(control=control), tempfile.TemporaryDirectory() as tmp:
                result = subprocess.run([shutil.which("bash"), "-c", probe, "--", "4", control],
                                        cwd=tmp, env={"HOME": "."}, capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout.splitlines()[-1], expected)
                self.assertEqual((Path(tmp) / "hip-options.cmake").exists(), control == hip)
                if control.startswith("native-gcc"):
                    self.assertIn("nostrap", result.stdout)
                    self.assertNotIn("nocheck", result.stdout)
                    self.assertEqual("NJOBS_TESTS=-j4" in result.stdout, control == "native-gcc14-j4-c-cxx")

    def test_plucky_gcc14_rebuilds_use_the_original_snapshot_and_version(self):
        cases = read_json(Path(__file__).resolve().parents[1] / "cases.json")
        for cid, rev in [("launchpad-plucky-arm64-amd64-opentelemetry-cpp-f8f80a84f833", 10),
                         ("launchpad-plucky-arm64-amd64-python-apt-f8750ff50ddf", 15)]:
            plan = PLANS[recipe_for(cases[cid])]
            self.assertEqual(plan["snapshot"], cases[cid]["snapshot"])
            self.assertEqual(plan["version"], f"14.2.0-{rev}ubuntu1")
            self.assertEqual(len(set(plan["pins"])), 20)
            self.assertEqual(plan["compiler_control"], "native-gcc14-j4-c-cxx" if rev == 10 else "native-gcc14-c-cxx")

    def test_kinetic_upload_verifies_both_archives_against_the_pinned_dsc(self):
        from hashlib import sha256
        plan = PLANS["gcc12kinetic"].copy()
        self.assertEqual(len(set(plan["pins"])), 17)
        cases = read_json(Path(__file__).resolve().parents[1] / "cases.json")
        for case in ("launchpad-kinetic-arm64-amd64-haskell-language-c99-26e249005402",
                     "launchpad-kinetic-arm64-amd64-haskell-lift-type-cf0a729ae586"):
            self.assertEqual(recipe_for(cases[case]), "gcc12kinetic")
        files = {n: n.encode() for n in plan["librarian"] if not n.endswith(".dsc")}
        dsc = ("Source: gcc-12\nVersion: 12.1.0-7ubuntu1\nChecksums-Sha256:\n" +
               "".join(f" {sha256(b).hexdigest()} {len(b)} {n}\n" for n, b in files.items())).encode()
        plan["sha256"] = sha256(dsc).hexdigest()
        files["gcc-12_12.1.0-7ubuntu1.dsc"] = dsc
        def fetch(cmd, check):
            self.assertTrue(check)
            path = Path(cmd[-1])
            self.assertEqual(cmd[-3], f"https://launchpadlibrarian.net/{plan['librarian'][path.name]}/{path.name}")
            path.write_bytes(files[path.name])
        with tempfile.TemporaryDirectory() as tmp, patch("rebuild_pins.subprocess.run", side_effect=fetch):
            root = Path(tmp)
            source_files(plan, root / "valid")
            self.assertEqual(len((root / "valid/SHA256SUMS").read_text().splitlines()), 3)
            for i, name in enumerate(files):
                with patch.dict(files, {name: b"wrong"}), self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    source_files(plan, root / str(i))

    def test_locked_native_run_keeps_missing_version_and_original_command(self):
        from source_control import prepare
        cid = "launchpad-focal-arm64-amd64-python-biopython-46662840e6ac"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "input").mkdir()
            (root / "ubuntu-amd64").mkdir()
            save(root / "case.json", dict(case_id=cid, platform=dict(
                source_arch="aarch64", target_arch="x86_64", series="focal")))
            save(root / "manifest.json", {"build": dict(architecture="x86_64",
                dependency_dirs=["ubuntu-amd64"], dependency_lock="lock", buildconfig="config")})
            save(root / "lock", dict(case_id=cid, target_arch="x86_64", dependencies=[
                dict(package="libfabric1", version="1.6.2-3", arch="amd64", filename="fabric.deb")]))
            save(root / "runtime-settings.json", dict(runtime_profile="paired-native-locked",
                                                     reproduction_conditions={}))
            config = root / "config"
            config.write_text("Substitute: dsc:build_cmd dpkg-buildpackage -us -uc -b -rfakeroot\n")
            with patch("source_control.platform.machine", return_value="aarch64"), \
                 patch("source_control.frozen_cases", return_value={}), \
                 patch("source_control.acquire", return_value=None), \
                 patch("source_control.source_archive_fallback") as fallback:
                prepare(root, root, root)
                fallback.assert_not_called()
            evidence = read_json(root / "source-dependencies.json")
            self.assertEqual(evidence["unresolved"], [["libfabric1", "1.6.2-3"]])
            self.assertEqual(evidence["exceptions"], [])
            install(root, root, root)
            self.assertNotIn("Required:", config.read_text())
            self.assertIn("buildbench-inventory dpkg-buildpackage -us -uc -b -rfakeroot", config.read_text())
            self.assertIn("${Architecture}", (root / "input/buildbench-inventory").read_text())

    def test_native_emulator_exception_distinguishes_target_profile(self):
        from source_control import target_emulator_exception
        cid = "launchpad-focal-arm64-amd64-python-biopython-46662840e6ac"
        for profile in ("auto", "source-history-auto", "source-native-probe"):
            self.assertTrue(target_emulator_exception(cid, dict(runtime_profile=profile)))
        for profile in ("paired-native", "paired-native-locked", "paired-native-buildd-path"):
            self.assertFalse(target_emulator_exception(cid, dict(runtime_profile=profile)))

    def test_path_control_installs_common_qt_pins_and_records_architecture(self):
        cid = "launchpad-oracular-arm64-amd64-qtorganizer-eds-3a12a7097a09"
        pins = {"dmidecode": "3.6-1", "libpciaccess0": "0.17-3build1"}
        for arch in ("amd64", "arm64"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "input").mkdir()
                save(root / "case.json", {"case_id": cid})
                save(root / "manifest.json", {"build": {"dependency_lock": "lock", "buildconfig": "config"}})
                save(root / "runtime-settings.json", {"recorded_build_directory": "/build/test/qt"})
                save(root / "lock", {"case_id": cid, "dependencies": [
                    dict(package=k, version=v, arch=arch) for k, v in pins.items()]})
                config = root / "config"
                config.write_text("Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-path /build/test/qt dpkg-buildpackage -b\n")
                install(root, root, root)
                self.assertEqual(read_json(root / "runtime-settings.json")["shared_install"], pins)
                self.assertIn("Required: dmidecode libpciaccess0\n", config.read_text())
                self.assertIn("buildbench-inventory /usr/src/packages/SOURCES/buildbench-path", config.read_text())
                self.assertIn("${Architecture}", (root / "input/buildbench-inventory").read_text())

    def test_setup_control_must_follow_the_frozen_parent_and_cannot_replace_other_packages(self):
        controls = read_json(Path(__file__).resolve().parents[1] / "scripts/setup-pins.json")
        spec, = controls.values()
        parent = dict(package=spec["base"], version=spec["base_version"])
        old = dict(package=spec["tool"], filename="old.deb", sha256=spec["before_sha256"], arch="all")
        extra = next(row for row in spec["packages"] if row["package"] != old["package"] and "original" not in row)
        previous = [dict(package=p["package"], filename=p["package"]+".deb", arch="all", sha256=p["original"])
                    for p in spec["packages"] if "original" in p]
        with tempfile.TemporaryDirectory() as tmp, patch("source_control.digest", side_effect=lambda p: p.read_text()), \
                patch("source_control.acquire_indexed") as get, patch("source_control.fields") as metadata:
            path = Path(tmp)
            for row in [old, *previous]:
                (path / row["filename"]).write_text(row["sha256"])
            def run(rows):
                return setup_pool(spec, spec["snapshot"], rows, path, set())
            with self.assertRaises(ValueError):
                run([old, dict(parent, version="other"), *previous])
            with self.assertRaises(ValueError):
                run([old, parent, extra, *previous])
            get.assert_not_called()
            get.side_effect = lambda name, version, pin, *_: dict(package=name, version=version,
                                                                   filename=name, sha256=pin["SHA256"])
            metadata.return_value = {"Depends": "other"}
            with self.assertRaises(ValueError):
                run([old, parent, *previous])
            self.assertTrue((path / "old.deb").exists())
            metadata.return_value = {"Depends": f"{parent['package']} (= {parent['version']})"}
            rows = [old, parent, *previous]
            changes = run(rows)
            self.assertIn(parent, rows)
            self.assertNotIn(old, rows)
            self.assertEqual(len(changes["archive_replacements"]), len(previous) + 1)
            self.assertEqual(len(changes["shared_pool_additions"]), len(spec["packages"]) - 1 - len(previous))

    def test_hip_installation_is_required_before_both_native_builds(self):
        plan = build_recipe(PLANS["hip57"], "paired-builder-rebuild")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "input").mkdir()
            path = root / "buildconfig"
            path.write_text("Substitute: dsc:build_cmd dpkg-buildpackage -b\n")
            records = [dict(package="libamdhip64-5", version="5.7.1-3")]
            with self.assertRaisesRegex(ValueError, "exact pins"):
                install_rebuilt(plan, [], root, path)
            with self.assertRaisesRegex(ValueError, "outside"):
                install_rebuilt(dict(plan, require_installed=["other"]), records, root, path)
            settings = install_rebuilt(plan, records, root, path)
            self.assertEqual(settings["shared_install"], {"libamdhip64-5": "5.7.1-3"})
            self.assertRegex(settings["inventory_sha256"], r"^[a-f0-9]{64}$")
            self.assertIn("Required: libamdhip64-5\n", path.read_text())
            self.assertIn("buildbench-inventory dpkg-buildpackage -b", path.read_text())

    def test_count_audit_preserves_extra_repetitions_and_missing_evidence(self):
        raw = dict(status="matched", reference_diagnostics=1, replay_diagnostics=1,
                   missing_diagnostics={}, extra_diagnostics=0)
        self.assertTrue(diagnostic_counts(raw)["diagnostic_equal"])
        self.assertFalse(diagnostic_counts(dict(raw, extra_diagnostics=6))["diagnostic_equal"])
        for key in (None, "thread_priority_failure_chain"):
            full = dict(historical_full_diagnostics={"a": 2, "b": 1},
                        replay_full_diagnostics={"a": 1, "b": 2})
            counts = diagnostic_counts({**raw, **({key: full} if key else full)})
            self.assertFalse(counts["diagnostic_equal"])
            self.assertEqual((counts["diagnostic_missing"], counts["diagnostic_extra"]), (1, 1))
        for evidence in ({}, {"diagnostic_scope": "complete_gtest_summary"},
                         dict(raw, reference_diagnostics=0, replay_diagnostics=0)):
            self.assertIsNone(diagnostic_counts(evidence)["diagnostic_equal"])

    def test_packaging_revision_keeps_upstream_and_checks_native_digest(self):
        plan = dict(package="libfoo", source="foo", before="1.2-1", after="1.2-2",
                    binary_sha256={"amd64": "a"*64, "arm64": "b"*64}, snapshot="20250105T140318Z")
        with patch("source_control.acquire") as get:
            with self.assertRaises(ValueError):
                revision_binary(dict(plan, after="1.3-1"), "arm64", Path("."), set())
            get.assert_not_called()
            get.return_value = ({"sha256": "a"*64}, "archive")
            with self.assertRaises(ValueError):
                revision_binary(plan, "arm64", Path("."), set())
            self.assertEqual(revision_binary(plan, "amd64", Path("."), set()), get.return_value)
            get.assert_called_with(("libfoo", "1.2-2"), None, "amd64", Path("."), plan["snapshot"],
                                   {"a"*64}, set(), "foo")

    @unittest.skipUnless(shutil.which("dpkg-query"), "requires dpkg")
    def test_inventory_passes_original_arguments_and_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = Path(temp)
            (runtime / "input").mkdir()
            config = runtime / "buildconfig"
            command = "env LANG=C dpkg-buildpackage -B -rfakeroot"
            config.write_text("Substitute: dsc:build_cmd " + command + "\n")
            self.assertRegex(inventory(runtime, config), r"^[a-f0-9]{64}$")
            self.assertTrue(config.read_text().endswith("buildbench-inventory " + command + "\n"))
            result = subprocess.run([runtime / "input/buildbench-inventory", "sh", "-c",
                                     'echo "$1"; exit 31', "sh", "two words"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 31)
            self.assertIn("BBDEP dpkg ", result.stdout)
            self.assertTrue(result.stdout.endswith("[buildbench] dpkg inventory end\ntwo words\n"))

    @unittest.skipUnless(shutil.which("dpkg-query"), "requires dpkg")
    def test_archive_inventory_reports_installed_architecture(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = Path(temp)
            (runtime / "input").mkdir()
            config = runtime / "buildconfig"
            config.write_text("Substitute: dsc:build_cmd dpkg-buildpackage -B\n")
            inventory(runtime, config, architecture=True)
            arch = subprocess.check_output(["dpkg-query", "-W", "-f=${Architecture}", "dpkg"], text=True)
            result = subprocess.check_output([runtime / "input/buildbench-inventory", "true"], text=True)
            self.assertRegex(result, rf"(?m)^BBDEP dpkg \S+ installed {arch}$")
            self.assertNotIn("Required:", config.read_text())

    def test_install_only_exact_pins_available_on_current_machine(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config"
            path.write_text("original\n")
            records = [dict(package="libpciaccess0", version="0.17-2")]
            for bad in ({"libpciaccess0": "0.17-3"}, {"missing": "1"}, {}):
                with self.assertRaises(ValueError):
                    require_shared(bad, records, path)
            require_shared({"libpciaccess0": "0.17-2"}, records, path)
            self.assertEqual(path.read_text(), "Required: libpciaccess0\noriginal\n")

    def test_shared_toolchains_require_the_union_on_both_builders(self):
        rows = [{"package": p} for p in ("libobjc-13-dev", "libobjc-14-dev", "llvm-13",
                                         "libobjc4", "libreadline8t64")]
        self.assertEqual(shared_toolchains(rows, rows[1:2]), ["libobjc-13-dev", "libobjc-14-dev"])
        self.assertEqual(shared_toolchains(rows, rows[2:]), ["llvm-13"])
        self.assertFalse(shared_toolchains(rows, rows[3:]))

    def test_profile_digest_compares_same_side_runs_and_rejects_incomplete_inputs(self):
        host = dict(machine="aarch64", runner_image="ubuntu24-arm64")
        a = dict(package="a", version="1", arch="arm64", sha256="a"*64)
        b = dict(a, package="b", arch="all")
        def digest(rows, command="build", jobs=2, audit="one", **extra):
            return profile_digest(dict(host, **extra), command, {"dependencies": rows},
                                  {"jobs": jobs}, {"ref": audit} if audit else {})
        ref = digest([a, b])
        self.assertRegex(ref, r"^[0-9a-f]{64}$")
        self.assertEqual(ref, digest([b, a], run_url="another"))
        for changed in (dict(a, sha256="b"*64), dict(a, version="2"), dict(a, arch="all")):
            self.assertNotEqual(ref, digest([changed, b]))
        for change in (dict(command="other"), dict(jobs=4), dict(audit="two"),
                       dict(machine="x86_64"), dict(runner_image="ubuntu22-arm64")):
            self.assertNotEqual(ref, digest([a, b], **change))
        self.assertIsNone(digest([a, b], audit=None))
        self.assertIsNone(digest([a, b], command=None))
        self.assertIsNone(digest([]))
        self.assertIsNone(digest([a, dict(b, sha256="")]))

    def test_pinned_edges_require_real_parent_and_exact_file_without_live_index(self):
        pin = dict(filename="pool/main/i/intel-processor-trace/libipt2_1_amd64.deb", sha256="1"*64)
        contract = dict(amd64_only={"libipt2": pin}, requires=[["gdb", "2", "libipt2", "1"]])
        def restore(blocked=(), arch="amd64"):
            found = {("gdb", "2"): (dict(filename="gdb.deb"), "donor")}
            return native_edges(found, list(found), Path("."), arch, "resolute",
                                "20260315T010444Z", blocked, contract)
        with patch("source_control.fields", return_value={"Depends": "libipt2 (>= 1)"}) as control, \
                patch("source_control.snapshot_index", side_effect=AssertionError), \
                patch("source_control.acquire_indexed", return_value=dict(sha256="1"*64, url="u")) as get:
            self.assertEqual(restore(), [["gdb", "libipt2", "1"]])
            self.assertEqual(get.call_args.args[2]["SHA256"], pin["sha256"])
            with self.assertRaises(ValueError):
                restore(arch="arm64")
            with self.assertRaises(ValueError):
                restore({pin["sha256"]})
            get.return_value["sha256"] = "0"*64
            with self.assertRaisesRegex(ValueError, "Cannot verify"):
                restore()
            pin["filename"] = "pool/main/i/intel-processor-trace/libipt2_2_amd64.deb"
            with self.assertRaisesRegex(ValueError, "archive path"):
                restore()
            control.return_value = {"Depends": "libipt2 | alternative"}
            with self.assertRaisesRegex(ValueError, "Native requirements"):
                restore()

    def test_mirror_rejects_unpinned_recipes_and_changed_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "verified mirror"):
                source_files(PLANS["utils"], Path(tmp) / "unknown", True)
            with patch("rebuild_pins.subprocess.check_output", return_value=b"wrong key"):
                with self.assertRaisesRegex(ValueError, "archive key"):
                    source_files(PLANS["unwind"], Path(tmp) / "bad", True)

    def test_alternate_ubuntu_builder_reads_original_signed_source_index(self):
        import lzma
        from hashlib import sha256
        files = {"rocm-hipamd_5.7.1-3.dsc": b"dsc", "rocm-hipamd_5.7.1.orig.tar.gz": b"tar"}
        plan = dict(PLANS["hip57"], sha256=sha256(b"dsc").hexdigest())
        index = lzma.compress(("Package: rocm-hipamd\nVersion: 5.7.1-3\n"
                               "Directory: pool/universe/r/rocm-hipamd\nChecksums-Sha256:\n" +
                               "".join(f" {sha256(b).hexdigest()} {len(b)} {n}\n"
                                       for n, b in files.items())).encode())
        release = f" {sha256(index).hexdigest()} {len(index)} universe/source/Sources.xz\n"
        def fetch(cmd, check):
            self.assertTrue(check)
            if cmd[0] == "gpgv":
                self.assertEqual(cmd[2], "/usr/share/keyrings/ubuntu-archive-keyring.gpg")
                return
            self.assertIn("/ubuntu/" + plan["snapshot"] + "/", cmd[-3])
            path = Path(cmd[-1])
            path.write_bytes({"InRelease": release.encode(), "Sources.xz": index, **files}[path.name])
        with tempfile.TemporaryDirectory() as tmp, patch("rebuild_pins.subprocess.run", side_effect=fetch):
            source_files(plan, Path(tmp) / "original", True)
            files["rocm-hipamd_5.7.1.orig.tar.gz"] = b"changed"
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                source_files(plan, Path(tmp) / "corrupt", True)

    def test_dependency_builder_preserves_inputs_and_checks_actual_gcc(self):
        plan = PLANS["unwind"]
        alt = build_recipe(plan, "paired-builder-rebuild")
        self.assertNotIn("compiler_control", alt)
        self.assertNotIn("binary_sha256", alt)
        self.assertEqual(plan["compiler_control"], "-mno-outline-atomics")
        for name in ("snapshot", "suite", "sha256", "pins", "arch", "version"):
            self.assertEqual(plan[name], alt[name])
        with self.assertRaises(ValueError):
            build_recipe(PLANS["utils"], "paired-builder-rebuild")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for actual, flag in (("focal\n14.1.0", "default"), ("plucky\n9.3.0", "default"),
                                 ("focal\n9.3.0", "-mno-outline-atomics")):
                (d / "actual-builder.txt").write_text(actual)
                (d / "compiler-control.txt").write_text(flag)
                with self.assertRaisesRegex(ValueError, "toolchain"):
                    rebuilt_pins(d, set(), d, set(), alt)

    def test_hip_compiler_control_requires_explicit_audit(self):
        alt = build_recipe(PLANS["hip57"], "paired-builder-rebuild")
        self.assertEqual(alt["builder"]["suite"], "oracular")
        self.assertTrue(alt["builder"]["proposed"])
        self.assertNotIn("compiler_control", alt)
        self.assertEqual(alt["builder_packages"]["clang-17"], "1:17.0.6-14")
        self.assertEqual(alt["suite"], "noble")
        self.assertEqual(alt["version"], "5.7.1-3")
        self.assertEqual(alt["sha256"], PLANS["hip57"]["sha256"])
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "compiler-control.txt").write_text("default\n")
            with self.assertRaisesRegex(ValueError, "Incorrect compiler control"):
                rebuilt_pins(folder, set(), folder, set(), PLANS["hip57"])
            plan = PLANS["hip52"]
            self.assertNotIn("compiler_control", plan)
            versions = folder / "build-packages.tsv"
            versions.write_text("libc6-dev:arm64\t2.38-3ubuntu1\n")
            with self.assertRaisesRegex(ValueError, "Unexpected build dependency: libc6-dev"):
                rebuilt_pins(folder, set(), folder, set(), plan)
            versions.write_text("libc6-dev:arm64\t2.38-1ubuntu6\nclang-15\t1:15.0.7-10\n")
            (folder / "compiler-control.txt").write_text("-D__HIP_ENABLE_PCH=OFF\n")
            with self.assertRaisesRegex(ValueError, "Unexpected dependency compiler options"):
                rebuilt_pins(folder, set(), folder, set(), plan)

    def test_rebuild_is_locked_to_native_arch_and_version(self):
        for key, plan in PLANS.items():
            case = dict(packages={plan["pins"][0]: plan.get("binary_version", plan["version"])},
                        architecture="arm64" if plan["arch"] == "amd64" else "amd64")
            self.assertEqual(recipe_for(case), key)
            with self.assertRaises(ValueError):
                recipe_for({**case, "architecture": plan["arch"]})
            with self.assertRaises(ValueError):
                recipe_for({**case, "packages": {plan["pins"][0]: "other-version"}})

    def test_mingw_buildinfo_uses_source_version_and_binaries_use_gcc_version(self):
        from hashlib import sha256
        plan = PLANS["mingw28"]
        case = read_json(Path(__file__).resolve().parents[1] / "cases.json")[
            "launchpad-resolute-arm64-amd64-gdb-mingw-w64-3586e57f81c1"]
        self.assertEqual(recipe_for(case), "mingw28")
        self.assertEqual(plan["binary_version"], plan["builder_packages"]["gcc-15-source"] + "+28.3")
        for name in plan["pins"]:
            self.assertEqual(case["packages"][name], plan["binary_version"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "pool"
            dest.mkdir()
            (root / "source.sha256").write_text(f"{plan['sha256']}  gcc-mingw-w64_28.3.dsc\n")
            (root / "compiler-control.txt").write_text(plan["compiler_control"] + "\n")
            (root / "build-packages.tsv").write_text("".join(
                f"{name}\t{v}\n" for name, v in plan["builder_packages"].items()))
            key = "gcc-mingw-w64-base", plan["binary_version"]
            filename = f"{key[0]}_{key[1]}_arm64.deb"
            (root / filename).write_bytes(b"test")
            checksum = sha256(b"test").hexdigest()
            (root / "gcc-mingw-w64_28.3_arm64.buildinfo").write_text(
                f"Source: gcc-mingw-w64\nVersion: 28.3\nChecksums-Sha256:\n {checksum} 4 {filename}\n")
            meta = dict(Source="gcc-mingw-w64 (28.2)", Package=key[0], Architecture="arm64", Version=key[1])
            with patch("source_control.fields", return_value=meta):
                with self.assertRaisesRegex(ValueError, "Unexpected rebuilt package"):
                    rebuilt_pins(root, {key}, dest, set(), plan)
                meta["Source"] = "gcc-mingw-w64 (28.3)"
                pins = rebuilt_pins(root, {key}, dest, set(), plan)
            self.assertEqual(pins[key][1], "rebuilt:gcc-mingw-w64_28.3.dsc")

    def test_repeated_native_builds_pin_every_output(self):
        for name in ("utils", "fmt", "selinux2", "selinux3", "unwind"):
            plan = PLANS[name]
            expected = {f"{pkg}_{plan['version']}_{plan['arch']}.deb" for pkg in plan["pins"]}
            self.assertEqual(set(plan["binary_sha256"]), expected)
            for sha in plan["binary_sha256"].values():
                self.assertRegex(sha, r"^[a-f0-9]{64}$")

    def test_rebuilt_packages_require_full_pin_and_buildinfo(self):
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "pool"
            dest.mkdir()
            version = "2.39.3-9ubuntu10"
            key = ("bsdutils", "1:" + version)
            filename = f"bsdutils_{version}_amd64.deb"
            binary = root / filename
            binary.write_bytes(b"test")
            checksum = sha256(b"test").hexdigest()
            recipe = PLANS["utils"]
            (root / "source.sha256").write_text(f"{recipe['sha256']}  util-linux_{version}.dsc\n")
            info = root / f"util-linux_{version}_amd64.buildinfo"
            info.write_text(f"Source: util-linux\nVersion: {version}\nChecksums-Sha256:\n {checksum} 4 {filename}\n")
            with self.assertRaises(ValueError):
                rebuilt_pins(root, {("bsdutils", version)}, dest, set(), recipe)
            meta = dict(Source="util-linux (" + version + ")", Package="bsdutils",
                        Architecture="amd64", Version=key[1])
            # A matching self-reported buildinfo cannot override the committed hash.
            with self.assertRaisesRegex(ValueError, "frozen binary"):
                rebuilt_pins(root, {key}, dest, set(), recipe)
            recipe = dict(recipe, binary_sha256={filename: checksum})
            with patch("source_control.fields", return_value=meta), patch.dict(PLANS, utils=recipe):
                pins = rebuilt_pins(root, {key, ("other", version)}, dest, set(), recipe)
                self.assertEqual(set(pins), {key})
                self.assertEqual((dest / filename).read_bytes(), b"test")
                settings = dict(runtime_profile="paired-rebuild", rebuilt_dependency_source=recipe["sha256"])
                row, origin = pins[key]
                lock = dict(dependencies=[row])
                self.assertIsNone(verified_rebuild(root, settings, lock))
                save(root / "rebuilt-dependencies.json", [row])
                save(root / "source-dependencies.json", {"origins": {filename: origin}})
                self.assertEqual(verified_rebuild(root, settings, lock), 1)
                control = PLANS["unwind"]["compiler_control"]
                self.assertIsNone(verified_rebuild(root, dict(settings, dependency_compiler_control=control), lock))
                (root / "compiler-control.txt").write_text("default\n")
                with self.assertRaisesRegex(ValueError, "Incorrect compiler control"):
                    rebuilt_pins(root, {key}, dest, set(), dict(recipe, compiler_control=control))
                row["sha256"] = "0" * 64
                self.assertIsNone(verified_rebuild(root, settings, lock))
                save(root / "rebuilt-dependencies.json", [row])
                self.assertIsNone(verified_rebuild(root, settings, lock))
                meta["Architecture"] = "arm64"
                with self.assertRaisesRegex(ValueError, "Unexpected rebuilt package"):
                    rebuilt_pins(root, {key}, dest, set(), recipe)
                binary.write_bytes(b"edit")
                with self.assertRaisesRegex(ValueError, "not verified"):
                    rebuilt_pins(root, {key}, dest, set(), recipe)

    def test_rules_failure_requires_actual_build_and_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "target-failure.log.gz").write_bytes(gzip.compress(b"reference\n"))
            log = root / "result-baseline-1-test/build.log.gz"
            log.parent.mkdir()
            started = b"[   74s] dpkg-buildpackage: info: source package example\n"
            failed = b"[  595s] dpkg-buildpackage: error: debian/rules binary subprocess returned exit status 2\n"
            for data in (failed, started, started + failed.replace(b"status 2", b"status 0"),
                         started + failed + started, b"nothing provides libexample\n"):
                log.write_bytes(gzip.compress(data))
                self.assertIsNone(source_diagnostics("example", root)["rules_failure"])
            log.write_bytes(gzip.compress(started + failed))
            self.assertEqual(source_diagnostics("example", root)["rules_failure"], {"target": "binary", "exit": 2})

    def test_native_closure_pins_all_bytes_and_real_dependency_edges(self):
        source = [dict(package=name, arch=arch, filename=name, version="1", sha256="0" * 64)
                  for name, arch in [("parent", "amd64"), ("extra", "amd64"), ("common", "all")]]
        target = [dict(source[0], arch="arm64"), source[-1]]
        spec = dict(pool_sha256={"amd64": pool_digest(source), "arm64": pool_digest(target)},
                    requires=[["parent", "1", "extra", "1"]])
        with patch("source_control.fields", return_value={"Depends": "libc, extra (>= 1)"}) as meta:
            evidence = check_native_pool(spec, list(reversed(source)), "amd64", Path("."))
            self.assertEqual(evidence["pool_sha256"], pool_digest(source))
            self.assertEqual(evidence["dependencies"][0]["fields"]["Depends"], "libc, extra (>= 1)")
            self.assertTrue(evidence["dependencies"][0]["mandatory"])
            with self.assertRaisesRegex(ValueError, "dependency edge"):
                check_native_pool(spec, target, "arm64", Path("."))
            for dep in ("extra | fallback", "extra-tools", "other"):
                meta.return_value = {"Depends": dep}
                with self.assertRaisesRegex(ValueError, "dependency edge"):
                    check_native_pool(spec, source, "amd64", Path("."))
            evidence = check_native_pool(spec, target, "arm64", Path("."))
            self.assertFalse(evidence["dependencies"][0]["mandatory"])
            for drift in (source[:-1], source + source[:1], source[:-1] + [dict(source[-1], sha256="a"*64)]):
                with self.assertRaisesRegex(ValueError, "differs"):
                    check_native_pool(spec, drift, "amd64", Path("."))

    def test_abi_review_rechecks_the_raw_control_fields_and_the_installed_child(self):
        source = [dict(package=name, arch="amd64", filename=name, version="1", sha256="0" * 64)
                  for name in ["parent", "extra"]]
        target = [dict(source[0], arch="arm64")]
        spec = dict(pool_sha256={"amd64": pool_digest(source), "arm64": pool_digest(target)},
                    amd64_only={"extra": {"sha256": "0" * 64}}, requires=[["parent", "1", "extra", "1"]])
        pools = {}
        for arch, lock, dep in [("amd64", source, "extra (>= 1)"), ("arm64", target, "other")]:
            with patch("source_control.fields", return_value={"Depends": dep}):
                pools[arch] = ({"dependencies": lock}, check_native_pool(spec, lock, arch, Path(".")))
        edge = dict(parent="parent", dependency="extra", version="1", source_installed=True,
                    target_parent="1", target_dependency=None)
        inventory = dict(status="common_pins_aligned", source_count=2, target_count=1,
                         architecture_counts=dict(source=2, target=1), native_edges=[edge])
        exceptions = [{"additional_abi_dependencies": [["parent", "extra", "1"]]}]
        def audit():
            return native_audit(spec, exceptions, inventory, pools)
        self.assertEqual(audit(), "verified")
        exceptions.append("drift")
        self.assertEqual(audit(), "unexplained_exceptions")
        exceptions.pop()
        edge["source_installed"] = False
        self.assertEqual(audit(), "installation_mismatch")
        edge["source_installed"] = True
        pools["amd64"][1]["dependencies"][0]["fields"]["Depends"] = "extra | other"
        self.assertEqual(audit(), "control_mismatch")
        inventory["architecture_counts"]["target"] = 0
        self.assertEqual(audit(), "inventory_incomplete")

    def test_logged_siblings_require_new_package_and_verified_version(self):
        ref = {"native_siblings": {"libexample1": "example", "tool": "toolchain"},
               "paired_renames": {"libexample2": "libexample1"}}
        self.assertEqual(logged_siblings(ref, {"tool": "1.2"}, []), {"tool": ("toolchain", "1.2")})
        with self.assertRaises(ValueError):
            logged_siblings(ref, {}, [])
        with self.assertRaises(ValueError):
            logged_siblings(ref, {"tool": "1.2"}, [{"package": "tool"}])

    def test_shared_history_pins_refer_to_verified_native_builds(self):
        root = Path(__file__).resolve().parents[1]
        history = read_json(root / "cases/source-build-history.json")
        cases = read_json(root / "cases.json")
        for cid, ref in read_json(root / "scripts/source-build-logs.json").items():
            if "paired_pins" not in ref:
                continue
            with self.subTest(case=cid):
                native = history[cid]
                self.assertEqual(native["status"], "successful")
                self.assertIn(native["build_type"], {"binary", "any"})
                self.assertEqual((ref["url"], ref["sha256"]),
                                 (native["log_url"], native["log_sha256"]))
                names = ref["paired_pins"]
                self.assertTrue(names)
                self.assertEqual(len(set(names)), len(names))
                for name in names:
                    self.assertEqual(cases[cid]["packages"][name], ref["target_versions"][name])
                for old, new in ref.get("paired_renames", {}).items():
                    self.assertIn(old, cases[cid]["packages"])
                    self.assertNotIn(new, cases[cid]["packages"])
                    self.assertIn(new, ref["native_siblings"])

    def test_paired_only_pins_leave_source_history_unchanged(self):
        from source_control import history_restore_reference
        logs = json.loads((Path(__file__).resolve().parents[1] / "scripts/source-build-logs.json").read_text())
        self.assertTrue(any(ref.get("paired_only") for ref in logs.values()))
        for cid, ref in logs.items():
            with self.subTest(case=cid):
                if ref.get("paired_only"):
                    self.assertTrue(ref["paired_pins"])
                    self.assertIsNone(history_restore_reference(cid))
                else:
                    self.assertEqual(history_restore_reference(cid), ref)

    def test_shared_archive_routes_all_and_abi_pins_without_cross_arch_copy(self):
        with tempfile.TemporaryDirectory() as tmp, patch("source_control.acquire") as fetch:
            native, shared = Path(tmp) / "amd64", Path(tmp) / "all"
            rows = []
            for name, folder in (("cmake-data", shared), ("libnode93", native)):
                folder.mkdir()
                (folder / name).touch()
                rows.append(dict(package=name, filename=name, arch=folder.name, version="2"))
            args = rows, native, "amd64", "kinetic", "20220701", set()
            pins = {r["package"]: ("2", "1") for r in rows}
            with self.assertRaises(ValueError):
                common_archive(*args, paired_pins=pins)
            with self.assertRaises(ValueError):
                common_archive(*args, paired_pins=pins, shared=shared, renames={"libnode93": "cmake-data"})
            fetch.assert_not_called()
            def replacement(key, path, arch, folder, *_):
                self.assertEqual((path.parent, folder.name), (folder, arch))
                return dict(package=key[0], version=key[1], arch=arch), "url"
            fetch.side_effect = replacement
            delta = common_archive(*args, paired_pins=pins, shared=shared, renames={"libnode93": "libnode83"})
            self.assertEqual([(r["package"], r["arch"]) for r in rows],
                             [("cmake-data", "all"), ("libnode83", "amd64")])
            self.assertEqual(delta[1]["before"]["package"], "libnode93")
            self.assertEqual(delta[1]["after"]["package"], "libnode83")

    def test_pair_command_requires_every_attempt_and_native_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            a = folder / "effective-buildconfig-baseline-1.txt"
            b = folder / "effective-buildconfig-baseline-2.txt"
            report = {"timings": {"timing-baseline-2": {}}}
            line = "Substitute: dsc:build_cmd /usr/bin/setarch aarch64 -R dpkg-buildpackage -B\n"
            a.write_text(line)
            self.assertIsNone(build_command(folder, "aarch64", report))
            b.write_text(line)
            self.assertEqual(build_command(folder, "aarch64", report),
                             "/usr/bin/setarch <native> -R dpkg-buildpackage -B")
            self.assertIsNone(build_command(folder, "x86_64", report))
            b.write_text(line.replace("-B", "-b"))
            self.assertIsNone(build_command(folder, "aarch64", report))
            b.write_text(line * 2)
            self.assertIsNone(build_command(folder, "aarch64", report))

    def test_source_diagnostic_overlap_requires_nonempty_exact_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref = root / "target-failure.log.gz"
            log = root / "result-baseline-1-test/build.log"
            log.parent.mkdir()
            self.assertEqual(source_diagnostics("example", root)["comparison"], "unavailable")
            log.write_bytes(b"normal output\n")
            ref.write_bytes(gzip.compress(b"normal output\n"))
            self.assertEqual(source_diagnostics("example", root)["comparison"], "empty_reference")
            error = b"main.c:19:3: fatal error: header.h: No such file or directory\n"
            ref.write_bytes(gzip.compress(error))
            self.assertEqual(source_diagnostics("example", root)["comparison"], "no_overlap")
            log.write_bytes(b"[  17s] " + error)
            self.assertEqual(source_diagnostics("example", root)["comparison"], "same_diagnostics")
            log.write_bytes(error * 2)
            detail = source_diagnostics("example", root)
            self.assertEqual((detail["comparison"], detail["extra"]), ("overlap", 1))
            (log.parent / "build.log.gz").write_bytes(gzip.compress(error))
            self.assertEqual(source_diagnostics("example", root)["comparison"], "unavailable")

    def test_mixed_gcc_dev_versions_share_the_locked_arm_runtime(self):
        rows = [dict(package=p, arch="amd64", version=v) for p, v in
                (("libgcc-11-dev", "11.3.0-5ubuntu1"), ("libgcc-12-dev", "12.1.0-8ubuntu2"),
                 ("libgomp1", "12.1.0-8ubuntu2"))]
        for source in (rows, rows[::-1]):
            wanted, _ = plan(source, "amd64", "arm64")
            self.assertEqual([v for n, v in wanted if n == "libhwasan0"], ["12.1.0-8ubuntu2"])
        rows.append(dict(package="libhwasan0", arch="amd64", version="12.1.0-9ubuntu1"))
        wanted, _ = plan(rows, "amd64", "arm64")
        self.assertEqual([v for n, v in wanted if n == "libhwasan0"], ["12.1.0-9ubuntu1"])

    def test_native_multilib_does_not_discard_foreign_toolchains(self):
        native = {"gcc-multilib", "gcc-15-multilib", "lib32gcc-15-dev", "libx32stdc++6",
                  "libc6-dev-i386", "libc6-x32", "lib32asan8"}
        keep = {"gcc-15", "gcc-multilib-i686-linux-gnu", "lib32example", "libasan8"}
        rows = [dict(package=name, arch="amd64", version="1") for name in native | keep]
        wanted, changes = plan(rows, "amd64", "arm64")
        self.assertEqual(set(wanted), {(name, "1") for name in keep})
        self.assertEqual({name for name, dest in changes if dest is None}, native)

    def test_full_build_source_requires_matching_arch_version_and_success(self):
        case = {"package": {"name": "toy", "version": "1"}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "log.gz"
            def write(mode="binary", status="successful"):
                text = (f"Package: toy\nVersion: 1\nBuild Architecture: amd64\nBuild Type: {mode}\n"
                        f"Setting up tool-doc (1:4.3-2) ...\nStatus: {status}\n")
                path.write_bytes(gzip.compress(text.encode()))
            write()
            self.assertEqual(full_build_pins(path, case, "amd64"), {"tool-doc": "1:4.3-2"})
            with self.assertRaises(ValueError):
                full_build_pins(path, case, "arm64")
            for mode, status in [("any", "successful"), ("binary", "failed")]:
                write(mode, status)
                with self.assertRaises(ValueError):
                    full_build_pins(path, case, "amd64")

    def test_clang_pool_keeps_both_objc_header_versions(self):
        rows = [dict(package=p, version=v, arch="arm64") for p, v in
                (("libclang-17-dev", "17"), ("libobjc-13-dev", "13"), ("libobjc4", "14.2"))]
        pins = pool_pins(rows, "amd64", "arm64", "oracular", "20240817", Path("."))
        self.assertEqual(pins, {"libobjc-14-dev": ("gcc-14", "14.2")})

    def test_noble_pool_preserves_recorded_t64_versions(self):
        rows = [dict(package=p, version="old", arch="amd64") for p in
                ("gpgconf", "gpgv", "libperl5.38t64", "libnpth0", "libnpth0t64", "libreadline8")]
        args = rows, "arm64", "amd64", "noble"
        self.assertEqual(pool_pins(*args, "20240403T160901Z", Path(".")),
                         {"libreadline8t64": ("readline", "8.2-4build1")})
        self.assertFalse(pool_pins(*args, "20240101T000000Z", Path(".")))

    def test_paired_logged_pin_checks_original_and_leaves_other_families_alone(self):
        with tempfile.TemporaryDirectory() as tmp, patch("source_control.acquire") as fetch:
            path = Path(tmp)
            rows = [dict(package=name, filename=name+".deb", arch="amd64", version=version)
                    for name, version in [("cython3", "3.1"), ("libselinux1", "3.9-3")]]
            for row in rows:
                (path / row["filename"]).touch()
            args = rows, path, "amd64", "resolute", "20251101", set()
            for old, new in (("3.2", "3.0"), ("3.1", "3.1")):
                with self.assertRaises(ValueError):
                    common_archive(*args, paired_pins={"cython3": (old, new)})
            fetch.assert_not_called()
            fetch.return_value = (dict(package="cython3", version="3.0", arch="amd64"), "url")
            delta = common_archive(*args, paired_pins={"cython3": ("3.1", "3.0")})
            self.assertEqual(fetch.call_args.args[0], ("cython3", "3.0"))
            self.assertEqual(delta[0]["before"]["version"], "3.1")
            self.assertEqual([r["version"] for r in rows], ["3.0", "3.9-3"])
            self.assertTrue((path / "libselinux1.deb").exists())

    def test_common_release_preserves_epoch_and_rejects_incomplete_family(self):
        rows = [dict(package=name, filename=name+".deb", version=epoch+"2.39.3-9ubuntu10", arch="arm64")
                for name, epoch in (("bsdutils", "1:"), ("mount", ""))]
        with tempfile.TemporaryDirectory() as tmp, patch("source_control.fields") as fields, \
                patch("source_control.acquire") as fetch:
            fields.return_value = {"Source": "util-linux", "Package": "bsdutils"}
            path = Path(tmp)
            for row in rows:
                (path / row["filename"]).touch()
            args = (rows, path, "arm64", "oracular", "20240814", set())
            fetch.return_value = None
            with self.assertRaises(ValueError):
                common_archive(*args)
            self.assertTrue(all((path / r["filename"]).exists() for r in rows))
            fetch.side_effect = lambda key, *a: (dict(package=key[0], version=key[1]), "url")
            delta = common_archive(*args)
            self.assertEqual(delta[0]["before"]["version"], "1:2.39.3-9ubuntu10")
            self.assertEqual([r["version"] for r in rows], ["1:2.39.3-9ubuntu6", "2.39.3-9ubuntu6"])

    def test_common_release_is_a_noop_when_the_lock_has_no_supported_pin(self):
        rows = [dict(package="other", filename="other.deb", version="1", arch="arm64")]
        with tempfile.TemporaryDirectory() as tmp, patch("source_control.fields") as fields:
            fields.return_value = {"Source": "other", "Package": "other"}
            (Path(tmp) / "other.deb").touch()
            self.assertEqual(
                common_archive(rows, Path(tmp), "arm64", "oracular", "20240814", set()),
                [],
            )
            self.assertEqual(rows[0]["version"], "1")

    def test_paired_pool_preserves_existing_pin_and_requires_native_metadata(self):
        rows = [dict(package=p, version="1", arch="arm64") for p in ("libdrm-dev", "libdrm2")]
        args = ("amd64", "arm64", "questing", "20250807", Path("."))
        with patch("source_control.snapshot_index") as fetch:
            fetch.return_value = {"libpciaccess0": {"Version": "2", "Architecture": "arm64"}}
            with self.assertRaises(ValueError):
                pool_pins(rows, *args)
            fetch.return_value["libpciaccess0"]["Architecture"] = "amd64"
            self.assertEqual(pool_pins(rows, *args), {"libpciaccess0": ("libpciaccess", "2")})
            rows.append(dict(package="libpciaccess0", version="1", arch="arm64"))
            self.assertFalse(pool_pins(rows, *args))

    def test_ghc_pool_translates_to_all_llvm_pins_without_extra_source_dependencies(self):
        rows = [dict(package="ghc", version="8.8.4", arch="amd64")]
        args = ("arm64", "amd64", "kinetic", "20220822", Path("."))
        pins = pool_pins(rows, *args)
        self.assertIn("llvm-13", pins)
        rows.extend(dict(package=p, version=v, arch="amd64") for p, (_, v) in pins.items())
        self.assertFalse(pool_pins(rows, *args))
        wanted, _ = plan(rows, "amd64", "arm64")
        self.assertIn(("libllvm13", "1:13.0.1-6"), wanted)

    def test_efi_binary_tracks_native_architecture(self):
        rows = [dict(package="grub-efi-amd64-bin", version="2.04", arch="amd64")]
        wanted, _ = plan(rows, "amd64", "arm64")
        self.assertEqual(set(wanted), {("grub-efi-arm64-bin", "2.04")})

    @unittest.skipUnless(shutil.which("dpkg-deb"), "requires dpkg-deb")
    def test_generated_marker_ignores_runner_epoch(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", SOURCE_DATE_EPOCH="1650000000"):
                first = make_stub(Path(tmp)).read_bytes()
            with patch.dict("os.environ", SOURCE_DATE_EPOCH="1750000000"):
                second = make_stub(Path(tmp)).read_bytes()
            self.assertEqual(first, second)

    def test_archive_probe_preserves_original_missing_version(self):
        wanted = {("util-linux", "2"): {"filename": "old.deb"}}
        found = {}
        with tempfile.TemporaryDirectory() as tmp, patch("source_control.snapshot_index") as index, \
                patch("source_control.acquire_indexed") as get:
            index.return_value = {"util-linux": {"Version": "1", "Architecture": "amd64", "SHA256": "abc"}}
            get.return_value = {"url": "snapshot"}
            diff = archive_probe(wanted, found, Path(tmp), Path(tmp), "amd64", "oracular", "20240814", set())
            self.assertEqual(diff, [["util-linux", "2", "1"]])
            self.assertEqual(wanted.keys() - found.keys(), {("util-linux", "2")})
            self.assertIn(("util-linux", "1"), found)

    def test_early_snapshot_uses_closest_native_publication(self):
        history = [
            dict(version="5.7.1-4", published="2024-07-31T16:02:37+00:00"),
            dict(version="5.7.1-5", published="2024-09-01T00:00:00+00:00"),
        ]
        self.assertEqual(nearest_native_version(history, "20240508T095538Z", "5.7.1-3"),
                         "5.7.1-4")
        history.append(dict(version="5.7.1-2", published="2024-03-01T00:00:00+00:00"))
        self.assertEqual(nearest_native_version(history, "20240508T095538Z", "5.7.1-3"),
                         "5.7.1-2")
        self.assertIsNone(nearest_native_version([], "20240508T095538Z", "5.7.1-3"))

    def test_source_archive_fallback_distinguishes_absence_from_failure(self):
        wanted = {("libtexluajit2", "old"): {"filename": "old.deb"}}
        args = (wanted, {}, Path("."), Path("."), "arm64", "focal",
                "20200218T134200Z", set())
        with patch("source_control.archive_probe", return_value=[]), \
                patch("source_control.launchpad_binary_history", return_value=None):
            self.assertEqual(source_archive_fallback(*args), ([], []))
        with patch("source_control.archive_probe", return_value=[]), \
                patch("source_control.launchpad_binary_history", return_value=[]):
            self.assertEqual(source_archive_fallback(*args),
                             ([], [["libtexluajit2", "old"]]))

    def test_source_archive_fallback_uses_native_history_for_late_builds(self):
        wanted = {("libamdhip64-5", "5.7.1-3"): {"filename": "amd64.deb"}}
        found = {}
        history = [dict(version="5.7.1-4", published="2024-07-31T16:02:37+00:00")]
        claimed = ({}, "https://launchpad.example")
        with patch("source_control.archive_probe", return_value=[]), \
                patch("source_control.launchpad_binary_history", return_value=history), \
                patch("source_control.acquire", return_value=claimed) as acquire:
            changes, omissions = source_archive_fallback(
                wanted, found, Path("."), Path("."), "arm64", "oracular",
                "20240508T095538Z", set())
        self.assertEqual(changes, [["libamdhip64-5", "5.7.1-3", "5.7.1-4"]])
        self.assertEqual(omissions, [])
        self.assertIn(("libamdhip64-5", "5.7.1-4"), found)
        self.assertEqual(acquire.call_args.args[0], ("libamdhip64-5", "5.7.1-4"))

    def test_ghc_release_window_preserves_preexisting_pins(self):
        names = {"ghc", "libedit2"}
        july = kinetic_ghc_pins("kinetic", "arm64", "20220702T231721Z", names)
        august = kinetic_ghc_pins("kinetic", "arm64", "20220822T164254Z", names)
        self.assertNotIn("libedit2", july)
        self.assertNotEqual(july["libpfm4"], august["libpfm4"])
        self.assertEqual(july["llvm-13"], august["llvm-13-runtime"])
        self.assertFalse(kinetic_ghc_pins("kinetic", "amd64", "20220702T231721Z", names))
        self.assertFalse(kinetic_ghc_pins("kinetic", "arm64", "20221002T231721Z", names))

    def test_build_mode_probe_is_not_a_target_baseline(self):
        for profile in ("source-mode-probe", "source-archive-probe"):
            cmd = [sys.executable, "scripts/select_cases.py", "all-200", "auto", profile]
            self.assertNotEqual(subprocess.run(cmd + ["target"], capture_output=True).returncode, 0)
            self.assertEqual(len(json.loads(subprocess.check_output(cmd + ["source"]))["include"]), 200)

    def test_native_graphics_and_fftw_siblings_keep_exact_versions(self):
        packages = ["libdrm-dev", "libdrm2", "libdrm-tegra0", "libfftw3-dev"]
        rows = [dict(package=p, arch="arm64", version="1:2.0") for p in packages]
        want, _ = plan(rows, "arm64", "amd64")
        self.assertEqual(set(want), {(p, "1:2.0") for p in (
            "libdrm-dev", "libdrm2", "libdrm-intel1", "libfftw3-dev", "libfftw3-quad3")})
        rows = [dict(package=p, arch="amd64", version=v) for p, v in want]
        reverse, _ = plan(rows, "amd64", "arm64")
        self.assertIn(("libdrm-tegra0", "1:2.0"), reverse)
        self.assertNotIn(("libdrm-intel1", "1:2.0"), reverse)
        self.assertNotIn(("libfftw3-quad3", "1:2.0"), reverse)

    def test_source_repair_requires_exact_metadata_and_ignores_version_substitution(self):
        key = ("pkg", "1:2")
        repair = {"file": "pkg_2_arm64.deb", "asset": {"file": "fixed.deb", "sha256": "abc"}}
        with tempfile.TemporaryDirectory() as tmp, patch("source_control.download") as download, \
                patch("source_control.fields") as fields:
            dest = Path(tmp)
            download.return_value = dest / "temp"
            download.return_value.write_bytes(b"package")
            self.assertFalse(exact_repairs([{**repair, "replacement": {"version": "3"}}], "arm64", [key], dest))
            download.assert_not_called()
            fields.return_value = {"Package": "pkg", "Version": "2", "Architecture": "arm64"}
            with self.assertRaises(ValueError):
                exact_repairs([repair], "arm64", [key], dest)
            fields.return_value["Version"] = "1:2"
            fixed = exact_repairs([repair], "arm64", [key], dest)
            self.assertEqual(fixed[key][0]["sha256"], "abc")
            self.assertTrue((dest / repair["file"]).is_file())

    def test_native_edge_never_overrides_missing_shared_version(self):
        with patch("source_control.fields", return_value={"Depends": "libpciaccess0 (>= 0.8)"}), \
                patch("source_control.snapshot_index") as index:
            found = {("libdrm-intel1", "2"): ({"filename": "intel.deb"}, "")}
            self.assertEqual(native_edges(found, [("libpciaccess0", "1")], Path("."),
                                          "amd64", "noble", "20240301T000000Z", set()), [])
            index.assert_not_called()

    def test_matching_native_directions_and_preserved_release(self):
        def runners(side):
            output = subprocess.check_output([sys.executable, "scripts/select_cases.py",
                                              "all-200", "auto", "auto", side])
            return {r["case"]: r["runner"] for r in json.loads(output)["include"]}
        a, b = runners("source"), runners("target")
        self.assertEqual(a.keys(), b.keys())
        self.assertEqual(len(a), 200)
        self.assertEqual(sum(x.endswith("-arm") for x in a.values()), 100)
        for cid in a:
            self.assertNotEqual(a[cid], b[cid])
            self.assertEqual(a[cid].removesuffix("-arm"), b[cid].removesuffix("-arm"))

    def test_native_compiler_and_runtime_mapping(self):
        rows = [dict(package=p, version="1", arch="arm64") for p in
                ("gcc-14-aarch64-linux-gnu", "libgomp1", "libc6-arm64-cross")]
        want, _ = plan(rows, "arm64", "amd64")
        self.assertEqual(set(want), {(p, "1") for p in (
            "gcc-14-x86-64-linux-gnu", "libgomp1", "libquadmath0", "libc6-arm64-cross")})

    def test_cross_build_keeps_both_binutils_and_projects_native_runtime(self):
        rows = [dict(package=p, version="11.2.0-12ubuntu1", arch="arm64") for p in
                ("binutils-aarch64-linux-gnu", "binutils-x86-64-linux-gnu", "libhwasan0", "libgomp1")]
        want, _ = plan(rows, "arm64", "amd64")
        self.assertEqual({name for name, _ in want}, {
            "binutils-aarch64-linux-gnu", "binutils-x86-64-linux-gnu", "libquadmath0", "libgomp1"})

    def test_missing_or_mismatched_control_never_passes(self):
        cid = "launchpad-resolute-amd64-arm64-hippomocks-f6b540954c90"
        with tempfile.TemporaryDirectory() as tmp:
            s, t = Path(tmp)/"source", Path(tmp)/"target"
            s.mkdir()
            t.mkdir()
            self.assertEqual(assess(cid, s, t)["outcome"], "missing_evidence")
            for folder, cpu, img in [(s, "x86_64", "ubuntu24"), (t, "aarch64", "ubuntu24-arm64")]:
                save(folder/"case.json", read_json(case_path(cid)/"case.json"))
                save(folder/"host.json", dict(machine=cpu, runner_image=img))
                save(folder/"runtime-settings.json", dict(jobs=4))
                save(folder/"input-audit.json", dict(reference_sha256="a"))
                save(folder/"effective-lock-baseline-1.json", dict(target_arch=cpu, dependencies=[
                    dict(package="dpkg", version="1", arch="arm64" if folder==t else "amd64")]))
            save(s/"target-version-pins.json", read_json(t/"effective-lock-baseline-1.json"))
            save(t/"baseline-verdict.json", dict(status="matched"))
            save(t/"report.json", dict(mode="baseline", status="matched", reference_sha256="a",
                                       category="historical_failure_reproduced"))
            save(s/"report.json", dict(mode="source", category="source_succeeded"))
            proof = dict(case_id=cid, native_build_succeeded=True, source_arch="amd64",
                         validator_exit=0, build_exit_code=0, binaries=[dict(Architecture="amd64")])
            save(s/"source-verdict.json", proof)
            self.assertEqual(assess(cid, s, t)["outcome"], "missing_evidence")
            for folder in (s, t):
                (folder / "effective-buildconfig-baseline-1.txt").write_text(
                    "Substitute: dsc:build_cmd dpkg-buildpackage -B\n")
            config = t / "effective-buildconfig-baseline-1.txt"
            original = config.read_text()
            config.write_text(original.replace("dpkg-buildpackage", "env LANG=C dpkg-buildpackage"))
            self.assertEqual(assess(cid, s, t)["outcome"], "conditions_differ")
            self.assertFalse(assess(cid, s, t)["build_commands_aligned"])
            config.write_text(original)
            self.assertEqual(assess(cid, s, t)["outcome"], "paired")
            for profile in ("paired-archive", "paired-native-archive", "auto"):
                for folder in (s, t):
                    save(folder/"runtime-settings.json", dict(jobs=4, runtime_profile=profile,
                        archive_replacements=[{"before": "2", "after": "1"}] if profile == "auto" else []))
                self.assertEqual(assess(cid, s, t)["outcome"], "paired_archive_control")
            save(s/"runtime-settings.json", dict(jobs=1))
            self.assertEqual(assess(cid, s, t)["outcome"], "conditions_differ")
            save(s/"source-verdict.json", {**proof, "binaries": [dict(Architecture="all")]})
            self.assertFalse(assess(cid, s, t)["source_native_success"])
