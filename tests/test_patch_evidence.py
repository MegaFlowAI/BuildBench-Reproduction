import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from scripts.collect_evidence import patch_verdict


class PatchEvidenceTests(unittest.TestCase):
    def test_patch_success_is_classified_from_patched_result(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "patched-result.json").write_text(
                json.dumps({"status": "success", "binary_packages": ["pkg_1_amd64.deb"]}),
                encoding="utf-8",
            )
            (work / "validator-patched.exit").write_text("0\n", encoding="utf-8")

            verdict = patch_verdict(work)

            self.assertEqual(verdict["category"], "patch_succeeded")
            self.assertEqual(verdict["status"], "matched")

    def test_patch_failure_is_not_counted_as_success(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "patched-result.json").write_text(
                json.dumps({"status": "failed", "binary_packages": []}),
                encoding="utf-8",
            )
            (work / "validator-patched.exit").write_text("1\n", encoding="utf-8")

            verdict = patch_verdict(work)

            self.assertEqual(verdict["category"], "patch_failed")
            self.assertEqual(verdict["status"], "mismatch")


if __name__ == "__main__":
    unittest.main()
