import json
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import prepare_frozen_runtime


class HistoricalTestRuntimeTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
