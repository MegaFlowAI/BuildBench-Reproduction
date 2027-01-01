"""Resolve one native Ubuntu dependency source per selected lock, without replacing versions."""
import hashlib
import json
import lzma
import re
import subprocess
import sys
from pathlib import Path

PLANS = json.loads(Path(__file__).with_name("rebuild-pins.json").read_text())
REBUILD_PROFILES = {"paired-rebuild", "paired-native-rebuild", "paired-builder-rebuild"}


def build_recipe(plan, profile):
    if profile != "paired-builder-rebuild":
        return plan
    if not plan.get("alternate_builder"):
        raise ValueError("No alternate builder recorded for this dependency")
    recipe = dict(plan, builder=plan["alternate_builder"])
    recipe.pop("compiler_control", None)
    return recipe


def recipe_for(case):
    hits = [key for key, plan in PLANS.items()
            if plan["arch"] != case["architecture"]
            and case["packages"].get(plan["pins"][0]) == plan["version"]]
    if len(hits) != 1:
        raise ValueError(f"Expected exactly one dependency rebuild recipe, found {hits}")
    return hits[0]


def source_files(plan, folder):
    """Verify both the Ubuntu signature and the exact dsc digest before unpacking."""
    root = "https://snapshot.ubuntu.com/ubuntu/" + plan["snapshot"]
    suite = plan["suite"] + "-proposed"
    index = plan["component"] + "/source/Sources.xz"
    folder.mkdir()
    def fetch(relative, name):
        path = folder / name
        subprocess.run(["curl", "-fsSL", "--retry", "4", "--max-time", "240",
                        root + "/" + relative, "-o", path], check=True)
        return path
    release = fetch(f"dists/{suite}/InRelease", "InRelease")
    subprocess.run(["gpgv", "--keyring", "/usr/share/keyrings/ubuntu-archive-keyring.gpg", release], check=True)
    data = fetch(f"dists/{suite}/{index}", "Sources.xz")
    sha = hashlib.sha256(data.read_bytes()).hexdigest()
    if not re.search(rf"^ {sha}\s+{data.stat().st_size}\s+{re.escape(index)}$",
                     release.read_text(), re.MULTILINE):
        raise ValueError("Unsigned source index")
    name, version = plan["source"], plan["version"]
    record, = [s for s in lzma.open(data, "rt").read().split("\n\n")
               if s.startswith(f"Package: {name}\n") and f"Version: {version}" in s.splitlines()]
    directory, = re.findall(r"^Directory: (pool/[-a-z0-9.+/]+)$", record, re.MULTILINE)
    entries = re.findall(r"^ ([a-f0-9]{64}) +\d+ ([-a-zA-Z0-9.+~_]+)$", record, re.MULTILINE)
    if (plan["sha256"], f"{name}_{version}.dsc") not in entries or len(entries) < 2:
        raise ValueError("Unexpected source record")
    for sha, filename in entries:
        if not filename.startswith(name + "_"):
            raise ValueError("Unexpected source file")
        path = fetch(f"{directory}/{filename}", filename)
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError("Source file checksum mismatch: " + filename)
    (folder / "SHA256SUMS").write_text("".join(f"{h}  {f}\n" for h, f in entries))
    (folder / "Sources.xz").unlink()


if __name__ == "__main__":
    source_files(PLANS[sys.argv[1]], Path(sys.argv[2]))
