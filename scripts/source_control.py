"""Rebuild the unpatched source on its native source ISA using the target's effective version pins."""
import gzip
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from frozen_release import download, frozen_cases
from pilot import ROOT, digest, read_json
from rebuild_pins import PLANS, REBUILD_PROFILES, build_recipe, recipe_for
from ubuntu_archive import LAUNCHPAD, SNAPSHOT, snapshot_index, acquire as acquire_indexed

ARCH = {"x86_64": "amd64", "aarch64": "arm64"}
TRIPLE = {"amd64": "x86-64-linux-gnu", "arm64": "aarch64-linux-gnu"}
LAUNCHPAD_API = "https://api.launchpad.net/1.0/ubuntu"
ARM_DRM = {"libdrm-etnaviv1", "libdrm-freedreno1", "libdrm-tegra0"}
X86_ONLY = {"libquadmath0", "libdrm-intel1", "libfftw3-quad3", "libipt-dev", "libipt2",
            "libpsm-infinipath1", "libpsm2-2", "sse3-support", "libvpl2", "libxbyak-dev",
            "libc6-i386", "lib32gcc-s1", "lib32stdc++6"}


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def plan(records, target, source):
    """Translate native compiler triplets, never the names of explicit foreign cross targets."""
    want, changes = {}, []
    names = {r["package"] for r in records}
    for r in records:
        if r["arch"] == "all":
            continue
        if r["arch"] != target:
            raise ValueError("unexpected foreign package: " + r["filename"])
        name = r["package"]
        # The native amd64 GCC multilib closure implements the i386/x32
        # ABIs. ARM64 has neither of these ABIs. Keep cross toolchains and
        # unrelated packages intact; OBS still enforces the .dsc qualifiers.
        if (target == "amd64" and source == "arm64" and "gcc-multilib" in names
                and re.fullmatch(r"gcc(?:-\d+)?-multilib|libc6(?:-dev)?-(?:i386|x32)|"
                                 r"libx?32(?:gcc-\d+-dev|gcc-s1|(?:asan|atomic|gomp|itm|quadmath|stdc\+\+|ubsan)\d+)",
                                 name)):
            changes.append([name, None])
            continue
        if source == "amd64" and name == "libhwasan0" and re.match(r"^(11|12)[.-]", r["version"]):
            changes.append([name, None])
            continue
        if (source == "arm64" and name in X86_ONLY) or (source == "amd64" and name in ARM_DRM):
            changes.append([name, None])
            continue
        mapped = name.replace("-" + TRIPLE[target], "-" + TRIPLE[source]) if name.endswith("-" + TRIPLE[target]) else name
        if name == f"grub-efi-{target}-bin":
            mapped = f"grub-efi-{source}-bin"
        # A cross compiler may require both triplets explicitly. Mapping one
        # onto the other would erase a real Build-Depends entry.
        if mapped in names:
            mapped = name
        if mapped != name:
            changes.append([name, mapped])
        want[(mapped, r["version"])] = r
        # Sibling binaries from the same source package have the same pin.
        extra = set()
        if name == "libdrm2" and source == "amd64" and names & {
                "libdrm-dev", "mesa-libgallium", "libgl1-mesa-dri", "libavcodec60", "libavutil58"}:
            extra.add("libdrm-intel1")
        if name == "libdrm-dev" and source == "arm64":
            extra.update(ARM_DRM)
        if name == "libfftw3-dev" and source == "amd64":
            extra.add("libfftw3-quad3")
        if source == "amd64" and any(re.fullmatch(r"libclang-rt-\d+-dev", p) for p in names):
            sibling = {"libc6": "libc6-i386", "libstdc++6": "lib32stdc++6", "libgcc-s1": "lib32gcc-s1"}
            if name in sibling:
                extra.add(sibling[name])
        for dep in sorted(extra - names):
            want[(dep, r["version"])] = r
            changes.append([None, dep])
        if name == "mono-utils" and source == "amd64" and "libmonoboehm-2.0-1" not in names:
            want[("libmonoboehm-2.0-1", r["version"])] = r
            changes.append([None, "libmonoboehm-2.0-1"])
        if (name == "libgomp1" and source == "arm64" and "libhwasan0" not in names
                and re.match(r"^(11|12)[.-]", r["version"])):
            want[("libhwasan0", r["version"])] = r
            changes.append([None, "libhwasan0"])
    # Multiple GCC development series share a single runtime. Prefer the
    # explicit lock, then the libgomp1 sibling. Only infer from a development
    # package in the absence of both and with an unambiguous source version.
    if source == "arm64" and not names.intersection({"libgomp1", "libhwasan0"}):
        dev = {r["version"]: r for r in records if r["package"] in {"libgcc-11-dev", "libgcc-12-dev"}}
        if len(dev) == 1:
            version, row = next(iter(dev.items()))
            want["libhwasan0", version] = row
            changes.append([row["package"], "libhwasan0"])
    # libgcc-N-dev on amd64 requires the matching quad-precision runtime.
    if source == "amd64":
        runtimes = [r for r in records if r["package"] == "libgomp1"]
        for r in runtimes:
            want[("libquadmath0", r["version"])] = r
            changes.append([None, "libquadmath0"])
    return want, changes


def exact_repairs(repairs, source, want, dest):
    """Never reuse truncated donor bytes or a replacement with a different pin."""
    found = {}
    files = {f"{p}_{v.split(':')[-1]}_{source}.deb": (p, v) for p, v in want}
    for repair in repairs:
        filename = repair["file"]
        if filename not in files or repair.get("replacement"):
            continue
        name, version = key = files[filename]
        asset = repair["asset"]
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            path = download(asset, Path(tmp), asset["file"])
            if fields(path, "Package", "Version", "Architecture") != {
                    "Package": name, "Version": version, "Architecture": source}:
                raise ValueError("Invalid source repair: " + filename)
            path.rename(dest / filename)
        found[key] = (dict(package=name, version=version, arch=source, filename=filename,
                           sha256=asset["sha256"]), "integrity-repairs:" + asset["file"])
    return found


def reuse(want, source, dest, blocked):
    """Pick a few small frozen donors; copy only SHA256-verified exact pins."""
    donors = {}
    for case, (arch, asset) in frozen_cases().items():
        if arch != source:
            continue
        lock = read_json(asset.parent / "config/dependency-lock.json")
        hits = {(r["package"], r["version"]): r for r in lock["dependencies"]
                if r["arch"] == source and r["sha256"] not in blocked and (r["package"], r["version"]) in want}
        donors[case] = read_json(asset), hits
    found = {}
    for _ in range(min(3, len(donors))):
        def score(c):
            record, hits = donors[c]
            return len(hits.keys() - found.keys()) / (1 + record["bytes"] / 3e8)
        case = max(donors, key=score)
        if score(case) < 4:
            break
        asset, hits = donors.pop(case)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            tmp = Path(tmp)
            try:
                archive = download(asset, tmp, case + ".tar.zst")
                subprocess.run(["tar", "--zstd", "-xf", archive, "-C", tmp, "--wildcards",
                                f"*/dependencies/ubuntu-*-{source}/*.deb"], check=True)
            except (ValueError, subprocess.CalledProcessError) as exc:
                print("Donor unavailable", case, exc, flush=True)
                continue
            files = {p.name: p for p in tmp.rglob("*.deb")}
            for key in hits.keys() - found.keys():
                row = hits[key]
                p = files.get(row["filename"])
                if p and digest(p) == row["sha256"]:
                    p.rename(dest / p.name)
                    found[key] = (row, case)
    return found

def fields(path, *names):
    out = subprocess.check_output(["dpkg-deb", "-f", path, *names], text=True)
    return dict(line.split(": ", 1) for line in out.splitlines() if ": " in line)


def acquire(key, original, source, dest, snapshot, expected, blocked, src=None):
    name, version = key
    filename = f"{name}_{version.split(':')[-1]}_{source}.deb"
    if src is None:
        package = fields(original, "Source", "Package")
        src = package.get("Source", package["Package"]).split()[0]
    prefix = src[:4] if src.startswith("lib") else src[0]
    pool = f"{prefix}/{src}/{quote(filename, safe='+')}"
    archive = "archive.ubuntu.com/ubuntu" if source == "amd64" else "ports.ubuntu.com/ubuntu-ports"
    urls = []
    if snapshot >= "20230301":
        urls.extend(f"{SNAPSHOT}/{snapshot}/pool/{component}/{pool}" for component in ("main", "universe"))
    urls.append(f"{LAUNCHPAD}/{quote(filename)}")
    for base in [archive, "old-releases.ubuntu.com/ubuntu"]:
        urls.extend(f"https://{base}/pool/{component}/{pool}" for component in ("main", "universe"))
    path = dest / filename
    for url in urls:
        if subprocess.run(["curl", "-fsL", "--connect-timeout", "6", "--max-time", "75",
                           "--retry", "1", "--retry-max-time", "15", "-o", path, url]).returncode:
            continue
        sha = digest(path)
        if sha in blocked or (expected and sha not in expected):
            continue
        try:
            meta = fields(path, "Package", "Version", "Architecture")
        except subprocess.CalledProcessError:
            continue
        if meta == {"Package": name, "Version": version, "Architecture": source}:
            return (dict(package=name, version=version, arch=source, filename=filename, sha256=sha), url)
    path.unlink(missing_ok=True)
    print("unavailable:", filename, flush=True)


def kinetic_ghc_pins(series, source, snapshot, names):
    # Launchpad kinetic/arm64 Release publication intervals, before Ubuntu
    # Snapshot. GHC uses LLVM on arm64, unlike its amd64 native backend.
    if not (series == "kinetic" and source == "arm64" and "ghc" in names
            and "20220607" <= snapshot < "20220827"):
        return {}
    pins = {p: ("llvm-toolchain-13", "1:13.0.1-6") for p in (
        "llvm-13", "llvm-13-linker-tools", "llvm-13-runtime", "libllvm13")}
    pins["libedit2"] = ("libedit", "3.1-20210910-1build1")
    pins["libpfm4"] = ("libpfm4", "4.11.1+git32-gd0b85fb-1" if snapshot < "20220811"
                       else "4.11.1+git74-g5140ce5-1")
    return {n: pair for n, pair in pins.items() if n not in names}


def frozen_edges(contract, required, missing, found, dest, source, snapshot, blocked):
    """Restore mandatory native-only packages without consulting today's Packages index."""
    pins = contract["amd64_only"]
    if source != "amd64" or set(pins) != missing:
        raise ValueError("Native requirements differ from frozen AMD64-only pins")
    changes = []
    for name, pin in pins.items():
        parent = required[name]
        (parent_version, version), = [(v, b) for p, v, child, b in contract["requires"]
                                     if (p, child) == (parent, name)]
        sha = pin["sha256"]
        if (parent, parent_version) not in found or sha in blocked or not re.fullmatch("[0-9a-f]{64}", sha):
            raise ValueError("Invalid frozen dependency or parent: " + name)
        if snapshot < "20230301":
            item = acquire((name, version), None, source, dest, snapshot, {sha}, blocked, pin["source"])
        else:
            filename = pin["filename"]
            expected = f"{name}_{version.split(':')[-1]}_{source}.deb"
            if (not re.fullmatch(r"pool/(main|universe|multiverse)/[a-z0-9]+/[a-z0-9][-a-z0-9+.]+/"
                                 + re.escape(expected), filename)):
                raise ValueError("Invalid native archive path: " + name)
            record = dict(Architecture=source, SHA256=sha, Filename=filename)
            row = acquire_indexed(name, version, record, f"{SNAPSHOT}/{snapshot}", dest, source)
            item = (row, row["url"]) if row else None
        if not item or item[0]["sha256"] != sha:
            raise ValueError("Cannot verify frozen AMD64 dependency: " + name)
        found[name, version] = item
        changes.append([parent, name, version])
    return changes


def native_edges(found, wanted_pins, dest, source, series, snapshot, blocked, contract=None):
    """Resolve additional ISA-only Depends from the same dated Ubuntu index.

    Never substitute a different version for a missing common pin. Report extra
    packages separately: the source control no longer has identical conditions.
    """
    candidates = {
        "libdrm-intel1": {"libpciaccess0"},
        "libavcodec61": {"libvpl2"}, "libavutil59": {"libvpl2"},
        "libclang-17-dev": {"libobjc-14-dev"},
        "libhwloc-plugins": {"libze1"}, "nvidia-cuda-toolkit": {"nvidia-profiler"},
        "nvidia-cuda-dev": {"libaccinj64-12.0", "libcuinj64-12.0"},
        "libavcodec60": {"libvpl2"}, "libavutil58": {"libvpl2"},
        "libavcodec58": {"libmfx1"}, "libavfilter7": {"libmfx1"},
        "gdb": {"libipt2"}, "libfabric1": {"libpsm-infinipath1", "libpsm2-2"},
        "golang-1.25-go": {"binutils-gold"}, "libqt6webenginecore6": {"sse3-support"},
    }
    required = {}
    for (parent, _), (row, _) in found.items():
        if parent not in candidates:
            continue
        meta = fields(dest / row["filename"], "Depends", "Pre-Depends")
        for group in ", ".join(meta.values()).split(","):
            match = re.match(r"\s*([a-z0-9+.-]+)", group)
            if match and "|" not in group and match[1] in candidates[parent]:
                required[match[1]] = parent
    missing = required.keys() - {p for p, _ in wanted_pins}
    if contract:
        return frozen_edges(contract, required, missing, found, dest, source, snapshot, blocked)
    if not missing:
        return []
    changes = []
    root = f"{SNAPSHOT}/{snapshot}"
    if snapshot < "20230301":
        if series != "jammy":
            return []
        # Pre-snapshot Jammy: Launchpad Release publication intervals.
        pins = {"libpciaccess0": ("libpciaccess", "0.16-1build3" if snapshot < "20220113" else "0.16-3")}
        if "20220108" <= snapshot < "20220409":
            pins["libmfx1"] = ("intel-mediasdk", "22.1.0-1")
        for name in sorted(missing & pins.keys()):
            src, version = pins[name]
            item = acquire((name, version), None, source, dest, snapshot, None, blocked, src)
            if item:
                found[name, version] = item
                changes.append([required[name], name, version])
        return changes
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        components = ("multiverse",) if missing == {"nvidia-profiler"} else ("main", "universe", "multiverse")
        for component in components:
            if not missing:
                break
            wanted = dict.fromkeys(missing)
            index = snapshot_index(root, series, component, Path(tmp), wanted, source)
            for name, record in sorted(index.items()):
                if record["Architecture"] != source or record["SHA256"] in blocked:
                    continue
                version = record["Version"]
                row = acquire_indexed(name, version, record, root, dest, source)
                if row:
                    found[name, version] = row, row["url"]
                    changes.append([required[name], name, version])
                    missing.remove(name)
                    if name in {"binutils-gold", "sse3-support"}:
                        child = "isa-support" if name == "sse3-support" else name + "-" + TRIPLE[source]
                        deps = fields(dest / row["filename"], "Depends", "Pre-Depends")
                        if (child + " (= " + version + ")" in str(deps) and
                                child not in {p for p, _ in wanted_pins}):
                            item = acquire((child, version), dest / row["filename"], source,
                                           dest, snapshot, None, blocked)
                            if item:
                                found[child, version] = item
                                changes.append([name, child, version])
    return changes


def archive_probe(wanted, found, dest, old, source, series, snapshot, blocked):
    """Only the explicit counterfactual may use a different native Release pin."""
    changes = []
    missing = {n: v for n, v in wanted.keys() - found.keys() if wanted[n, v]}
    if snapshot < "20230301":
        # Kinetic/arm64 Release on 30 July carried gcc-12 12.1.0-5ubuntu1.
        if (series, source, snapshot[:8]) == ("kinetic", "arm64", "20220730"):
            for n, v in sorted(missing.items()):
                if v != "12.1.0-7ubuntu1":
                    continue
                original = old / wanted[n, v]["filename"]
                meta = fields(original, "Source", "Package")
                if meta.get("Source", meta["Package"]).split()[0] != "gcc-12":
                    continue
                version = "12.1.0-5ubuntu1"
                item = acquire((n, version), original, source, dest, snapshot, None, blocked)
                if item:
                    found[n, version] = item
                    changes.append([n, v, version])
        if (series, source, snapshot[:8]) == ("jammy", "arm64", "20211022"):
            for n, v in sorted(missing.items()):
                if n not in {"libclang-cpp12", "libclang1-12", "libllvm12"} or v != "1:12.0.1-13":
                    continue
                version = "1:12.0.1-8build1"
                item = acquire((n, version), old / wanted[n, v]["filename"], source, dest, snapshot, None, blocked)
                if item:
                    found[n, version] = item
                    changes.append([n, v, version])
        return changes
    root = f"{SNAPSHOT}/{snapshot}"
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        for component in ("main", "universe"):
            if not missing:
                break
            index = snapshot_index(root, series, component, Path(tmp), dict.fromkeys(missing), source)
            for name, record in sorted(index.items()):
                if record["Architecture"] != source or record["SHA256"] in blocked:
                    continue
                v, version = missing[name], record["Version"]
                if (name, version) in found:
                    continue
                row = acquire_indexed(name, version, record, root, dest, source)
                if row:
                    found[name, version] = row, row["url"]
                    if version != v:
                        changes.append([name, v, version])
                    del missing[name]
    return changes


def launchpad_binary_history(name, series, source):
    """Return native publications for one binary, or None if the API is unavailable.

    The empty list is a positive answer from Launchpad: that binary was never
    published for this distribution series and architecture. Keep it distinct
    from an API error so a transient query failure cannot discard a dependency.
    """
    from urllib.parse import urlencode

    endpoint = LAUNCHPAD_API + "/+archive/primary"
    params = {
        "ws.op": "getPublishedBinaries",
        "binary_name": name,
        "exact_match": "true",
        "distro_arch_series": f"{LAUNCHPAD_API}/{series}/{source}",
    }
    url = endpoint + "?" + urlencode(params)
    rows = []
    try:
        while url:
            if not url.startswith("https://api.launchpad.net/"):
                raise ValueError("Unexpected Launchpad pagination URL")
            request = Request(url, headers={"User-Agent": "BuildBench-Reproduction/1.0"})
            with urlopen(request, timeout=90) as response:
                page = json.load(response)
            for row in page.get("entries", []):
                if row.get("binary_package_name") == name:
                    rows.append(dict(version=row["binary_package_version"],
                                     published=row.get("date_published"),
                                     status=row.get("status"), pocket=row.get("pocket")))
            url = page.get("next_collection_link")
    except Exception as exc:
        print("Launchpad history unavailable", name, series, source, repr(exc), flush=True)
        return None
    return rows


def _published_time(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _snapshot_time(value):
    if len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").replace(tzinfo=timezone.utc)
    return datetime.strptime(value[:15] + "Z", "%Y%m%dT%H%M%SZ").astimezone(timezone.utc)


def nearest_native_version(history, snapshot, original):
    """Choose the native publication closest to the recorded snapshot date.

    Prefer the latest native version already present at the snapshot, otherwise
    use the first later native build. A version that already failed to acquire
    is not selected again. Publication status is retained only for reporting;
    superseded / obsolete archive binaries are normal for these dated controls.
    """
    candidates = {}
    for row in history or []:
        version = row.get("version")
        when = _published_time(row.get("published"))
        if not version or version == original or when is None:
            continue
        if version not in candidates or when < candidates[version]:
            candidates[version] = when
    if not candidates:
        return None
    at = _snapshot_time(snapshot)
    earlier = [(when, version) for version, when in candidates.items() if when <= at]
    if earlier:
        return max(earlier)[1]
    return min((when, version) for version, when in candidates.items())[1]


def source_archive_fallback(wanted, found, dest, old, source, series, snapshot, blocked):
    """Recover a dated native dependency when the target pin is ISA-specific.

    Ubuntu Snapshot does not cover the early releases used by the benchmark.
    Launchpad's immutable publication history fills that gap. If the package
    was never built for the native architecture, omit that target-only binary
    from the source pool and leave an explicit audit marker. The real build
    still has to pass every original build and test command.
    """
    changes = archive_probe(wanted, found, dest, old, source, series, snapshot, blocked)
    replaced = {row[0] for row in changes}
    available = {name for name, _ in found}
    pending = {
        name: version for (name, version), original in wanted.items()
        if original and (name, version) not in found and name not in replaced and name not in available
    }
    omissions = []
    for name, original in sorted(pending.items()):
        history = launchpad_binary_history(name, series, source)
        if history is None:
            continue
        if not history:
            omissions.append([name, original])
            continue
        version = nearest_native_version(history, snapshot, original)
        if not version:
            continue
        item = acquire((name, version), old / wanted[name, original]["filename"], source,
                       dest, snapshot, None, blocked)
        if item:
            found[name, version] = item
            changes.append([name, original, version])
    return changes, omissions


def pool_pins(records, source, target, series, snapshot, scratch):
    """Only add missing native siblings; never replace a historical version."""
    wanted, _ = plan(records, target, source)
    names = {name for name, _ in wanted}
    pins = kinetic_ghc_pins(series, source, snapshot, names)
    # Noble's time_t transition: arm64 gpgconf, gpgv and libperl5.38t64
    # require the renamed binaries. Preserve the old names and versions,
    # and offer the same additional binaries on both native builders.
    if (series == "noble" and source == "arm64" and snapshot.startswith("20240403")
            and {"gpgconf", "gpgv", "libperl5.38t64"} <= names):
        siblings = {"libreadline8t64": ("readline", "8.2-4build1"),
                    "libnpth0t64": ("npth", "1.6-3.1build1"),
                    "libgdbm-compat4t64": ("gdbm", "1.23-5.1build1"),
                    "libgdbm6t64": ("gdbm", "1.23-5.1build1")}
        pins.update({n: pin for n, pin in siblings.items() if n[:-3] in names and n not in names})
    # Oracular's amd64 libclang-17-dev links against GCC 14's Objective-C
    # headers, while arm64 pulls in GCC 13. Preserve both in the shared pool.
    if (series == "oracular" and source == "amd64" and "libclang-17-dev" in names
            and "libobjc-14-dev" not in names):
        for name, version in wanted:
            if name == "libobjc4" and version.startswith("14."):
                pins["libobjc-14-dev"] = ("gcc-14", version)
    if source == "amd64" and "libdrm-intel1" in names and "libpciaccess0" not in names:
        if snapshot >= "20230301":
            index = snapshot_index(f"{SNAPSHOT}/{snapshot}", series, "main", scratch,
                                   {"libpciaccess0": None}, source)
            if "libpciaccess0" not in index or index["libpciaccess0"]["Architecture"] != source:
                raise ValueError("Missing dated libpciaccess0 metadata")
            pins["libpciaccess0"] = ("libpciaccess", index["libpciaccess0"]["Version"])
    return pins


def common_archive(records, dest, target, series, snapshot, blocked, *, paired_pins=None,
                   shared=None, renames=None):
    """Counterfactual only: roll a Proposed family back to the recorded Release pin.

    Keys are (series, source package, binary version without epoch). Native
    tools and libraries move together; retain binary-specific epochs.
    """
    versions = {
        ("kinetic", "gcc-12", "12.1.0-7ubuntu1"): "12.1.0-5ubuntu1",
        ("jammy", "llvm-toolchain-12", "12.0.1-13"): "12.0.1-8build1",
        ("noble", "rocm-hipamd", "5.2.3-13"): "5.2.3-12",
        ("oracular", "qtpim-opensource-src", "5.0~git20201102.f9a8f0fc+dfsg1-4"):
            "5.0~git20201102.f9a8f0fc+dfsg1-3build6",
        ("resolute", "gcc-mingw-w64", "15.2.0-12ubuntu1+28.3"): "13.2.0-6ubuntu1+26.1",
        ("oracular", "util-linux", "2.39.3-9ubuntu10"): "2.39.3-9ubuntu6",
        ("oracular", "fmtlib", "9.1.0+ds1-2build1"): "9.1.0+ds1-2",
        ("plucky", "xxhash", "0.8.3-1"): "0.8.2-2build1",
        ("plucky", "libunwind", "1.8.1-0.1"): "1.6.2-3.1",
        ("plucky", "gcc-14", "14.2.0-10ubuntu1"): "14.2.0-9ubuntu1",
        ("plucky", "gcc-14", "14.2.0-15ubuntu1"): "14.2.0-13ubuntu1",
        ("resolute", "libselinux", "3.9-2"): "3.8.1-1build2",
        ("resolute", "libselinux", "3.9-3"): "3.8.1-1build2",
    }
    jobs = []
    if paired_pins:
        # These explicit source-log controls must not pick up unrelated
        # Proposed rollbacks, even if another family is present in the lock.
        renames = renames or {}
        if not renames.keys() <= paired_pins.keys() or len(set(renames.values())) != len(renames):
            raise ValueError("Invalid paired binary replacements")
        for name, (old, new) in paired_pins.items():
            row, = [r for r in records if r["package"] == name and r["arch"] in (target, "all")]
            if row["version"] != old or not new or new == old:
                raise ValueError("Unexpected paired version for " + name)
            binary = renames.get(name, name)
            if name in renames and (row["arch"] != target or any(r["package"] == binary for r in records)):
                raise ValueError("Conflicting paired binary: " + binary)
            folder = shared if row["arch"] == "all" else dest
            if folder is None:
                raise ValueError("Shared dependencies directory required")
            jobs.append((row, (binary, new), folder / row["filename"]))
        versions = {}
    for row in records:
        epoch, sep, v = row["version"].rpartition(":")
        if row["arch"] != target or not any(s == series and old == v for s, _, old in versions):
            continue
        path = dest / row["filename"]
        meta = fields(path, "Source", "Package")
        src = meta.get("Source", meta["Package"]).split()[0]
        new = versions.get((series, src, v))
        if new:
            jobs.append((row, (row["package"], epoch + sep + new), path))
    if not jobs:
        # Not every paired-archive control needs a rollback. Keep this a no-op
        # so extend() can still add native sibling pins, then reject the
        # control there if neither operation has work to do.
        return []
    def fetch(job):
        row, key, path = job
        item = acquire(key, path, row["arch"], path.parent, snapshot, None, blocked)
        if not item:
            raise ValueError(f"Missing common archive binary: {key}")
        return item[0]
    with ThreadPoolExecutor(max_workers=4) as pool:
        replacements = list(pool.map(fetch, jobs))
    changes = []
    for (row, _, path), replacement in zip(jobs, replacements):
        changes.append({"before": row.copy(), "after": replacement})
        path.unlink()
        row.clear()
        row.update(replacement)
    return changes


def logged_siblings(ref, versions, records):
    """Include only ABI companions from the same verified source build log."""
    occupied = {row["package"] for row in records}
    siblings = {}
    for name, src in ref.get("native_siblings", {}).items():
        if name in ref.get("paired_renames", {}).values():
            # Renamed binaries were already acquired by common_archive.
            continue
        if name in occupied or not versions.get(name):
            raise ValueError("Unexpected shared ABI companion: " + name)
        siblings[name] = (src, versions[name])
    return siblings


def pool_digest(records):
    """Commit to every package, including Architecture: all, independent of mirror and order."""
    keys = sorted((r["arch"], r["package"], r["version"], r["sha256"]) for r in records)
    return hashlib.sha256(json.dumps(keys, separators=(",", ":")).encode()).hexdigest()


def check_native_pool(contract, records, arch, directory):
    return native_pool_evidence(contract, records, arch, lambda row: fields(
        directory / row["filename"], "Depends", "Pre-Depends"))


def native_pool_evidence(contract, records, arch, control_fields):
    """Apply the same pin and mandatory-dependency checks to live and archived controls."""
    """Reject drift before building. Keep additional ABI dependencies in the verdict."""
    if pool_digest(records) != contract["pool_sha256"][arch]:
        raise ValueError(f"{arch} dependency pool differs from the frozen native closure")
    packages = {r["package"]: r for r in records if r["arch"] == arch}
    if "amd64_only" in contract:
        pins = contract["amd64_only"]
        children = {child for _, _, child, _ in contract["requires"]}
        if not pins.keys() <= children:
            raise ValueError("Unexplained AMD64-only package")
        if arch == "arm64" and children - packages.keys() != pins.keys():
            raise ValueError("Unexpected ARM64 dependency coverage")
        if arch == "amd64" and any(packages.get(n, {}).get("sha256") != p["sha256"]
                                   for n, p in pins.items()):
            raise ValueError("Frozen AMD64-only digest mismatch")
    evidence = []
    for parent, version, child, pin in contract["requires"]:
        if child in packages and packages[child]["version"] != pin:
            raise ValueError(f"Wrong pin for {child}")
        if parent not in packages and arch == "arm64" and parent in X86_ONLY:
            evidence.append(dict(parent=parent, child=child, parent_absent=True))
            continue
        row = packages[parent]
        if row["version"] != version:
            raise ValueError(f"Wrong parent pin for {parent}")
        control = control_fields(row)
        if not isinstance(control, dict) or set(control) - {"Depends", "Pre-Depends"}:
            raise ValueError("Invalid control fields")
        groups = ", ".join(control.values()).split(",")
        mandatory = any("|" not in g and re.match(r"^\s*" + re.escape(child) + r"(?=[:\s(]|$)", g)
                        for g in groups)
        if mandatory != (arch == "amd64") or (mandatory and child not in packages):
            raise ValueError(f"Unexpected {arch} dependency edge: {parent} -> {child}")
        evidence.append(dict(parent=parent, version=version, parent_sha256=row["sha256"],
                             child=child, mandatory=mandatory, fields=control))
    return dict(architecture=arch, pool_sha256=pool_digest(records), dependencies=evidence)


def shared_toolchains(records, additions):
    """Install both sides of a split compiler dependency, not just the pool."""
    added = {r["package"] for r in additions}
    required = set()
    if "llvm-13" in added:
        required.add("llvm-13")
    if "libobjc-14-dev" in added:
        required.update(r["package"] for r in records
                        if re.fullmatch(r"libobjc-\d+-dev", r["package"]))
    return sorted(required)


def require_shared(pins, records, config):
    available = {r["package"]: r["version"] for r in records}
    if not pins or any(not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name)
                       or available.get(name) != version for name, version in pins.items()):
        raise ValueError("Shared installation requires exact pins in both native locks")
    config.write_text("Required: " + " ".join(sorted(pins)) + "\n" + config.read_text())


def inventory(runtime, config, *, architecture=False):
    """Read the final chroot database. Keep the original command and argv visible."""
    text, count = re.subn(r"^Substitute: dsc:build_cmd (?=\S)",
                          "Substitute: dsc:build_cmd /usr/src/packages/SOURCES/buildbench-inventory ",
                          config.read_text(), flags=re.M)
    if count != 1:
        raise ValueError("Expected a single build command for inventory")
    query = runtime / "input/buildbench-inventory"
    extra = " ${Architecture}" if architecture else ""
    with query.open("x") as script:
        script.write("#!/bin/sh\nset -eu\n"
                     "echo '[buildbench] dpkg inventory begin'\n"
                     "dpkg-query -W -f='BBDEP ${Package} ${Version} ${db:Status-Status}" + extra + "\\n'\n"
                     "echo '[buildbench] dpkg inventory end'\n"
                     'exec "$@"\n')
    query.chmod(0o755)
    config.write_text(text)
    return digest(query)


def install_rebuilt(recipe, records, runtime, config):
    # Some MPI stacks pull in HIP on only one architecture. Require the
    # same library in both chroots before testing the package itself.
    names = recipe.get("require_installed", [])
    if not names:
        return {}
    if not set(names) <= set(recipe["pins"]):
        raise ValueError("Installation requested outside the rebuild plan")
    pins = {name: recipe.get("binary_version", recipe["version"]) for name in names}
    require_shared(pins, records, config)
    return {"shared_install": pins, "inventory_sha256": inventory(runtime, config)}


def install(root, runtime, work):
    """Record the chroot inventory. Only apply shared pins for profiles that request them."""
    cid = read_json(root / "case.json")["case_id"]
    settings = work / "runtime-settings.json"
    state = read_json(settings)
    observe_only = state.get("runtime_profile") == "paired-native-locked"
    pins = read_json(ROOT / "scripts/shared-install.json").get(cid)
    if pins is None and not observe_only:
        return
    build = read_json(runtime / "manifest.json")["build"]
    lock = read_json(runtime / build["dependency_lock"])
    if lock["case_id"] != cid:
        raise ValueError("Unexpected dependency lock")
    if not observe_only:
        require_shared(pins, lock["dependencies"], runtime / build["buildconfig"])
        state["shared_install"] = pins
    if not state.get("inventory_sha256"):
        state["inventory_sha256"] = inventory(runtime, runtime / build["buildconfig"],
                                             architecture=observe_only or bool(state.get("recorded_build_directory")))
    elif digest(runtime / "input/buildbench-inventory") != state["inventory_sha256"]:
        raise ValueError("Inventory script changed during setup")
    save(settings, state)


def revision_binary(revision, arch, dest, blocked):
    """Use the audited Ubuntu revision on both machines, never a nearby version."""
    old, new = revision["before"], revision["after"]
    if old == new or old.rsplit("-", 1)[0] != new.rsplit("-", 1)[0]:
        raise ValueError("Expected only a packaging revision")
    sha = revision["binary_sha256"][arch]
    item = acquire((revision["package"], new), None, arch, dest, revision["snapshot"],
                   {sha}, blocked, revision["source"])
    if not item or item[0]["sha256"] != sha:
        raise ValueError("Missing verified revision for " + arch)
    return item


def check_snapshot_tool(control, version, series, stamp, reference):
    """Only supplement a missing tool from the same suite, date and library version."""
    if (control.get("archive"), control["suite"], control["snapshot"]) != ("ubuntu", series, stamp):
        raise ValueError("Supplement must match the frozen Ubuntu snapshot")
    tool = control["tool"]
    if not version or control.get("base_version", control["packages"][tool]["version"]) != version:
        raise ValueError("Missing or inconsistent library version for " + tool)
    diagnostics = {
        "graphviz": (b"dpkg-query: no packages found matching graphviz",
                     b'Error: Layout type: "dot" not recognized.', b'Error: Format: "png" not recognized.'),
        "python3-setuptools": (b"from setuptools import setup, find_packages",
                               b"ModuleNotFoundError: No module named 'setuptools'"),
    }
    if tool not in diagnostics or not all(token in reference for token in diagnostics[tool]):
        raise ValueError("No matching tool diagnostics")
    for name in control["packages"]:
        visited = set()
        while name != tool:
            if name in visited or name not in control["packages"]:
                raise ValueError("Dependency is not reachable from " + tool)
            visited.add(name)
            name = control["packages"][name].get("required_by")


def snapshot_binaries(control, arch, dest, blocked):
    """Explicit archive control. Hashes come from the signed, dated Packages indexes."""
    ubuntu = control.get("archive") == "ubuntu"
    if control.get("architecture", arch) != arch:
        raise ValueError("Incorrect snapshot package architecture")
    root = (SNAPSHOT + "/" if ubuntu else "https://snapshot.debian.org/archive/debian/") + control["snapshot"]
    result, depends = {}, {}
    for name, pin in control["packages"].items():
        version, src = pin["version"], pin["source"]
        filename = f"{name}_{version.split(':')[-1]}_{arch}.deb"
        size, sha = pin[arch]
        if sha in blocked:
            raise ValueError("Blocked archive binary")
        prefix = src[:4] if src.startswith("lib") else src[0]
        component = pin["component"] if ubuntu else "main"
        if component not in {"main", "universe"}:
            raise ValueError("Unexpected archive component")
        url = f"{root}/pool/{component}/{prefix}/{src}/{filename}"
        path = download(dict(file=filename, origin=url, sha256=sha, bytes=size), dest, filename)
        meta = fields(path, "Package", "Version", "Architecture", "Source", "Depends")
        if (meta["Package"], meta["Version"], meta["Architecture"],
                meta.get("Source", name).split()[0]) != (name, version, arch, src):
            raise ValueError("Wrong archive binary: " + filename)
        depends[name] = meta["Depends"]
        result[name, version] = (dict(package=name, version=version, filename=filename,
                                      arch=arch, sha256=sha), url)
    for name, pin in control["packages"].items():
        if ubuntu and name == control.get("tool"):
            if not re.search(r"(?:^|,\s*)" + re.escape(control["base"]) + r"(?::any)?(?:\s|,|$)", depends[name]):
                raise ValueError("Missing tool dependency on frozen library")
            continue
        if "original" not in pin and not re.search(
                rf"(?:^|,\s*){re.escape(name)}(?:\s|,|$)", depends[pin["required_by"]]):
            raise ValueError("Missing recorded dependency edge for " + name)
    return result


def retire_snapshot_version(directory, prior, replacement):
    """Keep OBS from preferring a superseded .deb in this disposable pool."""
    name, arch = prior["package"], prior["arch"]
    filename = f"{name}_{prior['version'].split(':')[-1]}_{arch}.deb"
    updated = f"{name}_{replacement['version'].split(':')[-1]}_{arch}.deb"
    if (Path(filename).name != filename or prior["filename"] != filename or
            Path(updated).name != updated or replacement["filename"] != updated or
            replacement["package"] != name or replacement["arch"] != arch or
            prior["version"] == replacement["version"] or
            replacement["filename"] == filename or
            digest(directory / filename) != prior["sha256"] or
            digest(directory / replacement["filename"]) != replacement["sha256"]):
        raise ValueError("Unverified snapshot version change")
    (directory / filename).unlink()


def verify_snapshot_shared(control, records, shared):
    by_name = {row["package"]: row for row in records if row["arch"] == "all"}
    for name, pin in control["packages"].items():
        row = by_name.get(name)
        filename = f"{name}_{pin['version'].split(':')[-1]}_all.deb"
        size, sha = pin["all"]
        if (not row or row["version"] != pin["version"] or row["sha256"] != sha
                or row["filename"] != filename or (shared / filename).stat().st_size != size
                or digest(shared / filename) != sha):
            raise ValueError("Inconsistent shared snapshot package " + name)


def setup_pool(control, snapshot, records, shared, blocked):
    """Restore a setup plugin at the exact version of its installed parent."""
    tool, base = control["tool"], control["base"]
    by_name = {r["package"]: r for r in records}
    parent = by_name[base]["version"]
    pins = {r["package"]: r for r in control["packages"]}
    originals = {name: pin["original"] for name, pin in pins.items() if "original" in pin}
    originals[tool] = control["before_sha256"]
    if (snapshot != control["snapshot"] or parent != control["base_version"]
            or pins[tool]["version"] != parent or set(pins) & by_name.keys() != originals.keys()):
        raise ValueError("Unexpected setup tool or dependency pins")
    for name, sha in originals.items():
        old = by_name[name]
        if old["arch"] != "all" or old["sha256"] != sha or digest(shared / old["filename"]) != sha:
            raise ValueError("Unexpected frozen package: " + name)
    def fetch_setup(name):
        pin = pins[name]
        if pin["sha256"] in blocked or not pin["path"].startswith("pool/"):
            raise ValueError("Invalid setup package")
        record = dict(Architecture="all", Filename=pin["path"], SHA256=pin["sha256"])
        row = acquire_indexed(name, pin["version"], record, SNAPSHOT + "/" + snapshot, shared, "all")
        if not row or row["sha256"] != pin["sha256"]:
            raise ValueError("Could not verify " + name)
        return name, row
    with ThreadPoolExecutor(max_workers=4) as workers:
        updated = dict(workers.map(fetch_setup, pins))
    depends = fields(shared / updated[tool]["filename"], "Depends", "Pre-Depends")["Depends"]
    if f"{base} (= {parent})" not in depends.split(", "):
        raise ValueError("Plugin does not depend on the recorded parent")
    replaced = []
    for name in originals:
        before = by_name[name]
        (shared / before["filename"]).unlink()
        records.remove(before)
        replaced.append(dict(before=before, after=updated[name]))
    records.extend(updated.values())
    return {"archive_replacements": replaced,
            "shared_pool_additions": [r for k, r in updated.items() if k not in originals],
            "setup_reference": control["reference_run"], "setup_depends": depends}


def extend(root, runtime, work):
    """Build the same extended target pool before either native build."""
    case = read_json(root / "case.json")
    cid, spec = case["case_id"], case["platform"]
    source, target = ARCH[spec["source_arch"]], ARCH[spec["target_arch"]]
    build = read_json(runtime / "manifest.json")["build"]
    path = runtime / build["dependency_lock"]
    lock = read_json(path)
    if lock["target_arch"] != spec["target_arch"] or lock["case_id"] != cid:
        raise ValueError("Unexpected pool input")
    dest = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-" + target))
    snapshot = read_json(ROOT / "cases.json")[cid]["snapshot"]
    blocked = {r["archived_sha256"] for r in read_json(ROOT / "cases/integrity-repairs.json")
               if not r.get("replacement")}
    settings = work / "runtime-settings.json"
    state = read_json(settings)
    if state["runtime_profile"] == "paired-setup-probe":
        control = read_json(ROOT / "scripts/setup-pins.json").get(cid)
        if control:
            if state.get("additional_setup_requirements") != [control["tool"]]:
                raise ValueError("Unexpected setup requirement")
            shared = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
            state.update(setup_pool(control, snapshot, lock["dependencies"], shared, blocked))
            if native := control.get("native"):
                name = native["package"]
                old, = [r for r in lock["dependencies"] if r["package"] == name]
                if (old["arch"] != target or old["sha256"] != native["original"]
                        or native[target] in blocked or digest(dest / old["filename"]) != old["sha256"]):
                    raise ValueError("Unexpected native setup dependency")
                spec_pin = dict(Architecture=target, Filename=native["path"], SHA256=native[target])
                row = acquire_indexed(name, native["version"], spec_pin, SNAPSHOT + "/" + snapshot, dest, target)
                if not row:
                    raise ValueError("Missing setup dependency " + name)
                state["archive_replacements"].append(dict(before=old.copy(), after=row))
                (dest / old["filename"]).unlink()
                old.update(row)
                state["setup_native"] = native
            # The wheel now builds, but the unchanged binary-arch target
            # also runs pytest. Require its declared version from the source build.
            if test := control.get("test_tool"):
                if test not in state["omitted_independent_build_deps"]:
                    raise ValueError("Test tool is not declared in Build-Depends-Indep")
                names = [test]
                if control.get("documentation_evidence"):
                    # override_dh_sphinxdoc is also invoked by binary-arch.
                    # Keep the original -B scope and all declared tools.
                    names = sorted(set(state["omitted_independent_build_deps"]) - {control["tool"]})
                    state["setup_documentation_evidence"] = control["documentation_evidence"]
                versions = {r["package"]: r["version"] for r in lock["dependencies"]}
                required = {name: versions[name] for name in names}
                require_shared(required, lock["dependencies"], runtime / build["buildconfig"])
                state["additional_setup_requirements"].extend(names)
                state["shared_install"] = {**required, control["tool"]: control["base_version"]}
                state["setup_test_evidence"] = control["test_evidence"]
            lock["dependency_count"] = len(lock["dependencies"])
            save(path, lock)
        state["inventory_sha256"] = inventory(runtime, runtime / build["buildconfig"], architecture=True)
        save(settings, state)
        return
    if state["runtime_profile"] in {"paired-snapshot", "source-snapshot-mode"}:
        control = read_json(ROOT / "scripts/snapshot-controls.json")[cid]
        old = {r["package"]: r for r in lock["dependencies"]}
        if control.get("tool"):
            if state["runtime_profile"] != "paired-snapshot" or old.keys() & control["packages"].keys():
                raise ValueError("Expected a paired supplement with no replacements")
            check_snapshot_tool(control, old.get(control["base"], {}).get("version"),
                                spec["series"], snapshot, (root / "logs/target-failure.log").read_bytes())
        pins = {n: p["version"] for n, p in control["packages"].items()}
        for name, pin in control["packages"].items():
            row = old.get(name)
            if "original_version" in pin and (
                    "original" not in pin or state["runtime_profile"] != "paired-snapshot"
                    or control["suite"] != spec["series"] or control["snapshot"] != snapshot
                    or control.get("archive") != "ubuntu"):
                raise ValueError("Version control requires a paired, same-day Ubuntu snapshot")
            if "original" in pin:
                if not row or (row["arch"], row["version"], row["sha256"]) != (
                        target, pin.get("original_version", pin["version"]), pin["original"]):
                    raise ValueError("Unexpected original pin: " + name)
            elif row:
                raise ValueError("Additional dependency already present: " + name)
        if control.get("architecture") == "all":
            dest = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
        replacements = snapshot_binaries(control, control.get("architecture", target), dest, blocked)
        state["archive_replacements"] = []
        for (name, _), (row, url) in replacements.items():
            if "original_version" in control["packages"][name]:
                retire_snapshot_version(dest, old[name], row)
            state["archive_replacements"].append(dict(before=old.get(name), after=row, url=url))
            old[name] = row
        lock["dependencies"] = list(old.values())
        lock["dependency_count"] = len(old)
        save(path, lock)
        config = runtime / build["buildconfig"]
        require_shared(pins, lock["dependencies"], config)
        save(settings, dict(state, snapshot_control=control, shared_install=pins,
                            inventory_sha256=inventory(runtime, config)))
        return
    contract = None
    if state["runtime_profile"] == "paired-pool":
        contract = read_json(ROOT / "scripts/native-closures.json").get(cid)
        if contract:
            history = read_json(ROOT / "cases/source-build-history.json")[cid]
            if (source, target) != ("amd64", "arm64") or history["status"] != "successful":
                raise ValueError("Unexpected native dependency reference")
            ref = dict(url=history["log_url"], sha256=history["log_sha256"])
            with tempfile.TemporaryDirectory(dir=runtime) as tmp:
                installed = verified_source_pins(Path(tmp), ref, case, source, history["build_type"])
            for parent, version, child, pin in contract["requires"]:
                if installed.get(parent) != version or installed.get(child) != pin:
                    raise ValueError(f"Native build log does not confirm {parent} -> {child}")
            state["native_closure"] = {**contract, "reference": ref}
    companions = {}
    if (state["runtime_profile"] == "paired-archive" and spec["series"] == "questing"
            and state.get("changes_distribution") == "questing-proposed"):
        # The first Questing Lintian published after the original build
        # recognizes the suite. Keep all checks and record this as a control.
        row, = [r for r in lock["dependencies"] if r["package"] == "lintian" and r["arch"] == "all"
                and r["version"] == "2.121.2ubuntu1"]
        shared = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
        prior = shared / row["filename"]
        item = acquire(("lintian", "2.122.0ubuntu1"), prior, "all", shared, snapshot,
                       {"5c16d8c658f1458aff49d640d7d7d58817f600679fbad9b0a699101e8ca66649"}, blocked)
        if not item:
            raise ValueError("Verified Questing Lintian not available")
        state["archive_replacements"] = [{"before": row.copy(), "after": item[0]}]
        prior.unlink()
        row.clear()
        row.update(item[0])
    elif state["runtime_profile"] == "paired-revision":
        revision = read_json(ROOT / "scripts/packaging-revisions.json")[cid]
        row, = [r for r in lock["dependencies"] if r["package"] == revision["package"]]
        if (row["arch"] != target or row["version"] != revision["before"]
                or row["sha256"] != revision["before_sha256"]
                or revision["suite"] != spec["series"] + "-proposed"):
            raise ValueError("Unexpected original package for revision control")
        replacement, _ = revision_binary(revision, target, dest, blocked)
        state["archive_replacements"] = [{"before": row.copy(), "after": replacement}]
        state["packaging_revision"] = revision
        state["shared_install"] = {revision["package"]: revision["after"]}
        state["inventory_sha256"] = inventory(runtime, runtime / build["buildconfig"])
        (dest / row["filename"]).unlink()
        row.clear()
        row.update(replacement)
    elif state["runtime_profile"] in {"paired-archive", "paired-native-archive"}:
        paired_pins = {}
        ref = read_json(ROOT / "scripts/source-build-logs.json").get(cid, {})
        renames = ref.get("paired_renames", {})
        if ref.get("paired_pins"):
            history = read_json(ROOT / "cases/source-build-history.json")[cid]
            if (ref["url"], ref["sha256"]) != (history["log_url"], history["log_sha256"]):
                raise ValueError("Inconsistent source build references")
            with tempfile.TemporaryDirectory(dir=runtime) as tmp:
                pins = verified_source_pins(Path(tmp), ref, case, source, history["build_type"])
            companions = logged_siblings(ref, pins, lock["dependencies"])
            paired_pins = {name: (ref["target_versions"][name], pins[name]) for name in ref["paired_pins"]}
            for old, new in renames.items():
                # A SONAME change must be anchored in both recorded builds.
                if old in paired_pins or new not in ref.get("native_siblings", {}) or old in pins:
                    raise ValueError("Unverified paired ABI replacement: " + old)
                paired_pins[old] = (read_json(ROOT / "cases.json")[cid]["packages"][old], pins[new])
            state["shared_pin_reference"] = {"url": ref["url"], "sha256": ref["sha256"]}
        shared = next((runtime / d for d in build["dependency_dirs"] if d.endswith("-all")), None)
        state["archive_replacements"] = common_archive(
            lock["dependencies"], dest, target, spec["series"], snapshot, blocked,
            paired_pins=paired_pins, shared=shared, renames=renames)
    with tempfile.TemporaryDirectory(dir=runtime) as scratch:
        pins = pool_pins(lock["dependencies"], source, target, spec["series"], snapshot, Path(scratch))
    if companions.keys() & pins.keys():
        raise ValueError("Duplicate shared pin source")
    pins.update(companions)
    if state["runtime_profile"] in REBUILD_PROFILES:
        recipe = build_recipe(PLANS[recipe_for(read_json(ROOT / "cases.json")[cid])], state["runtime_profile"])
        if source != recipe["arch"]:
            raise ValueError("Unexpected native rebuild direction")
        state["rebuilt_dependency_source"] = recipe["sha256"]
        state.update(install_rebuilt(recipe, lock["dependencies"], runtime, runtime / build["buildconfig"]))
        if "builder" in recipe:
            state["dependency_builder"] = recipe["builder"]
        if "compiler_control" in recipe:
            state["dependency_compiler_control"] = recipe["compiler_control"]
    elif not pins and not state.get("archive_replacements") and not contract:
        raise ValueError("No supported pool extension for this case")
    additions = []
    for name, (src, version) in sorted(pins.items()):
        if any(r["package"] == name for r in lock["dependencies"]):
            raise ValueError("Refusing to overwrite a recorded pin: " + name)
        item = acquire((name, version), None, target, dest, snapshot, None, blocked, src)
        if not item:
            raise ValueError(f"Cannot extend both native pools with {name}={version}")
        row, origin = item
        print("Shared pool addition:", name, version, origin)
        additions.append(row)
    lock["dependencies"].extend(additions)
    if contract:
        evidence = check_native_pool(contract, lock["dependencies"], target, dest)
        filename = ("target-native-dependencies.json" if os.environ.get("BUILD_SIDE") == "source"
                    else "native-dependencies.json")
        save(work / filename, evidence)
    # An archive pin in the pool is not proof that OBS installed it.
    # Observe both chroots without forcing any extra package into the build.
    if contract or (state["runtime_profile"] in {"paired-archive", "paired-native-archive"}
                    and state.get("archive_replacements")):
        state["inventory_sha256"] = inventory(runtime, runtime / build["buildconfig"], architecture=True)
    lock["dependency_count"] = len(lock["dependencies"])
    save(path, lock)
    # t64 packages also provide the original name. Without a preference
    # OBS aborts on e.g. gpgv -> libnpth0 before it creates the chroot.
    providers = [r["package"] for r in additions if r["package"].endswith("t64")]
    if providers:
        config = runtime / build["buildconfig"]
        config.write_text("Prefer: " + " ".join(providers) + "\n" + config.read_text())
        state["shared_pool_prefer"] = providers
    required = shared_toolchains(lock["dependencies"], additions)
    if required:
        config = runtime / build["buildconfig"]
        config.write_text("Required: " + " ".join(required) + "\n" + config.read_text())
        state["shared_toolchains"] = required
    save(settings, {**state, "shared_pool_additions": additions})


def full_build_pins(path, case, arch, build_type="binary"):
    """Read versions from a digest-pinned source success, not the target's -B log."""
    meta, pins = {}, {}
    with gzip.open(path, "rt", errors="replace") as lines:
        for line in lines:
            key, _, value = line.strip().partition(": ")
            if key in {"Build Type", "Build Architecture", "Package", "Version", "Status"}:
                meta.setdefault(key, value)
            m = re.match(r"Setting up ([a-z0-9+.-]+)(?::\S+)? \(([^)]+)\)", line)
            if m:
                pins[m[1]] = m[2]
    if meta != {"Build Type": build_type, "Build Architecture": arch, "Status": "successful",
                "Package": case["package"]["name"], "Version": case["package"]["version"]} or not pins:
        raise ValueError("Unverified Launchpad full-build log")
    return pins


def verified_source_pins(directory, ref, case, source, build_type):
    path = directory / "source.log.gz"
    subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "90", "-o", path, ref["url"]], check=True)
    if digest(path) != ref["sha256"]:
        raise ValueError("Source log digest mismatch")
    return full_build_pins(path, case, source, build_type)


def history_restore_reference(cid):
    """Paired test controls must leave existing source-history runs unchanged."""
    ref = read_json(ROOT / "scripts/source-build-logs.json").get(cid)
    return None if ref and ref.get("paired_only") else ref


def restore_full_build(case, source, runtime, build, snapshot, lock, found, wanted, blocked, native_dir,
                       *, pins_only=False):
    # Only the full-build control may replace pins, and only with versions
    # actually installed in the verified source log.
    logs = read_json(ROOT / "scripts/source-build-logs.json")
    ref = logs[case["case_id"]]
    with tempfile.TemporaryDirectory(dir=runtime) as tmp:
        pins = verified_source_pins(Path(tmp), ref, case, source,
                                    "any" if pins_only and source == "arm64" else "binary")
        if pins_only:
            # Only use versions actually installed in the pinned success.
            # Some old ABIs also require a different binary package name.
            expected = ref["target_versions"]
            removed, added = [], []
            for name, src in ref.get("native_siblings", {}).items():
                if any(n == name for n, _ in wanted) or name in expected:
                    raise ValueError("Source sibling already pinned: " + name)
                key = name, pins[name]
                item = acquire(key, None, source, native_dir, snapshot, None, blocked, src)
                if not item:
                    raise ValueError(f"Source sibling unavailable: {key}")
                found[key] = item
                added.append(item[0])
            shared_dir = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
            for name, old in expected.items():
                key = (name, old)
                if key in found:
                    prior, _ = found[key]
                    directory = native_dir
                else:
                    prior, = [r for r in lock["dependencies"] if r["arch"] == "all"
                              and (r["package"], r["version"]) == key]
                    directory = shared_dir
                original = directory / prior["filename"]
                if old == pins[name]:
                    raise ValueError("Expected different source and target versions")
                item = acquire((name, pins[name]), original, prior["arch"], directory, snapshot, None, blocked)
                if not item:
                    raise ValueError(f"Source pin unavailable: {name}={pins[name]}")
                if key in found:
                    del found[key]
                    found[name, pins[name]] = item
                else:
                    lock["dependencies"].remove(prior)
                    lock["dependencies"].append(item[0])
                original.unlink()
                added.append(item[0])
                removed.append(prior)
            return dict(reference=ref, added=added, removed=removed)
        names = {r["package"] for r in lock["dependencies"]} | {n for n, _ in wanted} | {n for n, _ in found}
        missing = {n: v for n, v in pins.items() if n not in names and not n.startswith("sbuild-build-depends-")}
        shared = [r for r in lock["dependencies"] if r["arch"] == "all"]
        native = {n: v for n, v in found}
        for n, v in native.items():
            if n in pins and pins[n] != v:
                missing[n] = pins[n]
        exact = {r["package"] for r in shared if pins.get(r["package"]) == r["version"]}
        for row in shared:
            name = row["package"]
            if name in pins and name not in exact:
                missing[name] = pins[name]
        added = []
        removed = []
        dest = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
        root = f"{SNAPSHOT}/{snapshot}"
        suite = case["platform"]["series"]
        for release, component in ((s, c) for s in (suite, suite + "-proposed") for c in ("main", "universe")):
            if not missing or snapshot < "20230301":
                break
            index = snapshot_index(root, release, component, Path(tmp), missing, source)
            for n, record in sorted(index.items()):
                arch = record["Architecture"]
                if arch not in {source, "all"} or record["SHA256"] in blocked:
                    continue
                if (n in native and arch != source) or (n in {r["package"] for r in shared} and arch != "all"):
                    continue
                directory = native_dir if arch == source else dest
                row = acquire_indexed(n, missing[n], record, root, directory, arch)
                if row:
                    if arch == source:
                        if n in native:
                            previous, _ = found.pop((n, native[n]))
                            (native_dir / previous["filename"]).unlink()
                            removed.append(previous)
                        found[n, missing[n]] = row, row["url"]
                    else:
                        lock["dependencies"].append(row)
                    added.append([n, missing.pop(n)])
                    exact.add(n)
        for row in shared:
            name = row["package"]
            if name in exact and row["version"] != pins[name]:
                (dest / row["filename"]).unlink()
                lock["dependencies"].remove(row)
                removed.append(row)
        return dict(reference=ref, added=added, removed=removed, not_in_pool=missing)


def rebuilt_pins(directory, missing, dest, blocked, recipe):
    """Import only native pins missing from the official pool, from this workflow's source build."""
    source, version, arch = recipe["source"], recipe["version"], recipe["arch"]
    if recipe.get("builder_packages"):
        installed = dict(line.split("\t") for line in
                         (directory / "build-packages.tsv").read_text().splitlines())
        for package, expected in recipe["builder_packages"].items():
            if installed.get(f"{package}:{arch}", installed.get(package)) != expected:
                raise ValueError("Unexpected build dependency: " + package)
        if (directory / "compiler-control.txt").read_text().strip() != recipe.get("compiler_control", "default"):
            raise ValueError("Unexpected dependency compiler options")
    if "builder" in recipe:
        suite, compiler = (directory / "actual-builder.txt").read_text().splitlines()
        if (suite != recipe["builder"]["suite"] or compiler.split(".")[0] != recipe["builder"]["gcc_major"]
                or (directory / "compiler-control.txt").read_text().strip() != recipe.get("compiler_control", "default")):
            raise ValueError("Unexpected dependency toolchain")
    if "compiler_control" in recipe and (directory / "compiler-control.txt").read_text().strip() != recipe["compiler_control"]:
        raise ValueError("Incorrect compiler control for rebuilt packages")
    dsc = f"{source}_{version}.dsc"
    if f"{recipe['sha256']}  {dsc}" not in (directory / "source.sha256").read_text().splitlines():
        raise ValueError("Unexpected source digest for rebuilt packages")
    info = (directory / f"{source}_{version}_{arch}.buildinfo").read_text().splitlines()
    if f"Source: {source}" not in info or f"Version: {version}" not in info:
        raise ValueError("Incorrect source build metadata")
    allowed = set(recipe["pins"])
    binary_version = recipe.get("binary_version", version)
    found = {}
    for name, pin in sorted(missing):
        if name not in allowed or pin != ("1:" if name == "bsdutils" else "") + binary_version:
            continue
        filename = f"{name}_{binary_version}_{arch}.deb"
        path = directory / filename
        checksum = digest(path)
        if checksum in blocked or f" {checksum} {path.stat().st_size} {filename}" not in info:
            raise ValueError("Rebuilt package not verified by buildinfo: " + filename)
        if "binary_sha256" in recipe and recipe["binary_sha256"].get(filename) != checksum:
            raise ValueError("Rebuilt package differs from the frozen binary: " + filename)
        meta = fields(path, "Source", "Package", "Architecture", "Version")
        if (meta.get("Source", meta["Package"]).split()[0] != source or
                (binary_version != version and meta.get("Source") != f"{source} ({version})") or
                (meta["Package"], meta["Architecture"], meta["Version"]) != (name, arch, pin)):
            raise ValueError("Unexpected rebuilt package: " + filename)
        shutil.copyfile(path, dest / filename)
        found[name, pin] = (dict(package=name, version=pin, arch=arch, filename=filename,
                                 sha256=checksum), "rebuilt:" + dsc)
    if not found:
        raise ValueError(f"No missing {source} pins for this control")
    return found


def target_emulator_exception(cid, settings):
    # Auto source runs omit the target helper. Native pairs omit it on *both* runners.
    if settings.get("runtime_profile", "").startswith("paired-native"):
        return False
    return "-python-biopython-" in cid or bool(settings["reproduction_conditions"].get("go_test_runtime"))


def prepare(root, runtime, work):
    case = read_json(root / "case.json")
    cid = case["case_id"]
    source_cpu = case["platform"]["source_arch"]
    target_cpu = case["platform"]["target_arch"]
    source, target = ARCH[source_cpu], ARCH[target_cpu]
    if source_cpu != platform.machine() or source == target:
        raise ValueError("Wrong native source runner")
    manifest = read_json(runtime / "manifest.json")
    build = manifest["build"]
    lock_path = runtime / build["dependency_lock"]
    lock = read_json(lock_path)
    if lock["target_arch"] != target_cpu or build["architecture"] != target_cpu or lock["case_id"] != cid:
        raise ValueError("Target lock does not correspond to original case")
    save(work / "target-version-pins.json", lock)
    old = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-" + target))
    dest = old.with_name(old.name.removesuffix(target) + source)
    dest.mkdir()
    wanted, changes = plan(lock["dependencies"], target, source)
    repairs = read_json(ROOT / "cases/integrity-repairs.json")
    # Version replacements (e.g. the Focal libpsl fallback) describe a local
    # incompatibility, not corrupt bytes on newer releases.
    blocked = {item["archived_sha256"] for item in repairs if not item.get("replacement")}
    series = case["platform"]["series"]
    snapshot = read_json(ROOT / "cases.json")[cid]["snapshot"]
    ghc_pins = kinetic_ghc_pins(series, source, snapshot, {name for name, _ in wanted})
    for name, (_, version) in ghc_pins.items():
        wanted[name, version] = None
    found = exact_repairs(repairs, source, wanted, dest)
    found.update(reuse(wanted.keys() - found.keys(), source, dest, blocked))
    hashes = {}
    for arch, asset in frozen_cases().values():
        if arch == source:
            for r in read_json(asset.parent / "config/dependency-lock.json")["dependencies"]:
                if r["arch"] == source and r["sha256"] not in blocked:
                    hashes.setdefault((r["package"], r["version"]), set()).add(r["sha256"])
    def fetch(key):
        original = old / wanted[key]["filename"] if wanted[key] else None
        src = ghc_pins[key[0]][0] if key[0] in ghc_pins else None
        return acquire(key, original, source, dest, snapshot, hashes.get(key), blocked, src)
    # A single transient 429/5xx can otherwise invalidate an entire pool.
    settings = read_json(work / "runtime-settings.json")
    if native_setup := settings.get("setup_native"):
        key = native_setup["package"], native_setup["version"]
        if key not in wanted or not wanted[key] or wanted[key]["sha256"] != native_setup[target]:
            raise ValueError("Unexpected target setup pin")
        hashes[key] = {native_setup[source]}
        if key in found and found[key][0]["sha256"] != native_setup[source]:
            raise ValueError("Wrong reused native setup dependency")
    if settings.get("runtime_profile") in {"paired-snapshot", "source-snapshot-mode"}:
        control = read_json(ROOT / "scripts/snapshot-controls.json")[cid]
        if settings.get("snapshot_control") != control:
            raise ValueError("Inconsistent snapshot control")
        if control.get("architecture") == "all":
            # The common pool is retained when the native directory changes.
            shared = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
            verify_snapshot_shared(control, lock["dependencies"], shared)
        else:
            rows = snapshot_binaries(control, source, dest, blocked)
            if not rows.keys() <= wanted.keys():
                raise ValueError("Unequal snapshot pools")
            found.update(rows)
    if settings.get("runtime_profile") == "paired-revision":
        revision = settings["packaging_revision"]
        key = revision["package"], revision["after"]
        if key not in wanted:
            raise ValueError("Shared revision missing from target lock")
        found[key] = revision_binary(revision, source, dest, blocked)
    if settings.get("runtime_profile") in REBUILD_PROFILES:
        recipe = build_recipe(PLANS[recipe_for(read_json(ROOT / "cases.json")[cid])], settings["runtime_profile"])
        if source != recipe["arch"] or settings.get("rebuilt_dependency_source") != recipe["sha256"]:
            raise ValueError("Unexpected dependency rebuild")
        rebuilt = rebuilt_pins(work / "rebuilt-pins", wanted.keys() - found.keys(), dest, blocked, recipe)
        save(work / "rebuilt-dependencies.json", [item for item, _ in rebuilt.values()])
        found.update(rebuilt)
    probe = settings.get("runtime_profile") in {
        "source-archive-probe", "source-archive-native-probe", "source-archive-mode-probe",
        "source-ssl-dev-probe"}
    for workers in ((6,) if probe else (6, 2)):
        missing = sorted(wanted.keys() - found.keys())
        if not missing:
            break
        print("reused", len(found), "remaining pins", len(missing), flush=True)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for k, pair in zip(missing, pool.map(fetch, missing)):
                if pair:
                    found[k] = pair
    if native_setup:
        key = native_setup["package"], native_setup["version"]
        if key not in found or found[key][0]["sha256"] != native_setup[source]:
            raise ValueError("Native setup dependency not verified")
    drift = archive_probe(wanted, found, dest, old, source, series, snapshot, blocked) if probe else []
    # During Noble's time_t transition some binaries changed ABI on only one
    # architecture. Follow the actual dependency edge and keep the difference explicit.
    abi_changes = native_edges(found, wanted, dest, source, series, snapshot, blocked,
                               settings.get("native_closure"))
    abi_changes.extend(["ghc", name, v] for name, (_, v) in ghc_pins.items() if (name, v) in found)
    if case["platform"]["series"] == "noble":
        names = {r["package"] for r in lock["dependencies"]}
        for (name, version), (row, donor) in list(found.items()):
            if not donor.startswith("launchpad-"):
                continue
            control = fields(dest / row["filename"], "Depends", "Pre-Depends")
            for dep in re.findall(r"(?:^|,\s*)([a-z0-9+.-]+t64)\b", ", ".join(control.values())):
                if dep in names or dep[:-3] not in names:
                    continue
                path = frozen_cases()[donor][1].parent / "config/dependency-lock.json"
                native = next((r for r in read_json(path)["dependencies"] if r["package"] == dep), None)
                if not native:
                    continue
                key = (dep, native["version"])
                original = next(r for r in lock["dependencies"] if r["package"] == dep[:-3])
                extra = acquire(key, old / original["filename"], source, dest, snapshot, {native["sha256"]}, blocked)
                if extra:
                    found[key] = extra
                    names.add(dep)
                    abi_changes.append([name, dep, native["version"]])
    exceptions = []
    archive_resolved = set()
    arch_omissions = []
    explicit_pin_profiles = {
        *REBUILD_PROFILES,
        "paired-native-locked",
        "paired-snapshot", "source-snapshot-mode",
        "paired-revision",
        "source-full-probe", "source-pins-probe", "source-pins-mode-probe",
        "source-archive-probe", "source-archive-native-probe", "source-archive-mode-probe",
    }
    if settings.get("runtime_profile") not in explicit_pin_profiles:
        # Some Ubuntu Proposed pins were published only for the target ISA.
        # The exact version therefore cannot exist in the native source pool.
        # Use the same dated snapshot's published native version as a clearly
        # recorded counterfactual. Exact pins remain untouched whenever one
        # was available.
        automatic, arch_omissions = source_archive_fallback(
            wanted, found, dest, old, source, series, snapshot, blocked)
        if automatic:
            exceptions.append({"automatic_source_archive_fallback": automatic})
            # The original pin is unavailable, but the same-dated native
            # archive package satisfies the build. Keep the replacement in
            # exceptions for audit and do not report it as an unresolved
            # dependency.
            archive_resolved = {(name, before) for name, before, _ in automatic}
        if arch_omissions:
            exceptions.append({"automatic_source_arch_omission": arch_omissions})
            # Positive Launchpad history shows this target binary was never
            # built for the native series/architecture. It is not a missing
            # native package; keep the omission explicit for the pair audit.
            archive_resolved.update((name, version) for name, version in arch_omissions)
    missing = sorted(k for k in wanted.keys() - found.keys() if k not in archive_resolved)
    # Cross libc headers have Architecture: all but are specific to the
    # compiler's destination. Retain the existing set and add exact siblings.
    shared = {r["package"]: r for r in lock["dependencies"] if r["arch"] == "all"}
    if ("libc6-dev-amd64-cross" in shared and source == "amd64"
            and "libc6-dev-arm64-cross" not in shared):
        all_dir = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
        for prefix in ("libc6", "libc6-dev", "linux-libc-dev"):
            ref = shared.get(prefix + "-amd64-cross")
            name = prefix + "-arm64-cross"
            if not ref or name in shared:
                continue
            key = name, ref["version"]
            pair = acquire(key, all_dir / ref["filename"], "all", all_dir, snapshot, None, blocked)
            if pair:
                found[key] = pair
                exceptions.append({"cross_headers": [*key, pair[1]]})
            else:
                missing.append(key)
    if probe:
        # Keep missing original pins visible even if a different build succeeded.
        exceptions.append({"source_archive_probe": drift})
    config = runtime / build["buildconfig"]
    # This local 'all' bootstrap package contains target ELF binaries. Let
    # OBS preinstall the native frozen coreutils already in the source pool.
    shim = "zzzz-buildbench-essential-shim"
    for row in list(lock["dependencies"]):
        if row["package"] == shim:
            all_dir = next(runtime / d for d in build["dependency_dirs"] if d.endswith("-all"))
            (all_dir / row["filename"]).unlink()
            lock["dependencies"].remove(row)
            config.write_text(config.read_text().replace(" " + shim, ""))
            exceptions.append("native coreutils replaces target-only ELF bootstrap shim")
    if series == "noble" and source == "arm64" and {"libssl3t64", "libpython3.11-minimal"} <= {
            p for p, _ in found} and "buildengine: debootstrap" in config.read_text():
        config.write_text(config.read_text().replace("buildengine: debootstrap", "buildengine: none"))
        exceptions.append("native OBS bootstrap for Python 3.11 with libssl3t64")
    history = settings.get("source_historical_build_mode")
    restore = (history_restore_reference(cid)
               if history and settings["runtime_profile"] not in {"source-history-builder-rebuild", "source-history-rebuild"}
               else None)
    if restore and (restore["sha256"] != history["log_sha256"] or restore["url"] != history["log_url"]):
        raise ValueError("Source dependency pins and build mode refer to different logs")
    if restore or settings.get("runtime_profile") in ("source-full-probe", "source-pins-probe", "source-pins-mode-probe"):
        pins_only = "target_versions" in restore if restore else settings["runtime_profile"] != "source-full-probe"
        detail = restore_full_build(case, source, runtime, build, snapshot, lock, found, wanted, blocked, dest,
                                    pins_only=pins_only)
        exceptions.append({("source_pins_probe" if pins_only else "full_build_probe"): detail})
    if settings.get("runtime_profile") in ("paired-binary-probe", "source-mode-probe", "source-full-probe", "source-pins-mode-probe",
                                           "source-archive-mode-probe", "source-recipe-probe", "source-snapshot-mode"):
        exceptions.append({"build_mode_probe": [settings["recorded_build_mode"], settings["build_mode"]]})
    if settings.get("source_historical_build_mode"):
        exceptions.append({"source_historical_build_mode": settings["source_historical_build_mode"]})
    if settings.get("omitted_target_probe"):
        exceptions.append(settings["omitted_target_probe"])
    if settings.get("additional_setup_requirements"):
        exceptions.append({"additional_setup_requirements": settings["additional_setup_requirements"]})
    if settings.get("build_flag_control"):
        exceptions.append({"build_flag_control": settings["build_flag_control"]})
    if settings["runtime_profile"] in {"source-ssl-dev-probe", "source-ssl-dev-rebuild"}:
        # The development package must match the installed runtime exactly.
        version, = [v for name, v in found if name == "libssl3t64"]
        key = ("libssl-dev", version)
        root_url = f"{SNAPSHOT}/{snapshot}"
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            record = snapshot_index(root_url, series, "main", Path(tmp), {"libssl-dev": version}, source).get(key[0])
        if (not record or record["Version"] != version or record["Architecture"] != source
                or record["SHA256"] in blocked):
            raise ValueError("No matching native libssl-dev in the dated Ubuntu index")
        row = acquire_indexed(*key, record, root_url, dest, source)
        if not row:
            raise ValueError("Could not verify the indexed libssl-dev package")
        found[key] = row, row["url"]
    if abi_changes:
        exceptions.append({"additional_abi_dependencies": abi_changes})
    if settings.get("runtime_source_patch"):
        exceptions.append("target runtime modifies source")
    if target_emulator_exception(cid, settings):
        exceptions.append("target x86 emulator cannot be used on arm64")
    if "-grub2-signed-" in cid and settings.get("runtime_profile") in {"grub-uefi-44", "grub-uefi-44-2"}:
        exceptions.append({"uefi_publication_control": settings["runtime_build_assets"]})
    elif "-grub2-signed-" in cid:
        exceptions.append("arm64 UEFI publication 2.04-1ubuntu44.2 differs from amd64 2.04-1ubuntu44")
    report = dict(source_arch=source, target_arch=target, snapshot=snapshot, changes=changes,
                  unresolved=missing, exceptions=exceptions, origins={r["filename"]: url for r, url in found.values()})
    save(work / "source-dependencies.json", report)
    lock["dependencies"] = [r for r in lock["dependencies"] if r["arch"] == "all"] + [
        found[k][0] for k in sorted(found)]
    lock["dependency_count"] = len(lock["dependencies"])
    lock["target_arch"] = build["architecture"] = source_cpu
    if settings.get("native_closure"):
        evidence = check_native_pool(settings["native_closure"], lock["dependencies"], source, dest)
        save(work / "native-dependencies.json", evidence)
    build["dependency_dirs"] = [str(dest.relative_to(runtime)) if runtime / d == old else d
                                for d in build["dependency_dirs"]]
    shutil.rmtree(old)
    renamed = config.with_name(config.name.replace("-" + target + "-", "-" + source + "-"))
    config.rename(renamed)
    build["buildconfig"] = str(renamed.relative_to(runtime))
    for path in (renamed, runtime / "input/buildbench-runtime"):
        if path.exists():
            text = path.read_text()
            mapped = text.replace("setarch " + target_cpu + " -R", "setarch " + source_cpu + " -R")
            if text != mapped:
                path.write_text(mapped)
    save(lock_path, lock)
    save(runtime / "manifest.json", manifest)
    print("source dependency pool prepared", len(found), "unresolved", len(missing), flush=True)


def verify(root, output, work):
    case = read_json(root / "case.json")
    cpu = case["platform"]["source_arch"]
    arch = ARCH[cpu]
    deps = read_json(work / "source-dependencies.json")
    result_file = output / "build-result.json"
    result = read_json(result_file) if result_file.is_file() else {}
    code = int((work / "validator-baseline-1.exit").read_text())
    binaries = []
    for item in result.get("artifacts") or []:
        if item.get("kind") != "binary":
            continue
        path = (output / item["path"]).resolve()
        if path.is_relative_to(output.resolve()) and path.is_file() and path.suffix == ".deb":
            meta = fields(path, "Package", "Architecture", "Version")
            binaries.append(dict(meta, sha256=digest(path), filename=path.name))
    event_file = output / "build-events.jsonl"
    failures = [event["stage"] for event in map(json.loads, event_file.read_text().splitlines())
                if event.get("event") == "stage" and event.get("state") == "failed"] if event_file.is_file() else []
    success = (code == 0 and result.get("status") == "succeeded" and result.get("build_exit_code") == 0
               and result.get("artifact_validation_passed") is True and result.get("patch_applied") is False
               and not failures
               and result.get("target_arch") == cpu == platform.machine() and result.get("case_id") == case["case_id"]
               and not result.get("timed_out") and any(b["Architecture"] == arch for b in binaries)
               and all(b["Architecture"] in (arch, "all") for b in binaries))
    if deps["unresolved"]:
        category = "source_dependencies_incomplete"
    elif success:
        category = "source_conditions_differ" if deps["exceptions"] else "source_succeeded"
    elif result.get("timed_out") or code == 124:
        category = "source_timeout"
    elif result.get("status") == "succeeded":
        category = "source_artifact_unverified"
    elif result.get("status") == "unresolvable" or "dependency_resolution" in failures:
        category = "source_dependency_resolution_failed"
    elif "package_build" in failures:
        category = "source_build_failed"
    else:
        category = "source_unverified"
    passed = category == "source_succeeded"
    verdict = dict(category=category, status="succeeded" if passed else "unverified",
                   case_id=case["case_id"], source_arch=arch, target_arch=deps["target_arch"],
                   source_digest=case["integrity"]["source_input_aggregate_sha256"],
                   validator_exit=code, build_exit_code=result.get("build_exit_code"),
                   native_build_succeeded=success, binaries=binaries, unresolved=len(deps["unresolved"]),
                   failed_stages=failures, validator_status=result.get("status"),
                   exceptions=deps["exceptions"], reasons=[] if passed else [category])
    save(work / "source-verdict.json", verdict)
    print(category, "native packages:", len(binaries), "validator exit:", code)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit({"prepare": prepare, "verify": verify, "extend": extend,
              "install": install}[sys.argv[1]](*map(Path, sys.argv[2:])))
