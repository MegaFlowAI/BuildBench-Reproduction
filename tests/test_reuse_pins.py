import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from reuse_pins import PLANS, expected, unpack, validate


class ReuseTest(unittest.TestCase):
    def test_origin(self):
        run = dict(head_repository={"full_name": "a/b"}, head_branch="main",
                   event="workflow_dispatch", path=".github/workflows/reproduce.yml",
                   run_attempt=1, status="completed", conclusion="failure")
        jobs = [dict(name="rebuild (hip57, ubuntu-24.04-arm)", conclusion="success")]
        validate(run, "a/b", jobs, "hip57")
        for bad in (dict(head_branch="other"), dict(run_attempt=2), dict(event="pull_request"),
                    dict(head_repository={"full_name": "fork/b"})):
            with self.assertRaises(ValueError):
                validate(run | bad, "a/b", jobs, "hip57")
        with self.assertRaises(ValueError):
            validate(run, "a/b", [], "hip57")

    def test_same_build_and_install(self):
        plan = PLANS["hip57"]
        name = plan["pins"][0]
        row = dict(package=name, arch="arm64", version=plan["version"], sha256="a"*64,
                   filename=f"{name}_{plan['version']}_arm64.deb")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def write(name, obj):
                (root / (name + ".json")).write_text(json.dumps(obj))
            write("runtime-settings", dict(runtime_profile="paired-builder-rebuild",
                  rebuilt_dependency_source=plan["sha256"], dependency_builder=plan["alternate_builder"]))
            write("effective-lock-baseline-1", dict(dependencies=[row]))
            write("rebuilt-dependencies", [row])
            write("source-dependencies", dict(origins={row["filename"]: "rebuilt:rocm-hipamd_5.7.1-3.dsc"}))
            write("installation-audit", dict(status="verified", attempts={"1": {"installed": {name: plan["version"]}}}))
            self.assertEqual(expected(root, "hip57", "source-history-builder-rebuild"), {row["filename"]: "a"*64})
            with self.assertRaises(ValueError):
                expected(root, "hip57", "paired-rebuild")
            write("installation-audit", dict(status="verified", attempts={"1": {"installed": {}}}))
            with self.assertRaises(ValueError):
                expected(root, "hip57", "paired-builder-rebuild")

    def test_hash_and_paths(self):
        name = "libamdhip64-5_5.7.1-3_arm64.deb"
        def restore(extra=None, content=b"ok"):
            stream = io.BytesIO()
            with ZipFile(stream, "w") as z:
                z.writestr(name, content)
                if extra:
                    z.writestr(extra, b"error")
            stream.seek(0)
            digest = "sha256:" + hashlib.sha256(stream.getvalue()).hexdigest()
            with tempfile.TemporaryDirectory() as temp:
                dest = Path(temp) / "restore"
                unpack(stream, digest, PLANS["hip57"], {name: hashlib.sha256(b"ok").hexdigest()}, dest)
                self.assertEqual([name], [p.name for p in dest.iterdir()])
        restore("unrelated.txt")
        for path in ("../package", "rebuild-origin.json"):
            with self.assertRaises(ValueError):
                restore(path)
        with self.assertRaises(ValueError):
            restore(content=b"different")
