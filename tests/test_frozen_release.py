import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frozen_release


class DownloadTests(unittest.TestCase):
    def test_retries_curl_failure_then_checks_the_content_before_publishing(self):
        data = b"frozen dependency"
        record = {"file": "case.tar.zst", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            attempts = []

            def transfer(command, *, check):
                partial = Path(command[command.index("--output") + 1])
                self.assertFalse(partial.exists())
                self.assertFalse((work / record["file"]).exists())
                attempts.append(command)
                if len(attempts) == 1:
                    partial.write_bytes(b"partial")
                    raise subprocess.CalledProcessError(22, command)
                partial.write_bytes(b"x" * len(data) if len(attempts) == 2 else data)

            with patch.object(frozen_release.subprocess, "run", side_effect=transfer), \
                    patch.object(frozen_release.time, "sleep"):
                result = frozen_release.download(record, work, record["file"])
            self.assertEqual(result.read_bytes(), data)
            self.assertEqual(len(attempts), 3)
            self.assertFalse((work / "case.tar.zst.partial").exists())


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
