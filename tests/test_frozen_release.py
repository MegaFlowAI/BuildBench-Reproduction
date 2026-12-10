import hashlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frozen_release


class RuntimeAssetTests(unittest.TestCase):
    def test_extracts_only_safe_regular_runtime_asset_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "signed.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                data = b"grub signatures"
                member = tarfile.TarInfo("grubx64.efi.signed")
                member.size = len(data)
                bundle.addfile(member, io.BytesIO(data))
            record = {
                "file": archive.name,
                "bytes": archive.stat().st_size,
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "target": "grub2-signed",
            }
            with patch.object(frozen_release, "download", return_value=archive):
                destination = frozen_release.extract_runtime_assets(record, root, root / "work")

            self.assertEqual((destination / "grubx64.efi.signed").read_bytes(), b"grub signatures")

    def test_rejects_runtime_asset_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "signed.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                data = b"unsafe"
                member = tarfile.TarInfo("../escape")
                member.size = len(data)
                bundle.addfile(member, io.BytesIO(data))
            record = {"file": archive.name, "bytes": 1, "sha256": "unused", "target": "grub2-signed"}
            with patch.object(frozen_release, "download", return_value=archive):
                with self.assertRaises(ValueError):
                    frozen_release.extract_runtime_assets(record, root, root / "work")


if __name__ == "__main__":
    unittest.main()
