import gzip
import io
import json
import unittest

from scripts.installation_audit import audit, compare, installation


OBS = b"""[    2s] [1/1] preinstalling libx...
[    4s] [1/1] installing libx-1:2.0-3
[    6s] now finalizing build dir...
"""
INNER = b"""[   11s] I: Retrieving libx 1:2.0-3
[   12s] I: Retrieving libx-dev 1:2.0-3
[   16s] I: Configuring libx-dev:amd64...
[   18s] I: Base system installed successfully.
"""
PINS = {"libx": "1:2.0-3", "libx-dev": "1:2.0-3"}
LOCK = {"dependencies": [dict(package=n, version=v) for n, v in PINS.items()]}


class InstallationTests(unittest.TestCase):
    def test_native_inventory_checks_arch_including_arch_independent_packages(self):
        lock = {"dependencies": [dict(package="libx", version="1", arch="arm64"),
                                 dict(package="doc", version="2", arch="all")]}
        raw = (b"[buildbench] dpkg inventory begin\nBBDEP libx 1 installed arm64\n"
               b"BBDEP doc 2 installed all\n[buildbench] dpkg inventory end\n")
        def check(body):
            files = {"effective-lock-baseline-1.json": json.dumps(lock).encode(),
                     "result-baseline-1-test/build.log": body}
            return audit(files, lambda name: io.BytesIO(files[name]), {}, True)
        self.assertEqual(check(raw)["status"], "verified")
        for wrong in (raw.replace(b"arm64", b"amd64"), raw.replace(b" all", b""),
                      raw.replace(b" all", b" arm64")):
            self.assertEqual(check(wrong)["status"], "incomplete")

    def test_dpkg_inventory_supersedes_incomplete_bootstrap_messages(self):
        raw = (OBS + INNER + b"[   20s] [buildbench] dpkg inventory begin\n"
               b"[   20s] BBDEP libx 1:2.0-3 installed\n"
               b"[   20s] [buildbench] dpkg inventory end\n")
        item = installation(io.BytesIO(raw), PINS, True)
        self.assertTrue(item["complete"])
        self.assertEqual(item["installed"], {"libx": PINS["libx"]})
        for data in (OBS + INNER, raw[:-8], raw.replace(b"BBDEP libx", b"BBDEP extra"),
                     raw.replace(b"1:2.0-3 installed", b"1:3.0-3 installed")):
            self.assertFalse(installation(io.BytesIO(data), PINS, True)["complete"])

    def test_existing_dpkg_is_a_numbered_step_with_a_version(self):
        data = OBS.replace(b"1/1] installing", b"1/2] installing").replace(
            b"[    6s]", b"[    5s] [2/2] keeping dpkg-1.21.1ubuntu1\n[    6s]")
        pins = dict(PINS, dpkg="1.21.1ubuntu1")
        self.assertTrue(installation(io.BytesIO(data), pins)["complete"])
        self.assertFalse(installation(io.BytesIO(data), dict(pins, dpkg="1.20"))["complete"])

    def test_distinguish_bootstrap_from_configured_packages(self):
        row = installation(io.BytesIO(OBS + INNER), PINS)
        self.assertTrue(row["complete"])
        self.assertEqual(row["installed"], {"libx-dev": "1:2.0-3"})
        self.assertEqual(row["unconfirmed"], ["libx"])
        for broken in (INNER[:-16], INNER.replace(b"1:2", b"2:3"),
                       OBS.replace(b"1/1", b"1/2"), OBS.replace(b"1:2", b"1:3")):
            self.assertFalse(installation(io.BytesIO(broken), PINS)["complete"])

    def test_archives_gzip_and_retries(self):
        data = {"result-baseline-1-a/build.log.gz": gzip.compress(OBS),
                "effective-lock-baseline-1.json": json.dumps(LOCK).encode()}
        def run(count):
            report = {"timings": {f"timing-baseline-{i+1}": {} for i in range(count)}}
            return audit(data.keys(), lambda name: io.BytesIO(data[name]), report)
        first = run(1)
        self.assertEqual(first["status"], "verified")
        self.assertEqual(run(2)["status"], "missing")
        data.update({"result-baseline-2-b/build.log": OBS + INNER,
                     "effective-lock-baseline-2.json": json.dumps(LOCK).encode()})
        self.assertEqual(run(2)["status"], "changed_between_attempts")
        data["result-baseline-1-b/build.log"] = OBS
        self.assertEqual(run(2)["status"], "ambiguous")

    def test_equal_lock_does_not_prove_installed_state(self):
        def side(raw):
            return dict(status="verified", attempts={"1": installation(io.BytesIO(raw), PINS)})
        s, t = side(OBS), side(OBS + INNER)
        meta = {"shared_toolchains": ["libx"], "native_closure": {
            "requires": [["libx", PINS["libx"], "libx-dev", PINS["libx-dev"]]]}}
        check = compare(s, t, LOCK, LOCK, meta)
        self.assertEqual(check["common_pin_differences"], ["libx", "libx-dev"])
        self.assertEqual(check["missing_toolchains"], ["libx"])
        self.assertFalse(check["native_edges"][0]["source_installed"])
        self.assertEqual(compare(s, s, LOCK, LOCK, meta)["status"], "common_pins_aligned")
        strict = dict(meta, inventory_sha256="inventory-with-architectures")
        self.assertEqual(compare(s, s, LOCK, LOCK, strict)["status"], "unverified")
        for version in ("1:2.0-3", "other"):
            checked = compare(s, s, LOCK, LOCK, {"shared_install": {"libx-dev": version}})
            self.assertEqual(checked["missing_required"], ["libx-dev"])
        self.assertFalse(compare(s, s, LOCK, LOCK, {"shared_install": {"libx": "1:2.0-3"}})["missing_required"])
        self.assertEqual(compare(s, dict(status="missing"), LOCK, LOCK, meta)["status"], "unverified")
