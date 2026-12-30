import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pair_controls import assess
from pilot import case_path, read_json
from source_control import plan, save


class Controls(unittest.TestCase):
    def test_matching_native_directions_and_preserved_release(self):
        def runners(side):
            output = subprocess.check_output([sys.executable, "scripts/select_cases.py",
                                              "all-200", "auto", "auto", side])
            return {r["case"]: r["runner"] for r in json.loads(output)["include"]}
        a, b = runners("source"), runners("target")
        self.assertEqual(a.keys(), b.keys())
        self.assertEqual(len(a), 200)
        self.assertEqual(sum(x.endswith("-arm") for x in a.values()), 100)
        for cid in a:
            self.assertNotEqual(a[cid], b[cid])
            self.assertEqual(a[cid].removesuffix("-arm"), b[cid].removesuffix("-arm"))

    def test_native_compiler_and_runtime_mapping(self):
        rows = [dict(package=p, version="1", arch="arm64") for p in
                ("gcc-14-aarch64-linux-gnu", "libgomp1", "libc6-arm64-cross")]
        want, _ = plan(rows, "arm64", "amd64")
        self.assertEqual(set(want), {(p, "1") for p in (
            "gcc-14-x86-64-linux-gnu", "libgomp1", "libquadmath0", "libc6-arm64-cross")})

    def test_cross_build_keeps_both_binutils_and_projects_native_runtime(self):
        rows = [dict(package=p, version="11.2.0-12ubuntu1", arch="arm64") for p in
                ("binutils-aarch64-linux-gnu", "binutils-x86-64-linux-gnu", "libhwasan0", "libgomp1")]
        want, _ = plan(rows, "arm64", "amd64")
        self.assertEqual({name for name, _ in want}, {
            "binutils-aarch64-linux-gnu", "binutils-x86-64-linux-gnu", "libquadmath0", "libgomp1"})

    def test_missing_or_mismatched_control_never_passes(self):
        cid = "launchpad-resolute-amd64-arm64-hippomocks-f6b540954c90"
        with tempfile.TemporaryDirectory() as tmp:
            s, t = Path(tmp)/"source", Path(tmp)/"target"
            s.mkdir()
            t.mkdir()
            self.assertEqual(assess(cid, s, t)["outcome"], "missing_evidence")
            for folder, cpu, img in [(s, "x86_64", "ubuntu24"), (t, "aarch64", "ubuntu24-arm64")]:
                save(folder/"case.json", read_json(case_path(cid)/"case.json"))
                save(folder/"host.json", dict(machine=cpu, runner_image=img))
                save(folder/"runtime-settings.json", dict(jobs=4))
                save(folder/"input-audit.json", dict(reference_sha256="a"))
                save(folder/"effective-lock-baseline-1.json", dict(target_arch=cpu, dependencies=[
                    dict(package="dpkg", version="1", arch="arm64" if folder==t else "amd64")]))
            save(s/"target-version-pins.json", read_json(t/"effective-lock-baseline-1.json"))
            save(t/"baseline-verdict.json", dict(status="matched"))
            save(t/"report.json", dict(mode="baseline", status="matched", reference_sha256="a",
                                       category="historical_failure_reproduced"))
            save(s/"report.json", dict(mode="source", category="source_succeeded"))
            proof = dict(case_id=cid, native_build_succeeded=True, source_arch="amd64",
                         validator_exit=0, build_exit_code=0, binaries=[dict(Architecture="amd64")])
            save(s/"source-verdict.json", proof)
            self.assertEqual(assess(cid, s, t)["outcome"], "paired")
            save(s/"runtime-settings.json", dict(jobs=1))
            self.assertEqual(assess(cid, s, t)["outcome"], "conditions_differ")
            save(s/"source-verdict.json", {**proof, "binaries": [dict(Architecture="all")]})
            self.assertFalse(assess(cid, s, t)["source_native_success"])
