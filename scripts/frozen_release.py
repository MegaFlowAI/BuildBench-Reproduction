#!/usr/bin/env python3
"""Select published case bundles and verify Release downloads before loading them."""

import argparse
import hashlib
import gzip
import json
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path, PurePosixPath

from export_frozen_case import ARCHITECTURES, sha256


ROOT = Path(__file__).resolve().parents[1]
RELEASE = "https://github.com/MegaFlowAI/BuildBench-Reproduction/releases/download/frozen-cases-v1"
RUNNERS = {"amd64": "ubuntu-24.04", "arm64": "ubuntu-24.04-arm"}
GRUB_ARM = "https://ports.ubuntu.com/ubuntu-ports/dists/focal-proposed/main/uefi/grub2-arm64/2.04-1ubuntu44.2/"
GRUB_ARM_SUMS = "06fc2c5c975cff62ab7b3e538f8ad5760e241c8269bf88d2946a20cbdef0e36a"
GRUB_AMD = "https://archive.ubuntu.com/ubuntu/dists/focal-proposed/main/uefi/grub2-amd64/2.04-1ubuntu44.2/"
GRUB_AMD_SUMS = "cad038dc3fb6342d9ef60cf10cb2d12fb7ab7ee48244d3e7ccfb07a89cf82056"


def frozen_cases():
    cases = {}
    for arch, (_, direction, _) in ARCHITECTURES.items():
        for path in sorted((ROOT / "cases" / direction).glob("*/asset.json")):
            case = path.parent.name
            if case in cases or not re.fullmatch(r"launchpad-[a-z0-9-]+", case):
                raise ValueError(f"Invalid or duplicate published case: {case}")
            cases[case] = (arch, path)
    return cases


def available_cases(cases, assets, repairs):
    runtimes = json.loads((ROOT / "cases/runtimes.json").read_text())
    uploaded = {asset["name"]: (asset["size"], asset["digest"])
                for asset in assets if asset["state"] == "uploaded"}

    def is_published(record):
        return uploaded.get(record["file"]) == (record["bytes"], "sha256:" + record["sha256"])

    blocked = {
        case for repair in repairs
        if "asset" not in repair or not is_published(repair["asset"])
        for case in repair["cases"]
    }
    return {
        case: (arch, path) for case, (arch, path) in cases.items()
        if case not in blocked and is_published(runtimes[arch])
        and is_published(json.loads(path.read_text()))
    }


def select(selection, release_assets):
    cases = frozen_cases()
    if release_assets:
        pages = json.loads(release_assets.read_text())
        repairs = json.loads((ROOT / "cases/integrity-repairs.json").read_text())
        cases = available_cases(cases, (asset for page in pages for asset in page), repairs)
    if selection == "all" or selection in RUNNERS:
        selected = [case for case, (arch, _) in cases.items()
                    if selection in {"all", arch}]
    else:
        selected = list(dict.fromkeys(case.strip() for case in selection.split(",")))
    if not selected or not all(case in cases for case in selected):
        raise SystemExit("Selection must identify published case bundles")
    print(json.dumps({"include": [
        {"case": case, "runner": RUNNERS[cases[case][0]]} for case in selected
    ]}, separators=(",", ":")))


def download(record, work, file_name):
    if record["file"] != file_name or not re.fullmatch(r"[a-z0-9][a-z0-9._+~-]+", file_name):
        raise ValueError("Invalid asset name")
    destination = work / file_name
    url = record.get("origin", f"{RELEASE}/{file_name}")
    temporary = work / (file_name + ".partial")
    for attempt, delay in enumerate((0, 5, 10, 20, 40), start=1):
        if delay:
            time.sleep(delay)
        temporary.unlink(missing_ok=True)
        try:
            subprocess.run([
                "curl", "--fail", "--location", "--silent", "--show-error",
                "--connect-timeout", "30", "--max-time", "1800", "--output", temporary, url,
            ], check=True)
        except subprocess.CalledProcessError as error:
            print(f"Download attempt {attempt}/5 for {file_name} failed: curl exit {error.returncode}", flush=True)
            temporary.unlink(missing_ok=True)
            continue
        size = temporary.stat().st_size
        digest = sha256(temporary)
        if size == record["bytes"] and digest == record["sha256"]:
            temporary.replace(destination)
            print(f"Verified {file_name}", flush=True)
            return destination
        print(
            f"Checksum attempt {attempt}/5 for {file_name}: got {size} bytes "
            f"{digest} expected {record['bytes']} bytes {record['sha256']}",
            flush=True,
        )
    temporary.unlink(missing_ok=True)
    raise ValueError(f"Could not download and verify asset after 5 attempts: {file_name}")


def apply_repairs(case, case_root, work):
    repairs = json.loads((ROOT / "cases/integrity-repairs.json").read_text())
    applied = {repair["file"]: repair for repair in repairs if case in repair["cases"]}
    if not applied:
        return
    manifest = json.loads((case_root / "manifest.json").read_text())
    build = manifest["build"]
    lock_path = case_root / build["dependency_lock"]
    lock = json.loads(lock_path.read_text())
    entries = {entry["filename"]: entry for entry in lock["dependencies"]}
    directories = {name.rsplit("-", 1)[1]: case_root / name for name in build["dependency_dirs"]}
    for name, repair in applied.items():
        entry = entries[name]
        target = directories[entry["arch"]] / name
        if sha256(target) != repair["archived_sha256"] or entry["sha256"] != repair["archived_sha256"]:
            raise ValueError(f"Unexpected original dependency bytes: {name}")
        asset = repair["asset"]
        downloaded = download(asset, work, "recovered-" + asset["sha256"] + ".deb")
        actual = subprocess.check_output([
            "dpkg-deb", "-f", downloaded, "Package", "Version", "Architecture",
        ], text=True)
        replacement = repair.get("replacement")
        expected = dict(zip(("Package", "Version", "Architecture"),
                            (entry["package"], entry["version"], entry["arch"])))
        if replacement:
            expected = dict(zip(("Package", "Version", "Architecture"),
                                (replacement["package"], replacement["version"],
                                 replacement["arch"])))
        if dict(line.split(": ", 1) for line in actual.splitlines()) != expected:
            raise ValueError(f"Recovered package identity changed: {name}")
        if replacement:
            replacement_path = directories[replacement["arch"]] / replacement["filename"]
            target.unlink()
            shutil.copyfile(downloaded, replacement_path)
            entry["filename"] = replacement["filename"]
            entry["version"] = replacement["version"]
            entry["arch"] = replacement["arch"]
        else:
            shutil.copyfile(downloaded, target)
        entry["sha256"] = asset["sha256"]
    lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    (work / "dependency-repairs.json").write_text(json.dumps(list(applied.values()), indent=2) + "\n")


def verify_metadata_file(path, case_root, root):
    """Verify a Git metadata file against the packaged case.

    Git 里可能比 Release 资产多出一些文件（例如压缩后的参考日志
    logs/target-failure.log.gz），这类文件不参与逐字节比较；如果 Git
    里是 .gz 而资产里是对应的未压缩文件，则解压后比较。
    """
    packaged = case_root / path.relative_to(root)
    if packaged.is_file():
        if sha256(path) == sha256(packaged):
            return
        raise ValueError(f"Release metadata differs from Git: {path.name}")
    if path.suffix == ".gz":
        plain = packaged.with_suffix("")
        if plain.is_file():
            import gzip
            with gzip.open(path, "rb") as stream:
                digest = hashlib.sha256(stream.read()).hexdigest()
            if digest == sha256(plain):
                return
            raise ValueError(f"Compressed reference log differs from Release: {path.name}")
    raise ValueError(f"Release metadata/source file missing: {path.relative_to(root)}")


def recover_missing_packages(case, case_root, work):
    """Restore recorded historical packages absent from the original frozen pool."""
    records = json.loads((ROOT / "cases/recovered-packages.json").read_text(encoding="utf-8"))
    build = json.loads((case_root / "manifest.json").read_text())["build"]
    lock_path = case_root / build["dependency_lock"]
    lock = json.loads(lock_path.read_text())
    applied = []
    for record in records:
        if case not in record["cases"]:
            continue
        existing = next((item for item in lock["dependencies"]
                         if item["package"] == record["package"]
                         and item["version"] == record["version"]
                         and item["arch"] == record["architecture"]), None)
        if existing:
            directory = next(case_root / name for name in build["dependency_dirs"]
                             if name.endswith("-" + record["architecture"]))
            if (directory / existing["filename"]).is_file():
                continue
        # Public Release mirror holds the exact recorded Launchpad bytes.
        asset = {key: record[key] for key in ("file", "bytes", "sha256")}
        if record.get("origin"):
            asset["origin"] = record["origin"]
        downloaded = download(asset, work, record["file"])
        fields = subprocess.check_output(["dpkg-deb", "-f", downloaded, "Package", "Version", "Architecture"], text=True)
        expected = {"Package": record["package"], "Version": record["version"], "Architecture": record["architecture"]}
        if dict(line.split(": ", 1) for line in fields.splitlines()) != expected:
            raise ValueError("Recovered historical package identity mismatch")
        directory = next(case_root / name for name in build["dependency_dirs"]
                         if name.endswith("-" + record["architecture"]))
        if record.get("replace"):
            retained = []
            for item in lock["dependencies"]:
                if item["package"] == record["package"] and item["arch"] == record["architecture"]:
                    (directory / item["filename"]).unlink(missing_ok=True)
                else:
                    retained.append(item)
            lock["dependencies"] = retained
        shutil.copyfile(downloaded, directory / record["file"])
        if existing:
            existing["filename"] = record["file"]
            existing["sha256"] = record["sha256"]
        else:
            lock["dependencies"].append({"package": record["package"], "version": record["version"],
                                         "arch": record["architecture"], "filename": record["file"],
                                         "sha256": record["sha256"]})
        applied.append(record)
    lock["dependency_count"] = len(lock["dependencies"])
    lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (work / "dependency-recoveries.json").write_text(json.dumps(applied, indent=2) + "\n", encoding="utf-8")


def extract_runtime_assets(record, case_root, work):
    target = record.get("target", "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", target):
        raise ValueError("Invalid runtime asset target")
    work.mkdir(parents=True, exist_ok=True)
    archive = download(record, work, record["file"])
    destination = case_root / "runtime-assets" / target
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle:
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts or not relative.parts:
                raise ValueError(f"Unsafe runtime asset path: {member.name}")
            output = destination.joinpath(*relative.parts)
            if not output.resolve().is_relative_to(root):
                raise ValueError(f"Unsafe runtime asset path: {member.name}")
            if member.isdir():
                output.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise ValueError(f"Unsupported runtime asset type: {member.name}")
            output.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            if source is None:
                raise ValueError(f"Runtime asset contents missing: {member.name}")
            with source, output.open("wb") as target_file:
                shutil.copyfileobj(source, target_file)
    return destination


def fetch_grub_publication(case_root, work, arch):
    """Fetch the independent UEFI publication, never the resulting signed .deb."""
    base, checksum, length, images = {
        "arm64": (GRUB_ARM, GRUB_ARM_SUMS, 656,
                  {"grubaa64": 1871872, "gcdaa64": 1589248, "grubnetaa64": 1609728}),
        "amd64": (GRUB_AMD, GRUB_AMD_SUMS, 650,
                  {"grubx64": 1732608, "gcdx64": 1470464, "grubnetx64": 1490944}),
    }[arch]
    sizes = {"version": 17, "control/uefi.crt": 4795}
    for stem, size in images.items():
        sizes[stem + ".efi"] = size
        sizes[stem + ".efi.signed"] = size + 1920
    output = case_root / "runtime-assets/grub2-signed"
    output.mkdir(parents=True, exist_ok=False)
    def fetch_one(name, size, digest):
        local = f"grub-{arch}-" + Path(name).name.lower()
        record = dict(file=local, bytes=size, sha256=digest, origin=base + name)
        path = download(record, work, local)
        dest = output / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        path.replace(dest)
        return dest
    sums = fetch_one("SHA256SUMS", length, checksum)
    for line in sums.read_text(encoding="ascii").splitlines():
        digest, name = line.split(" *")
        fetch_one(name, sizes.pop(name), digest)
    if sizes or (output / "version").read_text().strip() != "2.04-1ubuntu44.2":
        raise ValueError(f"Incomplete or wrong focal {arch} UEFI publication")
    print("Verified UEFI inputs", base, checksum, flush=True)


def fetch_previous_grub_arm(case_root, work):
    """Reconstruct the older 1.167 publication, distinct from the tested 1.167.1."""
    output = case_root / "runtime-assets/grub2-signed"
    output.mkdir(parents=True, exist_ok=False)
    for key, name, size, checksum, directory, suffix in (
        (526209387, "grub-efi-arm64-bin_2.04-1ubuntu44_arm64.deb", 625768,
         "5b8a7991c87bc5bf4d6e29d556642a0e9bf0f1e13911fb5940908761eef35520", "arm64-efi/monolithic", ""),
        (528551503, "grub-efi-arm64-signed_1.167+2.04-1ubuntu44_arm64.deb", 459396,
         "8ab1bd5e6ff03a070ebbad3da58da1719defaa8ea92e81abf7f2e03738c0c7ac", "arm64-efi-signed", ".signed"),
    ):
        origin = f"https://launchpadlibrarian.net/{key}/{name}"
        file = download(dict(file=name, origin=origin, bytes=size, sha256=checksum), work, name)
        unpack = work / str(key)
        subprocess.run(["dpkg-deb", "-x", file, unpack], check=True)
        for stem in ("grubaa64", "gcdaa64", "grubnetaa64"):
            path = unpack / "usr/lib/grub" / directory / (stem + ".efi" + suffix)
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Invalid old UEFI input: {path.name}")
            shutil.copyfile(path, output / path.name)
    (output / "version").write_text("2.04-1ubuntu44\n", encoding="ascii")
    sums = "".join(f"{sha256(p)} *{p.name}\n" for p in sorted(output.iterdir()))
    (output / "SHA256SUMS").write_text(sums, encoding="ascii")


def fetch_bundle(case, work, side="target", profile="auto"):
    arch, metadata = frozen_cases()[case]
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    archive = download(json.loads(metadata.read_text()), work, case + ".tar.zst")
    subprocess.run(["tar", "--zstd", "-xf", archive, "-C", work], check=True)
    case_root = work / case
    for path in metadata.parent.rglob("*"):
        if path.is_file() and path != metadata:
            verify_metadata_file(path, case_root, metadata.parent)
    grub = case == "launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1"
    if grub and side == "source" and profile == "grub-uefi-44":
        fetch_previous_grub_arm(case_root, work)
    elif grub and (side == "source" or profile == "grub-uefi-44-2"):
        fetch_grub_publication(case_root, work, "arm64" if side == "source" else "amd64")
    else:
        for asset in json.loads(metadata.read_text()).get("runtime_assets", []):
            extract_runtime_assets(asset, case_root, work)
    apply_repairs(case, case_root, work)
    recover_missing_packages(case, case_root, work)
    return arch, case_root


def fetch(case, work, side="target", profile="auto"):
    arch, root = fetch_bundle(case, work, side, profile)
    if side == "source":
        platform = json.loads((root / "case.json").read_text())["platform"]
        arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform["source_arch"]]
    runtime = json.loads((ROOT / "cases/runtimes.json").read_text())[arch]
    image_archive = download(runtime, work, runtime["file"])
    subprocess.run(["docker", "load", "--input", image_archive], check=True)
    actual = subprocess.check_output([
        "docker", "image", "inspect", "--format", "{{.Architecture}}", runtime["image"],
    ], text=True).strip()
    if actual != arch:
        raise ValueError(f"Runtime architecture mismatch: expected {arch}, got {actual}")
    (work / "runtime-image.txt").write_text(runtime["image"] + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    matrix = commands.add_parser("matrix")
    matrix.add_argument("selection")
    matrix.add_argument("--release-assets", type=Path)
    fetch_case = commands.add_parser("fetch")
    fetch_case.add_argument("case")
    fetch_case.add_argument("work", type=Path)
    fetch_case.add_argument("--side", choices=["source", "target"], default="target")
    fetch_case.add_argument("--profile", default="auto")
    args = parser.parse_args()
    if args.command == "matrix":
        select(args.selection, args.release_assets)
    else:
        fetch(args.case, args.work, args.side, args.profile)


if __name__ == "__main__":
    main()
