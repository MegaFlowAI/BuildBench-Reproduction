import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from source_control import check_snapshot_tool, retire_snapshot_version, snapshot_binaries, verify_snapshot_shared


class SnapshotControl(unittest.TestCase):
    def test_exact_pins(self):
        cases = json.loads((ROOT / "cases.json").read_text())
        for cid, control in json.loads((ROOT / "scripts/snapshot-controls.json").read_text()).items():
            for name, pin in control["packages"].items():
                if "original" in pin:
                    self.assertEqual(cases[cid]["packages"][name], pin.get("original_version", pin["version"]))
                else:
                    self.assertNotIn(name, cases[cid]["packages"])
                    if name != control.get("tool"):
                        self.assertIn(pin["required_by"], control["packages"])
                for arch in (["all"] if control.get("architecture") == "all" else ["amd64", "arm64"]):
                    self.assertRegex(pin[arch][1], "^[a-f0-9]{64}$")
                    self.assertGreater(pin[arch][0], 0)

    def test_version_control_retires_only_verified_original(self):
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            def pin(version):
                file = directory / f"tool_{version}_amd64.deb"
                file.write_text(version)
                return dict(package="tool", version=version, filename=file.name, arch="amd64",
                            sha256=hashlib.sha256(file.read_bytes()).hexdigest())
            old, replacement = pin("2"), pin("1")
            for a, b in ((old, old), (dict(old, sha256="bad"), replacement),
                         (old, dict(replacement, filename="./" + replacement["filename"])),
                         (old, dict(replacement, sha256="bad")), (old, dict(replacement, arch="arm64"))):
                with self.assertRaises(ValueError):
                    retire_snapshot_version(directory, a, b)
                self.assertTrue((directory / old["filename"]).exists())
            retire_snapshot_version(directory, old, replacement)
            self.assertEqual([p.name for p in directory.iterdir()], [replacement["filename"]])

    def test_tool_supplement_requires_historical_log_library_and_edges(self):
        import gzip
        from pilot import case_path
        cases = json.loads((ROOT / "cases.json").read_text())
        controls = json.loads((ROOT / "scripts/snapshot-controls.json").read_text())
        cid, = [key for key, spec in controls.items() if spec.get("tool") == "graphviz"]
        plan = controls[cid]
        log = gzip.decompress((case_path(cid) / "logs/target-failure.log.gz").read_bytes())
        args = [cases[cid]["packages"][plan["base"]], plan["suite"], cases[cid]["snapshot"], log]
        check_snapshot_tool(plan, *args)
        for index, invalid in enumerate(["0", "foreign", "20200101T000000Z", b""]):
            wrong = args.copy()
            wrong[index] = invalid
            with self.assertRaises(ValueError):
                check_snapshot_tool(plan, *wrong)
        plan["packages"]["libgd3"]["required_by"] = "libgd3"
        with self.assertRaisesRegex(ValueError, "reachable"):
            check_snapshot_tool(plan, *args)

    def test_shared_tool_requires_identical_all_package(self):
        import gzip
        import hashlib
        import tempfile
        from pilot import case_path
        control = json.loads((ROOT / "scripts/snapshot-controls.json").read_text())
        cid, = [key for key, spec in control.items() if spec.get("architecture") == "all"]
        plan = control[cid]
        log = gzip.decompress((case_path(cid) / "logs/target-failure.log.gz").read_bytes())
        case = json.loads((ROOT / "cases.json").read_text())[cid]
        check_snapshot_tool(plan, case["packages"]["python3"], "plucky", case["snapshot"], log)
        with self.assertRaisesRegex(ValueError, "architecture"):
            snapshot_binaries(plan, "arm64", None, set())
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            sha = hashlib.sha256(b"ok").hexdigest()
            pin = {"packages": {"pkg": {"version": "1", "all": [2, sha]}}}
            row = dict(package="pkg", filename="pkg_1_all.deb", arch="all", version="1", sha256=sha)
            file = directory / row["filename"]
            file.write_bytes(b"ok")
            verify_snapshot_shared(pin, [row], directory)
            file.write_bytes(b"no")
            with self.assertRaisesRegex(ValueError, "Inconsistent shared"):
                verify_snapshot_shared(pin, [row], directory)

    def test_rejects_unverified_arch_and_extra_dependency(self):
        plan = dict(snapshot="20211021T204912Z", packages={
            "liba": dict(version="1", source="libsrc", original="old", arm64=[1, "hash"]),
            "libb": dict(version="1", source="libsrc", required_by="liba", arm64=[2, "second"])})
        def meta(name, *_):
            return dict(Package=name.split("_")[0], Version="1", Source="libsrc",
                        Architecture=arch, Depends=depends)
        with patch("source_control.download", side_effect=lambda record, folder, name: name), \
                patch("source_control.fields", side_effect=meta):
            arch, depends = "arm64", "libb (>= 1)"
            self.assertEqual(len(snapshot_binaries(plan, arch, None, set())), 2)
            for pin in plan["packages"].values():
                pin["component"] = "main"
            plan["packages"]["liba"]["original_version"] = "2"
            self.assertEqual(len(snapshot_binaries(dict(plan, archive="ubuntu"), arch, None, set())), 2)
            with self.assertRaises(ValueError):
                snapshot_binaries(plan, arch, None, {"hash"})
            arch = "amd64"
            with self.assertRaises(ValueError):
                snapshot_binaries(plan, "arm64", None, set())
            arch, depends = "arm64", "libbad"
            with self.assertRaises(ValueError):
                snapshot_binaries(plan, arch, None, set())
