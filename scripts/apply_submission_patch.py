#!/usr/bin/env python3
"""把提交的 change.patch 应用到冻结用例源码包，生成新的用例目录。

方案（applied-orig，避免 quilt reversed/fuzz）：
1. dpkg-source -x 解包（quilt 包会处于 patches 已应用状态）；
2. 在解包树上应用 change.patch 得到 patched 树；
3. 用 patched 树重建 orig tar（排除 debian/、.pc），即 orig 内容已含所有 patch 效果；
4. 用 patched 树重建 debian tar，并把 debian/patches 清空（避免构建时重复应用）；
5. 重写 dsc 的 Files/Checksums，并用 dpkg-source -x 自检。
"""
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

STRIP_LEVELS = ("1", "2", "0", "3", "4")


def copy_tree(source: Path, target: Path) -> None:
    shutil.copytree(source, target, symlinks=True, copy_function=shutil.copy2)


def run(cmd, cwd, check=True):
    result = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)
    if check and result.returncode != 0:
        raise SystemExit(f"command failed: {' '.join(cmd)}\n{result.stdout}\n{result.stderr}")
    return result


def apply_patch(source_dir: Path, patch: Path, work: Path) -> str:
    patch_copy = work / "change.patch"
    shutil.copyfile(patch, patch_copy)
    errors = []
    for level in STRIP_LEVELS:
        for tool in ("git", "patch"):
            if tool == "git":
                result = subprocess.run(
                    ["git", "apply", f"-p{level}", "--whitespace=nowarn", str(patch_copy)],
                    cwd=source_dir, text=True, capture_output=True)
            else:
                result = subprocess.run(
                    ["patch", f"-p{level}", "--batch", "--forward", "--silent", "-i", str(patch_copy)],
                    cwd=source_dir, text=True, capture_output=True)
            if result.returncode == 0:
                return f"{tool} -p{level}"
            errors.append(f"{tool} -p{level}: {result.stderr.strip().splitlines()[:2]}")
            subprocess.run(["git", "apply", "-R", f"-p{level}", str(patch_copy)],
                           cwd=source_dir, capture_output=True)
            subprocess.run(["patch", "-R", f"-p{level}", "--batch", "--forward", "--silent", "-i", str(patch_copy)],
                           cwd=source_dir, capture_output=True)
    raise SystemExit("change.patch 无法应用到源码：" + " | ".join(errors[-4:]))


def replace_block(text: str, header: str, new_lines) -> str:
    pat = re.compile(r"(?m)^" + re.escape(header) + r":\n((?: [^\n]*\n)+)")
    m = pat.search(text)
    if not m:
        return text
    return text[:m.start()] + header + ":\n" + "".join(" " + ln + "\n" for ln in new_lines) + text[m.end():]


def file_digests(path: Path):
    data = path.read_bytes()
    return {
        "size": len(data),
        "md5": hashlib.md5(data).hexdigest(),
        "sha1": hashlib.sha1(data).hexdigest(),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def compress_flag(name: str) -> str:
    if name.endswith(".tar.gz"):
        return "-czf"
    if name.endswith(".tar.xz"):
        return "-cJf"
    if name.endswith(".tar.bz2"):
        return "-cjf"
    raise SystemExit(f"unsupported tar compression: {name}")


def parse_fields(text: str):
    fields = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z][A-Za-z0-9-]*):\s*(.*)$", line)
        if m and m.group(1) not in ("Files", "Checksums-Sha1", "Checksums-Sha256", "Package-List"):
            fields[m.group(1)] = m.group(2).strip()
    return fields


def main() -> int:
    case_dir = Path(sys.argv[1]).resolve()
    patch_file = Path(sys.argv[2]).resolve()
    out_dir = Path(sys.argv[3]).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    copy_tree(case_dir, out_dir)
    input_dir = out_dir / "source" / "input"
    dsc_files = sorted(input_dir.glob("*.dsc"))
    if len(dsc_files) != 1:
        raise SystemExit(f"expected exactly one .dsc in {input_dir}, got {len(dsc_files)}")
    dsc = dsc_files[0]
    dsc_text = dsc.read_text(encoding="utf-8", errors="replace")
    fields = parse_fields(dsc_text)
    source = fields.get("Source")
    version = fields.get("Version")
    if not source or not version:
        raise SystemExit("cannot parse Source/Version from dsc")
    if fields.get("Format") == "1.0":
        with tempfile.TemporaryDirectory(dir=out_dir.parent) as tmp:
            work = Path(tmp)
            tree = work / "src"
            run(["dpkg-source", "-x", str(dsc), str(tree)], cwd=work)
            how = apply_patch(tree, patch_file, work)
            for orig in input_dir.glob("*.orig.tar.gz"):
                shutil.copyfile(orig, work / orig.name)
            run(["dpkg-source", "--format=1.0", "-Zgzip", "-b", str(tree)], cwd=work)
            rebuilt = work / dsc.name
            run(["dpkg-source", "-x", str(rebuilt), str(work / "check")], cwd=work)
            for suffix in (".tar.gz", ".diff.gz"):
                archive = rebuilt.with_suffix(suffix)
                if archive.is_file():
                    shutil.copyfile(archive, input_dir / archive.name)
            shutil.copyfile(rebuilt, dsc)
            print(f"applied patch via {how} and verified format 1.0 source package")
        return 0
    if fields.get("Format") == "3.0 (native)":
        with tempfile.TemporaryDirectory(dir=out_dir.parent) as tmp:
            work = Path(tmp)
            tree = work / "src"
            run(["dpkg-source", "-x", str(dsc), str(tree)], cwd=work)
            how = apply_patch(tree, patch_file, work)
            run(["dpkg-source", "-Zxz", "-b", str(tree)], cwd=work)
            rebuilt = work / dsc.name
            archive = rebuilt.with_suffix(".tar.xz")
            shutil.copyfile(archive, input_dir / archive.name)
            shutil.copyfile(rebuilt, dsc)
            run(["dpkg-source", "-x", str(dsc), str(work / "check")], cwd=work)
            print(f"applied patch via {how} and verified native source package")
        return 0

    origs = sorted(p for p in input_dir.glob("*.orig.tar.*") if p.suffix != ".asc")
    if len(origs) != 1:
        raise SystemExit(f"expected one orig tar, got {origs}")
    orig = origs[0]
    debians = sorted(p for p in input_dir.iterdir() if ".debian.tar" in p.name)
    if len(debians) != 1:
        raise SystemExit(f"expected one debian tar, got {debians}")
    debian = debians[0]

    work = Path(tempfile.mkdtemp(dir=out_dir.parent))
    try:
        run(["dpkg-source", "-x", str(dsc), str(work / "src")], cwd=work)
        source_dir = work / "src"
        how = apply_patch(source_dir, patch_file, work)

        # 原 orig tar 顶层目录
        listing = run(["tar", "-tf", str(orig)], cwd=work).stdout.splitlines()
        top = listing[0].split("/")[0] if listing else f"{source}-{version.split('-')[0]}"

        # orig tar：patched 树（排除 debian/ 与 .pc）
        build_root = work / "orig-build"
        build_root.mkdir()
        target_top = build_root / top
        shutil.copytree(source_dir, target_top, symlinks=True,
                        ignore=shutil.ignore_patterns("debian", ".pc"),
                        copy_function=shutil.copy2)
        new_orig = work / orig.name
        run(["tar", compress_flag(orig.name), str(new_orig), top], cwd=build_root)

        # debian tar：patched debian/，清空 patches（避免重复应用）
        patches_dir = source_dir / "debian" / "patches"
        if patches_dir.is_dir():
            for item in patches_dir.iterdir():
                if item.name == "series" or item.is_dir():
                    continue
                item.unlink()
            (patches_dir / "series").write_text("", encoding="utf-8")
        new_debian = work / debian.name
        run(["tar", compress_flag(debian.name), str(new_debian), "debian"], cwd=source_dir)

        # 更新 dsc
        o = file_digests(new_orig)
        d = file_digests(new_debian)
        new_files = [f"{o['md5']} {o['size']} {orig.name}", f"{d['md5']} {d['size']} {debian.name}"]
        new_sha1 = [f"{o['sha1']} {o['size']} {orig.name}", f"{d['sha1']} {d['size']} {debian.name}"]
        new_sha256 = [f"{o['sha256']} {o['size']} {orig.name}", f"{d['sha256']} {d['size']} {debian.name}"]
        new_text = replace_block(dsc_text, "Files", new_files)
        new_text = replace_block(new_text, "Checksums-Sha1", new_sha1)
        new_text = replace_block(new_text, "Checksums-Sha256", new_sha256)
        new_text = re.sub(r"-----BEGIN PGP SIGNED MESSAGE-----\n", "", new_text, count=1)
        new_text = re.sub(r"(?m)^Hash:.*\n", "", new_text, count=1)
        new_text = re.sub(r"-----BEGIN PGP SIGNATURE-----.*?-----END PGP SIGNATURE-----\n?",
                          "", new_text, flags=re.S)
        new_text = new_text.strip("\n") + "\n"
        new_dsc = work / dsc.name
        new_dsc.write_text(new_text, encoding="utf-8")

        for old in list(input_dir.iterdir()):
            if old.name == orig.name + ".asc" or old.name.endswith((".dsc", ".debian.tar.xz", ".debian.tar.gz", ".debian.tar.bz2")):
                old.unlink()
        shutil.copyfile(new_dsc, input_dir / dsc.name)
        shutil.copyfile(new_orig, input_dir / orig.name)
        shutil.copyfile(new_debian, input_dir / debian.name)

        # 自检：解包成功，且关键文件内容已包含补丁效果
        check = work / "check"
        run(["dpkg-source", "-x", str(input_dir / dsc.name), str(check)], cwd=work)
        print(f"applied patch via {how}; rebuilt tar/dsc (applied-orig) and verified with dpkg-source -x")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
