"""Resolve one native Ubuntu dependency source per selected lock, without replacing versions."""
import hashlib
import json
import lzma
import re
import subprocess
import sys
from pathlib import Path

PLANS = json.loads(Path(__file__).with_name("rebuild-pins.json").read_text())
BUILDER_PROFILES = {"paired-builder-rebuild", "source-history-builder-rebuild"}
REBUILD_PROFILES = {"paired-rebuild", "paired-native-rebuild", *BUILDER_PROFILES,
                    "source-ssl-dev-rebuild", "source-history-rebuild"}


def build_recipe(plan, profile):
    if profile not in BUILDER_PROFILES:
        return plan
    if not plan.get("alternate_builder"):
        raise ValueError("No alternate builder recorded for this dependency")
    recipe = dict(plan, builder=plan["alternate_builder"])
    if recipe["builder"].get("packages"):
        recipe["builder_packages"] = recipe["builder"]["packages"]
    recipe.pop("compiler_control", None)
    # The Plucky control and the separate Focal compiler produce different bytes.
    recipe.pop("binary_sha256", None)
    return recipe


def recipe_for(case):
    hits = [key for key, plan in PLANS.items()
            if plan["arch"] != case["architecture"]
            and case["packages"].get(plan["pins"][0]) == plan.get("binary_version", plan["version"])]
    if len(hits) != 1:
        raise ValueError(f"Expected exactly one dependency rebuild recipe, found {hits}")
    return hits[0]


def trixie_keyring(folder):
    """Pin all signing keys instead of trusting the download server."""
    keys = {
        "archive-key-12": "c2a9a16fde95e037bafd0fa6b7e31f41b4ff1e85851de5558f19a2a2f0e955e2",
        "archive-key-13": "6f1d277429dd7ffedcc6f8688a7ad9a458859b1139ffa026d1eeaadcbffb0da7",
        "release-13": "4d097bb93f83d731f475c5b92a0c2fcf108cfce1d4932792fca72d00b48d198b",
    }
    data = b""
    for key, digest in keys.items():
        blob = subprocess.check_output(["curl", "-fsSL", "--retry", "3", "--max-time", "60",
                                        f"https://ftp-master.debian.org/keys/{key}.asc"])
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError("Unexpected archive key: " + key)
        data += blob
    path = folder / "debian.gpg"
    path.write_bytes(subprocess.check_output(["gpg", "--dearmor"], input=data))
    return path.resolve()


def librarian_files(plan, folder):
    """For pre-snapshot uploads verify the pinned Launchpad dsc, then both archives."""
    files = plan["librarian"]
    name = plan["source"]
    dsc = f"{name}_{plan['version']}.dsc"
    def verified(filename, digest, size=None):
        if (not re.fullmatch(re.escape(name) + r"_[-A-Za-z0-9.+~]+", filename)
                or type(files[filename]) is not int):
            raise ValueError("Invalid Launchpad source file")
        url = f"https://launchpadlibrarian.net/{files[filename]}/{filename}"
        path = folder / filename
        subprocess.run(["curl", "-fsSL", "--retry", "4", "--max-time", "360", url, "-o", path], check=True)
        with path.open("rb") as stream:
            actual = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1048576), b""):
                actual.update(chunk)
            if (actual.hexdigest() != digest
                    or (size is not None and path.stat().st_size != int(size))):
                raise ValueError("Launchpad source checksum mismatch: " + filename)
        return path

    data = verified(dsc, plan["sha256"]).read_text().splitlines()
    if f"Source: {name}" not in data or f"Version: {plan['version']}" not in data:
        raise ValueError("Unexpected Launchpad source metadata")
    hashes = [f"{plan['sha256']}  {dsc}\n"]
    entries = re.findall(r"^ ([a-f0-9]{64}) +(\d+) +(\S+)$", "\n".join(data), re.M)
    if (len(entries) != 2 or {f for _, _, f in entries} != set(files) - {dsc}):
        raise ValueError("Unexpected Launchpad source inventory")
    for sha, size, filename in entries:
        verified(filename, sha, size)
        hashes.append(f"{sha}  {filename}\n")
    (folder / "SHA256SUMS").write_text("".join(hashes))


def source_files(plan, folder, alternate=False):
    """Verify the signed index and the original Ubuntu dsc digest before unpacking."""
    root = "https://snapshot.ubuntu.com/ubuntu/" + plan["snapshot"]
    suite = plan["suite"] + "-proposed"
    index = plan["component"] + "/source/Sources.xz"
    folder.mkdir()
    if "librarian" in plan and not alternate:
        return librarian_files(plan, folder)
    keyring = "/usr/share/keyrings/ubuntu-archive-keyring.gpg"
    mirror = alternate and not plan.get("alternate_builder", {}).get("snapshot")
    if mirror:
        if plan.get("source_mirror") != "trixie":
            raise ValueError("No independently verified mirror for this recipe")
        root, suite = "https://deb.debian.org/debian", "trixie"
        keyring = trixie_keyring(folder)
    def fetch(relative, name):
        path = folder / name
        subprocess.run(["curl", "-fsSL", "--retry", "4", "--max-time", "240",
                        root + "/" + relative, "-o", path], check=True)
        return path
    release = fetch(f"dists/{suite}/InRelease", "InRelease")
    subprocess.run(["gpgv", "--keyring", keyring, release], check=True)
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
    if mirror and {f: h for h, f in entries} != plan["ubuntu_files"]:
        raise ValueError("Mirror source differs from the Ubuntu source manifest")
    for sha, filename in entries:
        if not filename.startswith(name + "_"):
            raise ValueError("Unexpected source file")
        path = fetch(f"{directory}/{filename}", filename)
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError("Source file checksum mismatch: " + filename)
    (folder / "SHA256SUMS").write_text("".join(f"{h}  {f}\n" for h, f in entries))
    (folder / "Sources.xz").unlink()


if __name__ == "__main__":
    source_files(PLANS[sys.argv[1]], Path(sys.argv[2]), len(sys.argv) > 3 and sys.argv[3] in BUILDER_PROFILES)
