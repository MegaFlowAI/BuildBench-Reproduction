import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from unittest.mock import patch

from scripts.fetch_pair_evidence import available, extract, select


ROOT = Path(__file__).resolve().parents[1]


def matrix(side, profile):
    data = subprocess.check_output(
        [sys.executable, "scripts/select_cases.py", "all-200", "auto", profile, side], cwd=ROOT)
    rows = json.loads(data)["include"]
    return {r["case"]: r for r in rows}


class NativeReplayTests(unittest.TestCase):
    def test_source_history_can_reuse_the_original_rebuild(self):
        case = "launchpad-resolute-arm64-amd64-gdb-mingw-w64-3586e57f81c1"
        cmd = [sys.executable, "scripts/select_cases.py", case, "auto", "source-history-rebuild"]
        row, = json.loads(subprocess.check_output(cmd + ["source"], cwd=ROOT))["include"]
        self.assertEqual(row["recipe"], "mingw28")
        target = subprocess.run(cmd + ["target"], cwd=ROOT, capture_output=True)
        self.assertNotEqual(target.returncode, 0)
        self.assertIn(b"restricted to source", target.stderr)

    def test_history_builder_is_only_a_source_control(self):
        case = "launchpad-oracular-arm64-amd64-mpi4py-5fd5bd9111dc"
        cmd = [sys.executable, "scripts/select_cases.py", case, "auto", "source-history-builder-rebuild"]
        row, = json.loads(subprocess.check_output(cmd + ["source"], cwd=ROOT))["include"]
        self.assertEqual(row["recipe"], "hip57")
        target = subprocess.run(cmd + ["target"], cwd=ROOT, capture_output=True)
        self.assertNotEqual(target.returncode, 0)
        self.assertIn(b"restricted to source", target.stderr)

    @patch("scripts.fetch_pair_evidence.time.sleep")
    @patch("scripts.fetch_pair_evidence.subprocess.check_output")
    def test_concurrent_target_uploads_and_bounded_wait(self, query, sleep):
        pending = b'[{"artifacts":[]}]'
        ready = b'[{"artifacts":[{"name":"evidence-c1-attempt-1","expired":false}]}]'
        running = b'{"status":"in_progress"}'
        query.side_effect = [pending, running, ready]
        self.assertIn("c1", available("run", {"c1"}, "target")[1])
        sleep.assert_called_once_with(10)
        sleep.reset_mock()
        query.side_effect = [pending, b'{"status":"completed"}', ready, pending, ready]
        self.assertIn("c1", available("run", {"c1"}, "target")[1])
        self.assertEqual(available("run", {"c1"}, "source"), (1, {}))
        self.assertIn("c1", available("run", {"c1"}, "target")[1])
        sleep.assert_not_called()
        query.side_effect = [pending] + [running, pending] * 5
        self.assertEqual(available("run", {"c1"}, "target"), (1, {}))
        self.assertEqual(sum(c.args[0] for c in sleep.call_args_list), 180)

    def test_source_ssl_rebuild_never_selects_a_target_job(self):
        case = "launchpad-questing-arm64-amd64-ktorrent-2fd1a05c0635"
        cmd = [sys.executable, "scripts/select_cases.py", case, "auto", "source-ssl-dev-rebuild"]
        data = json.loads(subprocess.check_output(cmd + ["source"], cwd=ROOT))
        self.assertEqual(data["include"][0]["recipe"], "unwind")
        target = subprocess.run(cmd + ["target"], cwd=ROOT, capture_output=True)
        self.assertNotEqual(target.returncode, 0)
        self.assertIn(b"restricted to source", target.stderr)

    def test_full_binary_control_only_expands_arch_only_builds(self):
        history = json.loads((ROOT / "cases/source-build-history.json").read_text())
        cases = json.loads((ROOT / "cases.json").read_text())
        valid = next(c for c, h in history.items() if h.get("mode") == "-b"
                     and h["status"] == "successful" and cases[c]["mode"] == "-B")
        invalid = next(c for c in cases if cases[c]["mode"] == "-b")
        for side in ("source", "target"):
            cmd = [sys.executable, "scripts/select_cases.py", valid, "auto", "paired-binary-probe", side]
            result = json.loads(subprocess.check_output(cmd, cwd=ROOT))
            self.assertEqual(result["include"][0]["case"], valid)
            cmd[2] += "," + invalid
            bad = subprocess.run(cmd, cwd=ROOT, capture_output=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn(b"arch-only target", bad.stderr)

    def test_late_artifacts_and_first_attempt_only(self):
        pages = [{"artifacts": [{"name": f"build-log-{i}", "expired": False}
                                for i in range(100)]} for _ in range(3)]
        wanted = {"name": "evidence-c1-attempt-1", "expired": False}
        pages.append({"artifacts": [wanted, {"name": "evidence-c1-attempt-2", "expired": False},
                                    {"name": "evidence-c2-attempt-1", "expired": True}]})
        self.assertEqual(select(pages, {"c1", "c2"}), {"c1": wanted})
        with self.assertRaises(ValueError):
            select(pages + [pages[-1]], {"c1"})

    def test_evidence_is_bound_to_archive_run_commit_case_and_side(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr("report.json", json.dumps(dict(mode="source", case_id="c1", run_url="url", commit="sha")))
            z.writestr("unneeded.log", "ignored")
        digest = "sha256:" + hashlib.sha256(stream.getvalue()).hexdigest()
        artifact = {"digest": digest, "workflow_run": {"head_sha": "sha"}}
        with tempfile.TemporaryDirectory() as tmp:
            for key, case, url, mode in [(dict(artifact, digest="bad"), "c1", "url", "source"),
                                         (dict(artifact, workflow_run={"head_sha": "other"}), "c1", "url", "source"),
                                         (artifact, "c1", "url", "baseline"), (artifact, "c1", "wrong", "source"),
                                         (artifact, "other", "url", "source")]:
                with self.assertRaises(ValueError):
                    extract(io.BytesIO(stream.getvalue()), key, case, url, mode, Path(tmp))
            extract(io.BytesIO(stream.getvalue()), artifact, "c1", "url", "source", Path(tmp))
            self.assertEqual([p.name for p in (Path(tmp) / "c1").iterdir()], ["report.json"])

    def test_summary_separates_raw_reviewed_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            evidence, output = Path(tmp) / "in", Path(tmp) / "out"
            for cid, raw in (("first", "matched"), ("second", "mismatch")):
                row = dict(case_id=cid, mode="baseline", status="matched",
                           raw_baseline_status=raw, category="historical_failure_reproduced",
                           runtime_profile="paired-pool")
                if raw == "mismatch":
                    row["adjudication_method"] = "exact_receptor_failure_signature"
                (evidence / cid).mkdir(parents=True)
                (evidence / cid / "report.json").write_text(json.dumps(row))
            selection = {"include": [{"case": c} for c in ("first", "second", "missing")]}
            proc = subprocess.run(
                [sys.executable, "scripts/summarize_pilot.py", evidence, output, json.dumps(selection)],
                cwd=ROOT, env=dict(os.environ, BUILD_SIDE="target"), capture_output=True)
            self.assertEqual(proc.returncode, 1)
            summary = json.loads((output / "results.json").read_text(encoding="utf-8"))
            self.assertEqual([summary[k] for k in ("total", "matched", "raw_matched", "reviewed_matched")],
                             [3, 2, 1, 1])
            self.assertEqual(summary["cases"][-1]["category"], "evidence_missing")
            self.assertIn("paired-pool", (output / "results.md").read_text(encoding="utf-8"))

    def test_both_sides_keep_native_runners_and_target_isolation(self):
        catalog = json.loads((ROOT / "scripts/native-replay.json").read_text())
        history = json.loads((ROOT / "cases/source-build-history.json").read_text())
        logs = json.loads((ROOT / "scripts/source-build-logs.json").read_text())
        cases = json.loads((ROOT / "cases.json").read_text())
        closures = json.loads((ROOT / "scripts/native-closures.json").read_text())
        revisions = json.loads((ROOT / "scripts/packaging-revisions.json").read_text())
        for cid, closure in closures.items():
            self.assertEqual(catalog[cid]["profile"], "paired-pool")
            self.assertEqual(history[cid]["status"], "successful")
            self.assertEqual(set(closure["pool_sha256"]), {"amd64", "arm64"})
            for fingerprint in closure["pool_sha256"].values():
                self.assertRegex(fingerprint, r"^[0-9a-f]{64}$")
            self.assertTrue(closure["requires"])
        for side in ("source", "target"):
            auto = matrix(side, "auto")
            replay = matrix(side, "native-replay")
            self.assertEqual(len(replay), 200)
            self.assertTrue(any(r.get("recipe") for r in replay.values()))
            self.assertEqual(set(auto), set(replay))
            for cid, row in replay.items():
                self.assertEqual(row["runner"], auto[cid]["runner"])
                self.assertNotIn("profile", auto[cid])
                expected = catalog.get(cid, {}).get("profile", "auto")
                if side == "target" and expected == "source-history-builder-rebuild":
                    expected = "paired-builder-rebuild"
                elif side == "target" and expected not in {"paired-pool", "native-750m", "paired-rebuild",
                                                           "paired-revision", "paired-archive", "paired-native-buildd-path"}:
                    expected = "auto"
                self.assertEqual(row["profile"], expected)
                if cid == "launchpad-noble-arm64-amd64-urwid-51226e8a6f4a":
                    self.assertEqual(row["profile"], "paired-native-buildd-path")
                    self.assertGreater(catalog[cid]["target_run"], 0)
                    self.assertEqual(cases[cid]["mode"], "-b")
                self.assertNotIn("recipe", auto[cid])
                if expected == "source-ssl-dev-rebuild":
                    self.assertEqual(side, "source")
                    plan = json.loads((ROOT / "scripts/rebuild-pins.json").read_text())[row["recipe"]]
                    self.assertEqual(plan["compiler_control"], catalog[cid]["dependency_compiler_control"])
                    self.assertTrue(plan["binary_sha256"])
                    self.assertEqual(plan["arch"], cid.split("-")[2])
                elif expected in {"source-history-builder-rebuild", "paired-builder-rebuild"}:
                    plan = json.loads((ROOT / "scripts/rebuild-pins.json").read_text())[row["recipe"]]
                    self.assertEqual(history[cid]["mode"], "-B")
                    self.assertEqual(cases[cid]["mode"], "-b")
                    self.assertTrue(plan["alternate_builder"]["packages"])
                    self.assertEqual(plan["arch"], cid.split("-")[2])
                    self.assertEqual(plan["version"], cases[cid]["packages"][plan["pins"][0]])
                    self.assertGreater(catalog[cid]["target_run"], 0)
                elif expected == "paired-rebuild":
                    plan = json.loads((ROOT / "scripts/rebuild-pins.json").read_text())[row["recipe"]]
                    self.assertNotIn("compiler_control", plan)
                    self.assertEqual(plan["arch"], cid.split("-")[2])
                    self.assertEqual(plan["version"], cases[cid]["packages"][plan["pins"][0]])
                else:
                    self.assertNotIn("recipe", row)
                if "-libcrcutil-" in cid:
                    self.assertEqual(row["profile"], "native-750m")
                    self.assertEqual(cases[cid]["variants"][expected], {"cpus": "0.75"})
                else:
                    self.assertNotEqual(row["profile"], "native-750m")
                if cid in closures:
                    self.assertEqual(row["profile"], "paired-pool")
                if expected == "paired-revision":
                    rev = revisions[cid]
                    self.assertEqual(cases[cid]["packages"][rev["package"]], rev["before"])
                    self.assertEqual(set(rev["binary_sha256"]), {"amd64", "arm64"})
                    self.assertNotIn(cid, json.loads((ROOT / "scripts/shared-install.json").read_text()))
                if expected in {"source-history-auto", "source-pins-probe"}:
                    self.assertEqual(history[cid]["status"], "successful")
                if expected == "source-pins-probe":
                    ref = logs[cid]
                    self.assertEqual((ref["url"], ref["sha256"]),
                                     (history[cid]["log_url"], history[cid]["log_sha256"]))
                    self.assertTrue(ref["target_versions"])
                    for name, version in ref["target_versions"].items():
                        self.assertEqual(cases[cid]["packages"][name], version, (cid, name))
        self.assertTrue(any(r["profile"] == "paired-pool" for r in replay.values()))
