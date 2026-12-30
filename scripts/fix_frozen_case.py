#!/usr/bin/env python3
"""准备冻结用例目录：补齐 usr-is-merged 空 meta 包（debootstrap 引擎需要）。

原因：debootstrap 对 bookworm 之后的 suite 会把 usr-is-merged 加进 required 列表；
Ubuntu 归档用 base-files 的 Provides 满足，但 obs-build 的本地仓库只收录
buildconfig 引用到的包，因此需要显式提供一个同名空包并写进 Preinstall。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NEED_SUITES = {"kinetic", "lunar", "mantic", "noble", "oracular", "plucky", "questing", "resolute"}

BUILDCONFIG_OVERRIDES = {}
BUILDCONFIG_TOKEN_REPLACEMENTS = {}

SHIM_CASES = {
    "launchpad-resolute-amd64-arm64-simavr-a0f28da42cb8": "zzzz-buildbench-essential-shim",
}


def make_essential_shim(out_dir: Path, search_dirs) -> Path:
    """构造最小 shim 包：提供可用的 /bin/true 和 /bin/rm。

    resolute 依赖池里 coreutils 有多个实现（gnu/rust/uutils），debootstrap 同时展开后
    /bin/true、/bin/rm 会互相覆盖或变成指向不存在目标的 wrapper。这里从 gnu-coreutils
    deb 里提取真实二进制，作为 Preinstall 列表最后一项注入，保证最终落地的是可执行文件。
    """
    build = Path(tempfile.mkdtemp(dir=out_dir))
    control = build / "DEBIAN" / "control"
    control.parent.mkdir(parents=True)
    control.write_text(
        "Package: zzzz-buildbench-essential-shim\n"
        "Version: 1.0\n"
        "Section: oldlibs\n"
        "Priority: optional\n"
        "Architecture: all\n"
        "Maintainer: BuildBench local shim <root@localhost>\n"
        "Description: working /bin/true and /bin/rm for resolute debootstrap\n"
    )
    candidates = sorted(deb for search in search_dirs for deb in search.glob("*.deb")
                        if "coreutils" in deb.name)
    extract = Path(tempfile.mkdtemp(dir=out_dir))
    found = {}
    for deb in candidates:
        try:
            subprocess.run(["dpkg-deb", "-x", str(deb), str(extract)], check=True, capture_output=True)
        except subprocess.CalledProcessError:
            continue
        for name in ("true", "rm"):
            if name in found:
                continue
            for rel in (Path("usr/bin") / name, Path("bin") / name):
                if (extract / rel).exists():
                    found[name] = extract / rel
                    break
        if len(found) == 2:
            break
    missing = [name for name in ("true", "rm") if name not in found]
    if missing:
        raise SystemExit(f"missing binaries in coreutils debs: {missing}")
    for name, source in found.items():
        target = build / "bin" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o755)
    deb = out_dir / "zzzz-buildbench-essential-shim_1.0_all.deb"
    subprocess.run(["dpkg-deb", "--build", str(build), str(deb)], check=True, capture_output=True)
    shutil.rmtree(build)
    return deb


def make_stub(directory: Path) -> Path:
    build = Path(tempfile.mkdtemp(dir=directory))
    control = build / "DEBIAN" / "control"
    control.parent.mkdir(parents=True)
    control.write_text(
        "Package: usr-is-merged\n"
        "Version: 36ubuntu1\n"
        "Section: oldlibs\n"
        "Priority: optional\n"
        "Architecture: all\n"
        "Depends: base-files (>= 12)\n"
        "Maintainer: BuildBench local metapackage <root@localhost>\n"
        "Description: empty metapackage marking merged-/usr transition (local stub)\n"
    )
    target = directory / "usr-is-merged_36ubuntu1_all.deb"
    # This empty bootstrap marker must hash identically across native runners.
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Znone", "--build", str(build), str(target)],
                   env={**os.environ, "SOURCE_DATE_EPOCH": "1609459200"}, check=True, capture_output=True)
    shutil.rmtree(build)
    return target


def main() -> int:
    case_dir = Path(sys.argv[1]).resolve()
    case = json.loads((case_dir / "case.json").read_text())
    series = case["platform"]["series"]
    manifest = json.loads((case_dir / "manifest.json").read_text())
    build = manifest["build"]
    buildconfig = case_dir / build["buildconfig"]
    config_text = buildconfig.read_text()
    shim_package = SHIM_CASES.get(case["case_id"])
    # The shared pool uses native OBS preinstall with the locked uutils
    # provider on each ISA, never target ELF binaries labelled "all".
    if shim_package and os.environ.get("RUNTIME_PROFILE") != "paired-pool":
        lock_path = case_dir / build["dependency_lock"]
        lock = json.loads(lock_path.read_text())
        all_dir = next((case_dir / name for name in build["dependency_dirs"]
                        if name.endswith("-all")), None)
        if all_dir is None:
            raise SystemExit("no *-all dependency directory for shim")
        shim = make_essential_shim(all_dir, [case_dir / name for name in build["dependency_dirs"]])
        digest = hashlib.sha256(shim.read_bytes()).hexdigest()
        if not any(entry["package"] == shim_package for entry in lock["dependencies"]):
            lock["dependencies"].append({
                "package": shim_package, "version": "1.0", "arch": "all",
                "filename": shim.name, "sha256": digest,
            })
            lock["dependency_count"] = len(lock["dependencies"])
            lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
        lines = config_text.splitlines()
        last_preinstall = None
        for index, line in enumerate(lines):
            if line.startswith("Preinstall:") and shim_package not in line:
                last_preinstall = index
        if last_preinstall is not None:
            lines[last_preinstall] = lines[last_preinstall].rstrip() + " " + shim_package
        buildconfig.write_text("\n".join(lines) + "\n")
        config_text = buildconfig.read_text()
        print(f"injected essential shim {shim_package} into Preinstall")
    overrides = BUILDCONFIG_OVERRIDES.get(case["case_id"], [])
    if overrides:
        added = [line for line in overrides if line not in config_text]
        if added:
            buildconfig.write_text(config_text.rstrip() + "\n" + "\n".join(added) + "\n")
            config_text = buildconfig.read_text()
            print(f"applied buildconfig overrides: {added}")
    replacements = BUILDCONFIG_TOKEN_REPLACEMENTS.get(case["case_id"], [])
    if replacements:
        import re
        new_text = config_text
        for pattern, repl in replacements:
            new_text = re.sub(pattern, repl, new_text)
        if new_text != config_text:
            buildconfig.write_text(new_text)
            config_text = new_text
            print(f"applied buildconfig token replacements: {replacements}")
    if series not in NEED_SUITES or "buildengine: debootstrap" not in config_text:
        print(f"no usr-is-merged fix needed: series={series}")
        return 0
    lock_path = case_dir / build["dependency_lock"]
    lock = json.loads(lock_path.read_text())
    if any(entry["package"] == "usr-is-merged" for entry in lock["dependencies"]):
        print("usr-is-merged already present")
    else:
        stub = make_stub(case_dir)
        all_dir = next((case_dir / name for name in build["dependency_dirs"]
                        if name.endswith("-all")), None)
        if all_dir is None:
            raise SystemExit("no *-all dependency directory")
        shutil.copyfile(stub, all_dir / stub.name)
        digest = hashlib.sha256(stub.read_bytes()).hexdigest()
        lock["dependencies"].append({
            "package": "usr-is-merged",
            "version": "36ubuntu1",
            "arch": "all",
            "filename": stub.name,
            "sha256": digest,
        })
        lock["dependency_count"] = len(lock["dependencies"])
        lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
        print(f"added {stub.name} to {all_dir.name} and dependency lock")
    if "usr-is-merged" not in config_text:
        lines = config_text.splitlines()
        done = False
        for index, line in enumerate(lines):
            if not done and line.startswith("Preinstall:"):
                lines[index] = line.rstrip() + " usr-is-merged"
                done = True
        if not done:
            lines.append("Preinstall: usr-is-merged")
        buildconfig.write_text("\n".join(lines) + "\n")
        print("appended usr-is-merged to buildconfig Preinstall")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
