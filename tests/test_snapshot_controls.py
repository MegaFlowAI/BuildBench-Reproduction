import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from source_control import snapshot_binaries


class SnapshotControl(unittest.TestCase):
    def test_exact_pins(self):
        cases = json.loads((ROOT / "cases.json").read_text())
        for cid, control in json.loads((ROOT / "scripts/snapshot-controls.json").read_text()).items():
            for name, pin in control["packages"].items():
                if "original" in pin:
                    self.assertEqual(cases[cid]["packages"][name], pin["version"])
                else:
                    self.assertNotIn(name, cases[cid]["packages"])
                    self.assertIn(pin["required_by"], control["packages"])
                for arch in ("amd64", "arm64"):
                    self.assertRegex(pin[arch][1], "^[a-f0-9]{64}$")
                    self.assertGreater(pin[arch][0], 0)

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
            with self.assertRaises(ValueError):
                snapshot_binaries(plan, arch, None, {"hash"})
            arch = "amd64"
            with self.assertRaises(ValueError):
                snapshot_binaries(plan, "arm64", None, set())
            arch, depends = "arm64", "libbad"
            with self.assertRaises(ValueError):
                snapshot_binaries(plan, arch, None, set())
