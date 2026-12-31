import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


def matrix(side, profile):
    data = subprocess.check_output(
        [sys.executable, "scripts/select_cases.py", "all-200", "auto", profile, side], cwd=ROOT)
    rows = json.loads(data)["include"]
    return {r["case"]: r for r in rows}


class NativeReplayTests(unittest.TestCase):
    def test_both_sides_keep_native_runners_and_target_isolation(self):
        catalog = json.loads((ROOT / "scripts/native-replay.json").read_text())
        history = json.loads((ROOT / "cases/source-build-history.json").read_text())
        for side in ("source", "target"):
            auto = matrix(side, "auto")
            replay = matrix(side, "native-replay")
            self.assertEqual(len(replay), 200)
            self.assertEqual(set(auto), set(replay))
            for cid, row in replay.items():
                self.assertEqual(row["runner"], auto[cid]["runner"])
                self.assertNotIn("profile", auto[cid])
                expected = catalog.get(cid, {}).get("profile", "auto")
                if side == "target" and expected != "paired-pool":
                    expected = "auto"
                self.assertEqual(row["profile"], expected)
                if expected == "source-history-auto":
                    self.assertEqual(history[cid]["status"], "successful")
        self.assertTrue(any(r["profile"] == "paired-pool" for r in replay.values()))
