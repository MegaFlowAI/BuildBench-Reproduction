import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from gcc_checks import BOARDS, GROUPS, PARTS, VECTORS, verify


class ParallelChecks(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.tree = "5" * 64
        for name in PARTS:
            group, board = name.split("-")
            path = self.root / name
            path.mkdir()
            for filename in ("tree.sha256", "build-packages.tsv", "compiler.sha256"):
                (path / filename).write_text(self.tree + "\n")
            if group == "core":
                (path / "test-summary").write_text("=== libstdc++ Summary ===\n")
            for tool in GROUPS[group]:
                drivers = ["aarch64.exp"] if group == "core" else [
                    "sve/acle/" + VECTORS[0], "sme2/" + VECTORS[1]]
                lines = [f"Running target {BOARDS[board]}"]
                for driver in drivers:
                    lines.extend([f"Running /s/testsuite/{tool}.target/aarch64/{driver} ...",
                                  "PASS: example", "FAIL: other"])
                lines.extend([f"       === {tool} Summary ===", "# of expected passes   2"])
                (path / f"{tool}.sum").write_text("\n".join(lines))

    def test_two_boards_six_required_results_with_raw_failures(self):
        rows = verify(self.root, self.tree)["checks"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows["cxx-ssp"]["tools"]["g++"]["failures"], 2)
        self.assertEqual(rows["c-standard"]["tools"]["gcc"]["passes"], 2)

    def test_join_rejects_missing_truncated_or_unrelated_checks(self):
        for name, value in [
            ("c-ssp/compiler.sha256", "other"), ("core-ssp/build-packages.tsv", "other"),
            ("cxx-standard/tree.sha256", "8" * 64), ("core-ssp/test-summary", ""),
            ("c-standard/gcc.sum", "Running target unix\nPASS: test\n"),
            ("cxx-standard/g++.sum", (self.root / "cxx-ssp/g++.sum").read_text()),
            ("core-standard/gcc.sum", (self.root / "c-standard/gcc.sum").read_text()),
            ("c-standard/gcc.sum", (self.root / "c-standard/gcc.sum").read_text().replace(VECTORS[1], "x.exp")),
        ]:
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_text()
                path.write_text(value)
                with self.assertRaises(ValueError):
                    verify(self.root, self.tree)
                path.write_text(original)
        (self.root / "c-ssp/gcc.sum").unlink()
        with self.assertRaises(FileNotFoundError):
            verify(self.root, self.tree)
