"""Apply a reviewed Build-Depends addition to a disposable patched runtime."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from ubuntu_archive import SNAPSHOT, acquire, snapshot_index


def build_depends(text):
    match = re.search(r"(?m)^Build-Depends:([^\n]*(?:\n[ \t][^\n]*)*)", text)
    if not match:
        raise ValueError("missing Build-Depends")
    return [" ".join(x.split()) for x in match[1].split(",") if x.strip()]


def extend(runtime, workspace, patch):
    lock_path = runtime / "config/dependency-lock.json"
    lock = json.loads(lock_path.read_text())
    arch = {"aarch64": "arm64", "x86_64": "amd64"}[lock["target_arch"]]
    recipe, = (runtime / "input").glob("*.dsc")
    tar, = recipe.parent.glob("*.debian.tar.*")
    control = subprocess.check_output(
        ["tar", "-xOf", tar, "debian/control"], text=True
    )
    text = recipe.read_text()
    previous = build_depends(text)
    current = build_depends(control)
    addition, = [item for item in current if item not in previous]
    if [item for item in current if item != addition] != previous:
        raise ValueError("only a single additional build dependency is supported")
    name = addition.split()[0]
    packages = lock["dependencies"]
    if name == "libssl-dev" and "-questing-" in lock["case_id"]:
        config, = (runtime / "config").glob("*buildconfig")
        original = config.read_text()
        adjusted_command, count = re.subn(
            r" '-mLaunchpad Build Daemon <buildd@[\w.-]+\.buildd>'", "", original
        )
        if count != 1:
            raise ValueError("expected one Launchpad maintainer override")
        config.write_text(adjusted_command)
        (workspace / "effective-buildconfig-before-maintainer.txt").write_text(original)
        version, = {p["version"] for p in packages if p["package"].startswith("libssl3")}
        snapshot = SNAPSHOT + "/20250713T120000Z"
        directory = runtime / "dependencies" / f"ubuntu-questing-{arch}"
        with tempfile.TemporaryDirectory() as temp:
            record = snapshot_index(snapshot, "questing", "main", Path(temp),
                                    {name: version}, arch)[name]
        if record["Architecture"] != arch:
            raise ValueError("architecture mismatch")
        entry = acquire(name, version, record, snapshot, directory, arch)
        if not entry or not entry["snapshot_sha256_verified"]:
            raise ValueError("snapshot download failed")
        keys = ("package", "version", "arch", "filename", "sha256")
        packages.append({key: entry[key] for key in keys})
        lock["dependency_count"] = len(packages)
        lock_path.write_text(json.dumps(lock, indent=2))
    elif name == "python3-pytest-runner" and "-jammy-" in lock["case_id"]:
        entry, = [p for p in packages if p["package"] == name]
        package = runtime / "dependencies/ubuntu-jammy-all" / entry["filename"]
        if hashlib.sha256(package.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("pool hash mismatch")
    else:
        raise ValueError(f"unreviewed addition {addition}")
    if text.startswith("-----BEGIN PGP SIGNED MESSAGE-----"):
        text = text.split("\n\n", 1)[1].split("\n-----BEGIN PGP SIGNATURE-----", 1)[0]
    adjusted = text.replace("Build-Depends:", f"Build-Depends: {addition},", 1)
    replacement = recipe.with_suffix(".new")
    replacement.write_text(adjusted.rstrip() + "\n")
    replacement.replace(recipe)
    (workspace / "effective-recipe-patched.dsc").write_text(adjusted)
    audit = dict(policy="extend", addition=addition, package=entry,
                 patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest())
    (workspace / "dependency-extension.json").write_text(json.dumps(audit, indent=2))
    print(audit, file=sys.stderr)


if __name__ == "__main__":
    extend(*map(Path, sys.argv[1:]))
