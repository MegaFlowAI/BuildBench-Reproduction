#!/usr/bin/env python3
"""准备冻结用例目录：补齐 usr-is-merged 空 meta 包（debootstrap 引擎需要）。

原因：debootstrap 对 bookworm 之后的 suite 会把 usr-is-merged 加进 required 列表；
Ubuntu 归档用 base-files 的 Provides 满足，但 obs-build 的本地仓库只收录
buildconfig 引用到的包，因此需要显式提供一个同名空包并写进 Preinstall。
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NEED_SUITES = {"kinetic", "lunar", "mantic", "noble", "oracular", "plucky", "questing", "resolute"}
# 个别 case 的 buildconfig Preinstall 在 resolute 上会因 coreutils 多实现冲突而 debootstrap 失败
# （rust-coreutils / gnu-coreutils / coreutils-from-uutils 同时被展开安装，chroot 里 /bin/true 丢失）。

# resolute 依赖池同时有 rust-coreutils / gnu-coreutils / coreutils-from-uutils / coreutils，
# debootstrap 会全部展开安装并互相覆盖，导致 chroot 缺 /bin/true。这里删除两个非默认实现，
# 并同步 dependency-lock.json（否则 dependency_preflight 会报 missing dependency）。
CONFLICTING_COREUTILS = {
    # resolute 的 build-essential -> coreutils-from-uutils -> rust-coreutils，保留这条链，
    # 只删除与其冲突的 gnu-coreutils 实现（否则 debootstrap 同时安装两套 coreutils 会互相覆盖）。
    "launchpad-resolute-amd64-arm64-simavr-a0f28da42cb8": ("gnu-coreutils",),
}

BUILDCONFIG_OVERRIDES = {
    # 不再追加 Ignore/Prefer（obs-build 对 coreutils 多实现不生效）
}
# 个别 case 的 buildconfig 需要把某个包名替换成指定实现（避免 preinstallexpand 展开多个 provider）。
BUILDCONFIG_TOKEN_REPLACEMENTS = {}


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
    subprocess.run(["dpkg-deb", "--build", str(build), str(target)], check=True,
                   capture_output=True)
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
    conflicting = CONFLICTING_COREUTILS.get(case["case_id"])
    if conflicting:
        lock_path = case_dir / build["dependency_lock"]
        lock = json.loads(lock_path.read_text())
        removed = []
        for package in conflicting:
            for dep_name in build["dependency_dirs"]:
                for deb in (case_dir / dep_name).glob(package + "_*.deb"):
                    deb.unlink()
                    removed.append(deb.name)
        kept = [entry for entry in lock["dependencies"] if entry["package"] not in conflicting]
        if len(kept) != len(lock["dependencies"]):
            lock["dependencies"] = kept
            lock["dependency_count"] = len(kept)
            lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
        print(f"removed conflicting coreutils debs: {removed}")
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
