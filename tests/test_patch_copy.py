import tempfile
import unittest
from pathlib import Path

from scripts.apply_submission_patch import copy_tree


class CopyTreeTests(unittest.TestCase):
    def test_copy_tree_isolates_pristine_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            target = root / "target"
            source.mkdir()
            original = source / "file.txt"
            original.write_text("before", encoding="utf-8")

            copy_tree(source, target)
            original.write_text("after", encoding="utf-8")

            self.assertEqual((target / "file.txt").read_text(encoding="utf-8"), "before")


if __name__ == "__main__":
    unittest.main()
