import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from scripts.collect_evidence import patch_verdict, receptor_rejudgement


class PatchEvidenceTests(unittest.TestCase):
    def test_receptor_rejudgement_promotes_exact_failure_signature(self):
        case_id = "launchpad-noble-arm64-amd64-receptor-8f326a503236"
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            result = {"matched_attempts": [1, 2, 3], "attempts": []}
            with patch("scripts.collect_evidence.rejudge_receptor.rejudge", return_value=result):
                verdict, adjudication = receptor_rejudgement(case_id, evidence, {
                    "status": "mismatch", "category": "diagnostic_mismatch",
                    "reasons": ["timestamped diagnostic drift"],
                })

            self.assertEqual(verdict["status"], "matched")
            self.assertEqual(verdict["category"], "historical_failure_reproduced")
            self.assertEqual(verdict["adjudication_method"], "exact_receptor_failure_signature")
            self.assertEqual(adjudication, result)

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
