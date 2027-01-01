#!/usr/bin/env python3
"""Apply the recorded build invocation to a disposable OBS work directory."""

import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import tarfile
from pathlib import Path
from pilot import PAIRED_CPUS, case_path, pilots
from run_baseline import historical_limit, historical_package_time


LIBUNWIND = "launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91"
MLMMJ = "launchpad-questing-amd64-arm64-mlmmj-67f08081ad07"
HTML_XML_UTILS = "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84"
LIBGOVIRT = "launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776"
QTCONTACTS = "launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d"
QTCONTACTS_DELAY_CALL = 48  # third fromUri in signalEmission, after the official six warnings
QTPIM = "launchpad-oracular-arm64-amd64-qtpim-opensource-src-2b5c2f205d2b"
PYTHON_INTBITSET = "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446"
LUA_LUV = "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8"
COWSQL = "launchpad-noble-arm64-amd64-cowsql-cfbcbf2fa889"
XSIMD = "launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889"
COWSQL_SEED = "0x315c981e"
GLOBALPLATFORM = "launchpad-noble-arm64-amd64-globalplatform-df0b1ad38fd5"
GTK3BINDINGS = "launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa"
HIPPOMOCKS = "launchpad-resolute-amd64-arm64-hippomocks-f6b540954c90"
DNSCAP = "launchpad-resolute-arm64-amd64-dnscap-1198fcbd04b6"
QTORGANIZER_EDS = "launchpad-oracular-arm64-amd64-qtorganizer-eds-3a12a7097a09"
QTORGANIZER_TARGET_REPEATS = 16
QTORGANIZER_VIEW_START_DELAY_MS = 1000
JELLYFISH = "launchpad-noble-arm64-amd64-jellyfish-8dcccdb01571"
PYINSTRUMENT = "launchpad-resolute-arm64-amd64-python-pyinstrument-b6735db865a5"
PYPPMD = "launchpad-oracular-arm64-amd64-python-pyppmd-2779251761a8"
MPI4PY = "launchpad-oracular-arm64-amd64-mpi4py-5fd5bd9111dc"
V2RAY_CORE = "launchpad-hirsute-arm64-amd64-golang-v2ray-core-3202fdcc8203"
LIBINSANE = "launchpad-focal-arm64-amd64-libinsane-d2cacbf5f310"
LIBCRCUTIL = "launchpad-plucky-arm64-amd64-libcrcutil-df3791b75863"
LIBSELINUX = "launchpad-resolute-arm64-amd64-libselinux-0960c210997c"
ZIM_TOOLS = "launchpad-noble-arm64-amd64-zim-tools-435516320f16"
GNOME_SHELL = "launchpad-oracular-arm64-amd64-gnome-shell-c7d8316b3552"
GNOME_SHELL_FULL_SUITE_REPEATS = 8
GNOME_SHELL_SLOWDOWN_FACTOR = 16
DQLITE = "launchpad-oracular-arm64-amd64-dqlite-73a783215973"
DQLITE_RECORDED_SEED = 3680394044
DQLITE_AIO_TARGET_ATTEMPTS = 3
DQLITE_TARGET_TIMEOUT_SECONDS = 60
DQLITE_FULL_SUITE_TIMEOUT_SECONDS = 900
DQLITE_AIO_FILL_SOURCE = r"""#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/syscall.h>
#include <unistd.h>

typedef unsigned long aio_context_t;

static long read_counter(const char *path)
{
    char buf[64];
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        return -1;
    }
    ssize_t n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n <= 0) {
        return -1;
    }
    buf[n] = '\0';
    return atol(buf);
}

int main(void)
{
    aio_context_t contexts[4096];
    int n_contexts = 0;

    /* Hold every free kernel AIO event slot. The recorded dqlite build
     * failed when io_setup(1) in probeAsyncIO returned EAGAIN, which makes
     * dqlite_node_create() return DQLITE_ERROR in test/lib/server.c:66. */
    for (int round = 0; round < 60000; round++) {
        long limit = read_counter("/proc/sys/fs/aio-max-nr");
        long used = read_counter("/proc/sys/fs/aio-nr");
        if (limit > 0 && used >= 0 && used < limit && n_contexts < 4096) {
            long want = limit - used;
            while (want > 0) {
                aio_context_t context = 0;
                long rv = syscall(__NR_io_setup, (unsigned long)want, &context);
                if (rv == 0) {
                    contexts[n_contexts++] = context;
                    break;
                }
                if (want == 1) {
                    break;
                }
                want /= 2;
            }
        }
        usleep(1000);
    }
    (void)contexts;
    return 0;
}
"""
LIBMAUS2 = "launchpad-oracular-amd64-arm64-libmaus2-12ed4994dfc2"
LIBAPACHE2 = "launchpad-oracular-amd64-arm64-libapache2-mod-auth-openidc-c9b2ba1cd30f"
GEIS = "launchpad-plucky-arm64-amd64-geis-fd1a3919010f"
ALERTMANAGER = "launchpad-groovy-arm64-amd64-alertmanager-irc-relay-6dae554a134b"
BIOPYTHON = "launchpad-focal-arm64-amd64-python-biopython-46662840e6ac"
OPENTELEMETRY_CPP = "launchpad-plucky-arm64-amd64-opentelemetry-cpp-f8f80a84f833"
CONTAINERS_STORAGE = "launchpad-resolute-arm64-amd64-golang-github-containers-storage-be92af2ba501"
EZTRACE = "launchpad-noble-arm64-amd64-eztrace-6704f0f70e95"
MSOLVE = "launchpad-noble-arm64-amd64-msolve-931635f4ebc2"
# Candidate from the end of the recorded build minus 9000 s of inactivity
# and 21 s of concurrent eco11 work. Launchpad did not log the actual seed.
MSOLVE_CHGVAR_SEED = 1702752893
FENICS = "launchpad-mantic-arm64-amd64-fenics-dolfinx-d7bc0ff9f8a5"
PYTHON_APT = "launchpad-plucky-arm64-amd64-python-apt-f8750ff50ddf"
RECEPTOR = "launchpad-noble-arm64-amd64-receptor-8f326a503236"
PYFFTW = "launchpad-focal-arm64-amd64-pyfftw-f9b533c96808"
URWID = "launchpad-noble-arm64-amd64-urwid-51226e8a6f4a"
GLOO_CUDA = "launchpad-mantic-amd64-arm64-gloo-cuda-4c238c853c4d"
GRUB2_SIGNED = "launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1"
GROOVY_PYTHON_CASES = {
    ALERTMANAGER,
}
GROOVY_PYTHON_VERSIONS = {
    "python3": "3.8.2-0ubuntu2",
    "python3-minimal": "3.8.2-0ubuntu2",
    "libpython3-stdlib": "3.8.2-0ubuntu2",
    "python3.8": "3.8.5-1~20.04.2",
    "python3.8-minimal": "3.8.5-1~20.04.2",
    "libpython3.8-stdlib": "3.8.5-1~20.04.2",
    "libpython3.8-minimal": "3.8.5-1~20.04.2",
}
ALERTMANAGER_PYTHON_VERSION = "3.8.6-1"
AMD64_NATIVE_BOOTSTRAP = {
    # The recorded dependency pools lack a usable debootstrap wget: Hirsute
    # has no wget, while the exported Noble wget requires newer t64 libraries.
    # Two other Noble pools cannot configure Python 3.11 during debootstrap
    # because the frozen pool has libssl3t64 but not libssl3. Questing jsonnet
    # also leaves an incomplete debootstrap root after dependency recovery.
    "launchpad-hirsute-arm64-amd64-golang-v2ray-core-3202fdcc8203",
    "launchpad-noble-arm64-amd64-jellyfish-8dcccdb01571",
    "launchpad-noble-arm64-amd64-msolve-931635f4ebc2",
    "launchpad-noble-arm64-amd64-pynfft-ab05746a7dae",
    "launchpad-noble-arm64-amd64-python-igraph-28f74e97d082",
    "launchpad-noble-arm64-amd64-receptor-8f326a503236",
    "launchpad-noble-arm64-amd64-rocm-device-libs-7e5a4c1f9492",
    "launchpad-noble-arm64-amd64-zim-tools-435516320f16",
    "launchpad-questing-arm64-amd64-jsonnet-81bc3ec2306c",
    "launchpad-groovy-arm64-amd64-golang-github-mmcloughlin-avo-472bebf32a26",
}
ARCH_ONLY_RECIPE_CASES = {
    "launchpad-jammy-amd64-arm64-python-hug-c0ae7695bec4",
    "launchpad-mantic-amd64-arm64-haskell-tldr-e08dd2db85e1",
    "launchpad-noble-amd64-arm64-haskell-copilot-c99-1fb879daa3b8",
    "launchpad-oracular-amd64-arm64-python-msgspec-6f918d331f35",
    "launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7",
    "launchpad-jammy-amd64-arm64-libmbim-32c606c4686e",
}
SDPA = "launchpad-resolute-amd64-arm64-sdpa-be248a545b17"
BUILD_COMMAND = re.compile(
    rb"Command: dpkg-buildpackage (?P<sanitize>--sanitize-env )?-us -uc "
    rb"-m(?P<maintainer>Launchpad Build Daemon <buildd@[a-z0-9-]+(?:\.buildd)?>) "
    rb"(?P<mode>-[Bb]) -rfakeroot"
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def urwid_test_order_command(runtime, command):
    """Install the recorded test discovery order into the frozen build input."""
    shutil.copyfile(Path(__file__).with_name("urwid_test_order.py"),
                    runtime / "input/sitecustomize.py")
    return "env PYTHONPATH=/usr/src/packages/SOURCES " + command


def build_flags(reference, mode):
    if mode not in {"-B", "-b"}:
        raise ValueError("Invalid historical binary build mode")
    with reference.open("rb") as log:
        for line in log:
            if line.startswith(b"Command: dpkg-buildpackage "):
                match = BUILD_COMMAND.fullmatch(line.strip())
                if not match or match["mode"].decode("ascii") != mode:
                    raise ValueError("Historical dpkg-buildpackage command differs from the recorded form")
                sanitize = ["--sanitize-env"] if match["sanitize"] else []
                return [*sanitize, "-us", "-uc", "-m" + match["maintainer"].decode("ascii"),
                        mode, "-rfakeroot"], "recorded_command"
            if line.startswith(b"dpkg-buildpackage: info: source package "):
                break
    return ["-us", "-uc", mode, "-rfakeroot"], "catalog_build_mode"


def replay_maintainer(flags, lock):
    # OBS runs lintian on the completed .changes. Launchpad's private
    # buildd address isn't a valid maintainer outside that network.
    if not any(row["package"] == "lintian" for row in lock["dependencies"]):
        return flags
    return [flag for flag in flags if not re.fullmatch(
        r"-mLaunchpad Build Daemon <buildd@[a-z0-9-]+\.buildd>", flag)]


def launchpad_distribution(reference, series):
    # sbuild sets the upload suite independently of the Debian changelog.
    with reference.open("rb") as stream:
        line = next((row.strip() for row in stream if row.startswith(b"Distribution: ")), b"")
    suite = series + "-proposed"
    if line != ("Distribution: " + suite).encode("ascii"):
        raise ValueError("The proposed upload suite is not confirmed by the Launchpad log")
    return suite


def independent_build_deps(dsc):
    """Names listed only in Build-Depends-Indep, which -B must exclude."""
    fields = {}
    current = None
    for line in dsc.read_text(encoding="utf-8").splitlines():
        if line.startswith((" ", "\t")) and current:
            fields[current] += " " + line.strip()
        elif ": " in line:
            current, value = line.split(": ", 1)
            fields[current] = value
        else:
            current = None
    def names(field):
        return {match.group(1) for item in fields.get(field, "").split(",")
                for alternative in item.split("|")
                if (match := re.match(r"\s*([a-z0-9][a-z0-9+.-]*)", alternative))}
    return sorted(names("Build-Depends-Indep") - names("Build-Depends") - names("Build-Depends-Arch"))


def arch_only_recipe(source, target):
    """Make an unsigned disposable dsc whose dependencies match dpkg -B."""
    original = source.read_bytes()
    text = original.decode("utf-8")
    if text.startswith("-----BEGIN PGP SIGNED MESSAGE-----\n"):
        text = text.split("\n\n", 1)[1].split("\n-----BEGIN PGP SIGNATURE-----", 1)[0]
    text, removed = re.subn(r"(?m)^Build-Depends-Indep:.*(?:\n[ \t].*)*\n", "", text)
    if removed != 1:
        raise ValueError("Expected exactly one Build-Depends-Indep field")
    adjusted = (text.rstrip() + "\n").encode("utf-8")
    if target.is_file():
        temporary = target.with_name(target.name + ".buildbench-temp")
        temporary.write_bytes(adjusted)
        temporary.replace(target)  # cp -al created a hardlink; never edit its inode.
    else:
        target.write_bytes(adjusted)
    return {"reason": "OBS dsc parser includes Build-Depends-Indep despite recorded dpkg-buildpackage -B",
            "original_sha256": hashlib.sha256(original).hexdigest(),
            "effective_sha256": hashlib.sha256(adjusted).hexdigest(),
            "recipe": target.name}


def select_historical_versions(runtime, lock_path, build, versions):
    lock = read_json(lock_path)
    candidates = lock["dependencies"]
    available = {(item["package"], item["version"]) for item in candidates}
    directories = {name.rsplit("-", 1)[1]: runtime / name for name in build["dependency_dirs"]}
    selected = []
    discarded = []
    for item in candidates:
        package = item["package"]
        historical = versions.get(package)
        if item["version"] != historical and (package, historical) in available:
            (directories[item["arch"]] / item["filename"]).unlink(missing_ok=True)
            discarded.append(item["filename"])
        else:
            selected.append(item)
    lock["dependencies"] = selected
    lock["dependency_count"] = len(selected)
    write_json(lock_path, lock)
    return sorted(set(discarded))


def cowsql_command(runtime, command, nofile):
    # Only the integration suite is sensitive to concurrent socket allocation.
    # Keep the full suite and compiler parallelism, and let Munit report failures.
    launcher = runtime / "input/buildbench-cowsql-test"
    launcher.write_text(
        "#!/bin/sh\nset -eu\n"
        'case "${1##*/}" in\n'
        f'  integration-test) exec taskset -c 0 "$@" --seed {COWSQL_SEED} ;;\n'
        '  *) exec "$@" ;;\n'
        'esac\n', encoding="utf-8",
    )
    launcher.chmod(0o755)
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "mkdir -p /var/lib/sbuild\n"
            "cat >/var/lib/sbuild/apt.conf <<'EOF'\n"
            'APT::Install-Recommends "false";\n'
            'APT::AutoRemove::SuggestsImportant "false";\n'
            'APT::AutoRemove::RecommendsImportant "false";\n'
            'Acquire::Languages "none";\n'
            'APT::Keep-Downloaded-Packages "false";\n'
            "EOF\n"
            "chown abuild /usr/src/packages\n"
            "exec su -s /bin/sh abuild -c " + shlex.quote(
                f"ulimit -n {nofile} && cd /usr/src/packages/BUILD && "
                "env HOME=/sbuild-nonexistent LC_ALL=C.UTF-8 LANG=C.UTF-8 "
                "LOG_COMPILER=/usr/src/packages/SOURCES/buildbench-cowsql-test "
                "V=1 TERM=unknown APT_CONFIG=/var/lib/sbuild/apt.conf " + command
            ) + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def launchpad_builder(reference, jobs):
    # Only allow known sbuild metadata, never execute values from a build log.
    expected = {
        "DEB_BUILD_OPTIONS": f"parallel={jobs}",
        "HOME": "/sbuild-nonexistent", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
        "LOGNAME": "buildd", "USER": "buildd", "SHELL": "/bin/sh",
        "TERM": "unknown", "V": "1",
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/games",
        "SCHROOT_UID": "2001", "SCHROOT_GID": "2501",
        "SCHROOT_USER": "buildd", "SCHROOT_GROUP": "buildd",
    }
    with reference.open("rb") as log:
        if not any(line.strip() == b"User Environment" for line in log):
            raise ValueError("No Launchpad user environment")
        header = {next(log, b"").strip() for _ in range(24)}
    if not all(f"{k}={v}".encode() in header for k, v in expected.items()):
        raise ValueError("Launchpad build identity or environment differs from the proposed control")
    return expected


def launchpad_user_command(runtime, command, env, *, directory="/usr/src/packages/BUILD"):
    # This script runs only inside the disposable OBS build root.
    # A nested Meson launcher must run after switching users so that its
    # temporary tools and the package build run under the same account.
    name = ("buildbench-buildd" if command == "/usr/src/packages/SOURCES/buildbench-runtime"
            else "buildbench-runtime")
    helper = runtime / "input" / name
    if name == "buildbench-buildd" and not (runtime / "input/buildbench-runtime").is_file():
        raise ValueError("Missing inner build launcher")
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n"
            "groupadd -g 2501 buildd\n"
            "useradd -u 2001 -g 2501 -M -d /sbuild-nonexistent -s /bin/sh buildd\n"
            "chown -R buildd:buildd /usr/src/packages/BUILD\n"
            "chown buildd:buildd /usr/src/packages\n"
            f"cd -P {shlex.quote(directory)}\n"
            "exec runuser -u buildd -- " + shlex.join(["env", "-i", *(f"{k}={v}" for k, v in env.items())])
            + " /bin/sh -ec " + shlex.quote(
                'test "$(id -u)" = 2001 && test "$(id -g)" = 2501 || exit 1\n'
                f'test "$(pwd -P)" = {shlex.quote(directory)} || exit 1\n'
                'id\nexec ' + command) + "\n")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/" + name


TMPFS_BUILD_CASES = {DNSCAP, HTML_XML_UTILS, LIBSELINUX}


def tmpfs_build_command(runtime, case_id, command):
    """Change only the filesystem backing the unpacked build tree."""
    if case_id not in TMPFS_BUILD_CASES:
        raise ValueError("No audited scratch size for this package")
    helper = runtime / "input/buildbench-tree"
    # Keep the path and parent directory intact. dpkg writes the resulting
    # .deb and .changes to the parent, outside both private mounts.
    with helper.open("x", encoding="utf-8") as script:
        script.write(r"""#!/bin/sh
set -eu
tree=/usr/src/packages/BUILD
test "$(pwd -P)" = "$tree"
test -f debian/rules
cd ..
scratch=$(mktemp -d /tmp/buildbench-tree.XXXXXXXX)
mounted=0
bound=0
cleanup() {
    cd /usr/src/packages
    if [ "$bound" = 1 ]; then umount "$tree"; fi
    if [ "$mounted" = 1 ]; then umount "$scratch"; fi
    rmdir "$scratch"
}
trap cleanup EXIT
mount -t tmpfs -o size=1g,nosuid,nodev tmpfs "$scratch"
mounted=1
cp -a "$tree" "$scratch/"
diff -qr --no-dereference "$tree" "$scratch/BUILD"
mount --bind "$scratch/BUILD" "$tree"
bound=1
cd "$tree"
test "$(stat -f -c %T .)" = tmpfs
echo "[buildbench-tree] verified copy on tmpfs at $tree"
"$@"
""")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-tree " + command


def recorded_build_path(reference, package):
    """Recover the in-chroot path from the sbuild log-filter announcement."""
    with reference.open("rb") as stream:
        header = stream.read(1024 * 1024)
    matches = re.findall(rb"^I: NOTICE: Log filtering will replace '([^'\r\n]+)' with '<<PKGBUILDDIR>>'\r?$",
                         header, re.M)
    if len(matches) != 1 or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", package):
        raise ValueError("Expected one sbuild package directory")
    path = matches[0].decode("ascii")
    name = re.escape(package)
    if not re.fullmatch(rf"build/{name}-[A-Za-z0-9_]{{6}}/{name}-[A-Za-z0-9][A-Za-z0-9.+~:-]*", path):
        raise ValueError("Unexpected sbuild directory for " + package)
    return "/" + path


def launchpad_path_command(runtime, directory, command):
    """Bind the original tree and output directory under their recorded names."""
    helper = runtime / "input/buildbench-path"
    with helper.open("x", encoding="utf-8") as script:
        script.write("""#!/bin/sh
set -eu
pkg=$1
shift
parent=${pkg%/*}
test "$(pwd -P)" = /usr/src/packages/BUILD
test -f debian/rules
mkdir -p /build
mkdir "$parent"
outer=0
inner=0
created=0
cleanup() {
    cd /usr/src/packages
    if [ "$inner" = 1 ]; then umount "$pkg"; fi
    if [ "$created" = 1 ]; then rmdir "$pkg"; fi
    if [ "$outer" = 1 ]; then umount "$parent"; fi
    rmdir "$parent"
}
trap cleanup EXIT
mount --bind /usr/src/packages "$parent"
outer=1
mkdir "$pkg"
created=1
mount --bind /usr/src/packages/BUILD "$pkg"
inner=1
cd -P "$pkg"
test "$(pwd -P)" = "$pkg"
test . -ef /usr/src/packages/BUILD
test .. -ef /usr/src/packages
echo "[buildbench-path] verified $pkg"
"$@"
""")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-path " + shlex.quote(directory) + " " + command


def as_build_user(command, directory="/usr/src/packages/BUILD"):
    return (
        "chown -R abuild:abuild /usr/src/packages/BUILD\n"
        "chown abuild:abuild /usr/src/packages\n"
        "exec su -s /bin/sh abuild -c " + shlex.quote(
            "cd " + shlex.quote(directory) + " && "
            "env HOME=/sbuild-nonexistent LC_ALL=C.UTF-8 LANG=C.UTF-8 " + command
        ) + "\n"
    )


def unprivileged_build_command(runtime, command, *, before_su="", directory="/usr/src/packages/BUILD"):
    """Run a historical non-root build in OBS's normally root-owned source tree."""
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write("#!/bin/sh\nset -eu\n" + before_su + as_build_user(command, directory))
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def dqlite_recorded_seed_command(runtime, command):
    """Recreate the historical AIO exhaustion while running the recorded test.

    The official make -j4 check ran raft-uv tests that temporarily reserve all
    kernel AIO events (AioFill -> io_setup(aio-max-nr - aio-nr)).  A concurrent
    integration-test node creation then saw io_setup(1) return EAGAIN inside
    probeAsyncIO; dqlite_node_create() mapped that to DQLITE_ERROR and the
    assertion in test/lib/server.c:66 aborted cluster/restart 993/disk_mode=0.
    Hold the same resource window around the recorded Munit subtest, release
    it, and still run the complete recorded suite so every other test passes.
    """
    (runtime / "input/buildbench-dqlite-aio-fill.c").write_text(
        DQLITE_AIO_FILL_SOURCE, encoding="utf-8"
    )
    compiler = runtime / "input/buildbench-dqlite-log-compiler"
    compiler_template = r"""#!/bin/sh
set -u
echo "[buildbench-dqlite] compiler invoked: $*" >&2
# Every Automake test binary invokes this LOG_COMPILER. Serialize test
# execution here while make check still compiles test binaries with -j4.
# Other test processes wait on this lock while the aio window is held.
exec 9>/tmp/buildbench-dqlite-tests.lock
flock 9
target=false
for arg in "$@"; do
  [ "${arg##*/}" = integration-test ] && target=true
done
if [ "$target" = true ]; then
  helper=/tmp/buildbench-dqlite-aio-fill
  gcc -O2 -o "$helper" /usr/src/packages/SOURCES/buildbench-dqlite-aio-fill.c || {
    echo "[buildbench-dqlite] unable to compile aio helper" >&2
    exit 1
  }
  triggered=0
  target_rc=1
  attempt=0
  while [ "$attempt" -lt __ATTEMPTS__ ]; do
    attempt=$((attempt + 1))
    echo "[buildbench-dqlite] aio exhaustion window $attempt/__ATTEMPTS__"
    "$helper" &
    fill_pid=$!
    limit=$(cat /proc/sys/fs/aio-max-nr)
    ticks=0
    while [ "$ticks" -lt 500 ]; do
      used=$(cat /proc/sys/fs/aio-nr)
      [ "$used" -ge "$limit" ] && break
      sleep 0.01
      ticks=$((ticks + 1))
    done
    used=$(cat /proc/sys/fs/aio-nr)
    echo "[buildbench-dqlite] aio slots occupied: $used/$limit"
    timeout --kill-after=5 __TARGET_TIMEOUT__ "$@" --seed __SEED__ --param num_records 993 --param disk_mode 0 cluster/restart
    raw_rc=$?
    kill "$fill_pid" 2>/dev/null
    wait "$fill_pid" 2>/dev/null
    echo "[buildbench-dqlite] targeted exit $raw_rc; aio slots after release: $(cat /proc/sys/fs/aio-nr)/$limit"
    if [ "$raw_rc" -ne 0 ] && [ "$raw_rc" -ne 124 ] && [ "$raw_rc" -ne 137 ]; then
      triggered=1
      target_rc=$raw_rc
      break
    fi
  done
  if [ "$triggered" -eq 0 ]; then
    echo "[buildbench-dqlite] aio window did not reproduce the assertion"
  fi
  echo "[buildbench-dqlite] running full recorded suite"
  timeout --kill-after=5 __FULL_TIMEOUT__ "$@" --seed __SEED__
  full_rc=$?
  echo "[buildbench-dqlite] full suite exit $full_rc"
  if [ "$triggered" -eq 1 ]; then
    exit "$target_rc"
  fi
  exit "$full_rc"
fi
exec "$@"
"""
    compiler.write_text(
        compiler_template.replace("__ATTEMPTS__", str(DQLITE_AIO_TARGET_ATTEMPTS))
        .replace("__TARGET_TIMEOUT__", str(DQLITE_TARGET_TIMEOUT_SECONDS))
        .replace("__FULL_TIMEOUT__", str(DQLITE_FULL_SUITE_TIMEOUT_SECONDS))
        .replace("__SEED__", str(DQLITE_RECORDED_SEED)),
        encoding="utf-8",
    )
    compiler.chmod(0o755)
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(
        "#!/bin/sh\nset -eu\n"
        "# dpkg-buildpackage invokes make by its absolute path. Replace that\n"
        "# executable inside the disposable build image so Automake receives\n"
        "# LOG_COMPILER as a make command-line variable.\n"
        "if [ ! -e /usr/bin/make.buildbench-real ]; then\n"
        "  mv /usr/bin/make /usr/bin/make.buildbench-real\n"
        "  cat > /usr/bin/make <<'BUILDBENCH_MAKE'\n"
        "#!/bin/sh\n"
        "# debhelper's exists_make_target merges make's stderr into stdout\n"
        "# while probing targets. Keep dry-run probes silent or every target\n"
        "# appears to exist and dh_auto_test chooses `test` over `check`.\n"
        "dry_run=0\n"
        "for arg in \"$@\"; do\n"
        "  case \"$arg\" in\n"
        "    -n|--just-print|--dry-run|--recon) dry_run=1 ;;\n"
        "  esac\n"
        "done\n"
        "if [ \"$dry_run\" -eq 0 ]; then\n"
        "  echo \"[buildbench-dqlite] make invoked: $*\" >&2\n"
        "fi\n"
        "exec /usr/bin/make.buildbench-real "
        "LOG_COMPILER=/usr/src/packages/SOURCES/buildbench-dqlite-log-compiler "
        "\"$@\"\n"
        "BUILDBENCH_MAKE\n"
        "  chmod 0755 /usr/bin/make\n"
        "fi\n"
        "exec " + command + "\n",
        encoding="utf-8",
    )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def qtorganizer_eds_command(runtime, command):
    """Repeat only the failing EDS test function through the original CTest path."""
    interposer = runtime / "input/buildbench-qtorganizer-view-start.c"
    interposer.write_text(
        "#define _GNU_SOURCE\n"
        "#include <dlfcn.h>\n"
        "#include <stdlib.h>\n"
        "#include <string.h>\n"
        "#include <unistd.h>\n"
        "\n"
        "typedef struct _GThread GThread;\n"
        "typedef void *(*GThreadFunc)(void *);\n"
        "typedef GThread *(*NewThreadFunc)(const char *, GThreadFunc, void *);\n"
        "\n"
        "struct delayed_start {\n"
        "    GThreadFunc func;\n"
        "    void *data;\n"
        "    unsigned int delay_ms;\n"
        "};\n"
        "\n"
        "static void *delayed_thread(void *opaque) {\n"
        "    struct delayed_start *start = opaque;\n"
        "    GThreadFunc func = start->func;\n"
        "    void *data = start->data;\n"
        "    usleep(start->delay_ms * 1000);\n"
        "    free(start);\n"
        "    return func(data);\n"
        "}\n"
        "\n"
        "GThread *g_thread_new(const char *name, GThreadFunc func, void *data) {\n"
        "    static NewThreadFunc real_new;\n"
        "    Dl_info caller;\n"
        "    const char *delay = getenv(\"BUILDBENCH_QTED_DELAY_START_MS\");\n"
        "    if (!real_new)\n"
        "        real_new = (NewThreadFunc)dlsym(RTLD_NEXT, \"g_thread_new\");\n"
        "    if (delay && *delay && dladdr(__builtin_return_address(0), &caller) &&\n"
        "        caller.dli_fname && strstr(caller.dli_fname, \"libedata-cal\") &&\n"
        "        func && data) {\n"
        "        struct delayed_start *start = malloc(sizeof(*start));\n"
        "        if (start) {\n"
        "            start->func = func;\n"
        "            start->data = data;\n"
        "            start->delay_ms = (unsigned int)strtoul(delay, NULL, 10);\n"
        "            return real_new(name, delayed_thread, start);\n"
        "        }\n"
        "    }\n"
        "    return real_new(name, func, data);\n"
        "}\n",
        encoding="utf-8",
    )
    retry = runtime / "input/buildbench-qtorganizer-retry"
    retry.write_text(
        "#!/bin/sh\nset -u\n"
        "build=\n"
        "for candidate in /usr/src/packages/BUILD/obj-*; do\n"
        "  if [ -f \"$candidate/CTestTestfile.cmake\" ]; then build=$candidate; break; fi\n"
        "done\n"
        "[ -n \"$build\" ] || { echo '[buildbench-qtorganizer] CTest build directory missing'; exit 2; }\n"
        "testfile=\"$build/tests/unittest/CTestTestfile.cmake\"\n"
        "binary=\"$build/tests/unittest/recurrence-test\"\n"
        "[ -f \"$testfile\" ] && [ -x \"$binary\" ] || exit 2\n"
        "wrapper=$(mktemp /tmp/buildbench-qtorganizer-target.XXXXXXXX)\n"
        "backup=\"$wrapper.ctest\"\n"
        "cc -shared -fPIC -O2 -Wall -Werror "
        "-o /tmp/buildbench-qtorganizer-view-start.so "
        "/usr/src/packages/SOURCES/buildbench-qtorganizer-view-start.c -ldl || exit 2\n"
        "cp \"$testfile\" \"$backup\"\n"
        "restore() {\n"
        "  cp \"$backup\" \"$testfile\"\n"
        "  rm -f \"$wrapper\" \"$backup\" /tmp/buildbench-qtorganizer-view-start.so\n"
        "}\n"
        "trap restore 0\n"
        "trap 'exit 1' 1 2 15\n"
        "cat >\"$wrapper\" <<EOF\n"
        "#!/bin/sh\n"
        "exec \"$binary\" testCreateDailyEvent \"\\$@\"\n"
        "EOF\n"
        "chmod 755 \"$wrapper\"\n"
        "sed -i \"s|$binary|$wrapper|g\" \"$testfile\"\n"
        "cd \"$build\" || exit 2\n"
        "n=0\n"
        f"while [ \"$n\" -lt {QTORGANIZER_TARGET_REPEATS} ]; do\n"
        "  n=$((n + 1))\n"
        "  log=$(mktemp /tmp/buildbench-qtorganizer.XXXXXXXX)\n"
        "  echo \"[buildbench-qtorganizer] targeted recurrence-test repeat "
        f"$n/{QTORGANIZER_TARGET_REPEATS}\"\n"
        f"  BUILDBENCH_QTED_DELAY_START_MS={QTORGANIZER_VIEW_START_DELAY_MS} "
        "LD_PRELOAD=/tmp/buildbench-qtorganizer-view-start.so "
        "/usr/bin/ctest --force-new-ctest-process --verbose -j1 "
        "-R '^recurrence-test$' --output-on-failure >\"$log\" 2>&1\n"
        "  status=$?\n"
        "  if [ \"$status\" -ne 0 ]; then\n"
        "    cat \"$log\"\n"
        "    rm -f \"$log\"\n"
        "    exit \"$status\"\n"
        "  fi\n"
        "  rm -f \"$log\"\n"
        "done\n"
        "exit 0\n",
        encoding="utf-8",
    )
    retry.chmod(0o755)
    return unprivileged_build_command(
        runtime,
        command + " && /usr/src/packages/SOURCES/buildbench-qtorganizer-retry",
    )


def mlmmj_command(runtime, command):
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "chown --reference=/usr/src/packages/BUILD /usr/src/packages\n"
            "exec runuser --user=abuild -- env HOME=/sbuild-nonexistent LANG=C.UTF-8 "
            "LC_ALL=C.UTF-8 V=1 TERM=unknown " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def glib_meson_command(runtime, command, reference):
    """Replay the single Meson suite's allocator and GLib seeds on both CPUs."""
    log = reference.read_bytes()
    seeds = re.findall(rb"^# random seed: (R02S[0-9a-f]{32})\r?$", log, re.M)
    values = re.findall(rb"^command:\s+[^\r\n]*?\bMALLOC_PERTURB_=(\d+) [^\r\n]*/tests/test-govirt\r?$", log, re.M)
    if len(seeds) != 1 or len(values) != 1 or not 1 <= int(values[0]) <= 255:
        raise ValueError("Expected one recorded GLib seed and test-govirt allocator value")
    seed, perturb = seeds[0].decode("ascii"), int(values[0])
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(
        "#!/bin/sh\nset -eu\ntools=$(mktemp -d /tmp/buildbench-meson.XXXXXXXX)\n"
        "cat >\"$tools/meson\" <<'EOF'\n#!/bin/sh\n"
        'if [ "${1:-}" = test ]; then\n'
        f'  export MALLOC_PERTURB_={perturb}\n'
        f'  echo "[buildbench-meson] GLib seed {seed} perturb $MALLOC_PERTURB_"\n'
        f'  exec /usr/bin/meson "$@" --test-args=--seed={seed}\n'
        'fi\nexec /usr/bin/meson "$@"\nEOF\nchmod 755 "$tools/meson"\n'
        'exec env PATH="$tools:$PATH" ' + command + "\n", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime", {"glib_seed": seed, "MALLOC_PERTURB_": perturb}


def libgovirt_command(runtime, command):
    """Recreate the recorded listener/client scheduling race without editing the source."""
    interposer = runtime / "input/buildbench-libgovirt-race.c"
    interposer.write_text(
        """#define _GNU_SOURCE
#include <dlfcn.h>
#include <unistd.h>

typedef int (*listen_local_fn)(void *, unsigned int, unsigned int, void **);

int soup_server_listen_local(void *server, unsigned int port,
                             unsigned int options, void **error)
{
    static listen_local_fn real_listen;
    static unsigned int call_count;
    unsigned int current = __sync_add_and_fetch(&call_count, 1);

    if (!real_listen)
        real_listen = (listen_local_fn)dlsym(RTLD_NEXT, "soup_server_listen_local");
    /* test-http owns call 1; the official failure is test-list-vms, call 2. */
    if (current == 2)
        usleep(100000);
    return real_listen(server, port, options, error);
}
""",
        encoding="utf-8",
    )
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "cc -shared -fPIC -O2 -Wall -Werror "
            "-o /tmp/buildbench-libgovirt-race.so "
            "/usr/src/packages/SOURCES/buildbench-libgovirt-race.c -ldl\n"
            "exec env LD_PRELOAD=/tmp/buildbench-libgovirt-race.so " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def qtcontacts_command(runtime, command):
    """Trace QContactManager::fromUri calls; optionally stall one without editing the source."""
    interposer = runtime / "input/buildbench-qtcontacts-race.cpp"
    interposer.write_text(
        """#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <unistd.h>

using from_uri_fn = void *(*)(const void *, void *);
extern "C" void *buildbench_from_uri(const void *, void *)
    __asm__("_ZN10QtContacts15QContactManager7fromUriERK7QStringP7QObject");

extern "C" void *buildbench_from_uri(const void *uri, void *parent)
{
    static from_uri_fn real_from_uri;
    static unsigned int call_count;
    if (!real_from_uri)
        real_from_uri = reinterpret_cast<from_uri_fn>(
            dlsym(RTLD_NEXT, "_ZN10QtContacts15QContactManager7fromUriERK7QStringP7QObject"));
    if (!real_from_uri)
        _exit(127);
    unsigned int current = __sync_add_and_fetch(&call_count, 1);
    if (current == BUILDBENCH_DELAY_CALL)
        sleep(310);
    void *result = real_from_uri(uri, parent);
    std::fprintf(stderr, "[buildbench-qtcontacts] fromUri call %u complete\\n", current);
    std::fflush(stderr);
    return result;
}
""".replace("BUILDBENCH_DELAY_CALL", str(QTCONTACTS_DELAY_CALL)),
        encoding="utf-8",
    )
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "c++ -shared -fPIC -O2 -Wall -Werror "
            "-o /tmp/buildbench-qtcontacts-race.so "
            "/usr/src/packages/SOURCES/buildbench-qtcontacts-race.cpp -ldl\n"
            "exec env LD_PRELOAD=/tmp/buildbench-qtcontacts-race.so " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def qtpim_command(runtime, command):
    """Recreate the recorded QObject mutex-pool collision with deterministic addresses."""
    interposer = runtime / "input/buildbench-qtpim-align.cpp"
    interposer.write_text(
        r"""#include <cstdint>
#include <cstdio>
#include <cstring>
#include <dlfcn.h>
#include <unistd.h>

static unsigned int bucket(const void *pointer)
{
    return (static_cast<unsigned int>(reinterpret_cast<uintptr_t>(pointer)) >> 3) % 131;
}

using from_uri_fn = void *(*)(const void *, void *);
extern "C" void *buildbench_from_uri(const void *, void *)
    __asm__("_ZN10QtContacts15QContactManager7fromUriERK7QStringP7QObject");

static from_uri_fn real_from_uri;
static unsigned int call_count;

static bool is_target_process()
{
    char path[512];
    ssize_t length = readlink("/proc/self/exe", path, sizeof(path) - 1);
    if (length <= 0)
        return false;
    path[length] = '\0';
    const char *base = std::strrchr(path, '/');
    base = base ? base + 1 : path;
    return std::strcmp(base, "qcontactmanager") == 0;
}

extern "C" void *buildbench_from_uri(const void *uri, void *parent)
{
    if (!real_from_uri) {
        real_from_uri = reinterpret_cast<from_uri_fn>(
            dlsym(RTLD_NEXT, "_ZN10QtContacts15QContactManager7fromUriERK7QStringP7QObject"));
        if (!real_from_uri)
            _exit(127);
    }

    unsigned int call = __sync_add_and_fetch(&call_count, 1);
    if (call != 15 || !is_target_process())
        return real_from_uri(uri, parent);

    /*
     * Qt5's QObject signal-slot mutex pool has 131 buckets. The first
     * QSignalSpy receiver in signalEmission(mgr='memory') is 78 buckets from
     * this hook frame. Keep constructing the real manager until its bucket
     * equals that receiver's bucket, exposing Qt's historical self-deadlock.
     */
    const void *frame = __builtin_frame_address(0);
    unsigned int target = (bucket(frame) + 78) % 131;
    for (unsigned int attempt = 1; attempt <= 2048; ++attempt) {
        void *manager = real_from_uri(uri, parent);
        if (bucket(manager) == target) {
            std::fprintf(stderr,
                         "[buildbench-qtpim] signalEmission fromUri #%u frame_bucket=%u "
                         "target_bucket=%u attempt=%u manager_bucket=%u\n",
                         call, bucket(frame), target, attempt, bucket(manager));
            std::fflush(stderr);
            return manager;
        }
    }

    std::fprintf(stderr, "[buildbench-qtpim] failed to align manager bucket\n");
    std::fflush(stderr);
    _exit(86);
}
""",
        encoding="utf-8",
    )
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "c++ -shared -fPIC -O2 -Wall -Werror "
            "-o /tmp/buildbench-qtpim-align.so "
            "/usr/src/packages/SOURCES/buildbench-qtpim-align.cpp -ldl\n"
            "exec env LD_PRELOAD=/tmp/buildbench-qtpim-align.so "
            "/usr/bin/setarch x86_64 -R " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def fenics_fakeroot_semaphore_command(runtime, command, *, before_su=""):
    """Make fakeroot fail in semaphore_up, as recorded, without editing the package."""
    source = runtime / "input/buildbench-fakeroot-make.c"
    source.write_text(
        r"""#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ipc.h>
#include <sys/msg.h>
#include <sys/sem.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

static int fakeroot_msg_queue_id = -1;
static int use_fakeroot_msg_queue_id;

/*
 * libfakeroot's semaphore lookup is interposable from the main executable.
 * Returning an existing message-queue id for that one lookup makes the
 * following real semop fail with EINVAL, matching the historical SysV
 * namespaces collision. The fakeroot client exits after its first failed
 * semaphore_up operation, so its matching semaphore_down cannot add semop(2).
 */
int semget(key_t key, int nsems, int semflg)
{
    if (use_fakeroot_msg_queue_id)
        return fakeroot_msg_queue_id;
    return (int)syscall(SYS_semget, key, nsems, semflg);
}

static int recorded_rules_invocation(int argc, char **argv)
{
    int rules = 0;
    int binary = 0;
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "binary") == 0)
            binary = 1;
        if (strcmp(argv[i], "-f") == 0 && i + 1 < argc &&
            strcmp(argv[i + 1], "debian/rules") == 0)
            rules = 1;
    }
    return rules && binary;
}

int main(int argc, char **argv)
{
    static const char *real_make = "/usr/bin/make.buildbench-real";
    if (!recorded_rules_invocation(argc, argv)) {
        execv(real_make, argv);
        return 127;
    }

    pid_t child = fork();
    if (child < 0)
        return 125;
    if (child == 0) {
        execv(real_make, argv);
        _exit(127);
    }

    int status = 0;
    while (waitpid(child, &status, 0) < 0) {
        if (errno != EINTR) {
            _exit(125);
        }
    }
    if (WIFEXITED(status) && WEXITSTATUS(status) == 0)
        _exit(0);

    /*
     * Create the colliding SysV message queue in the parent so it can always
     * be removed. The helper is the only client that maps libfakeroot's next
     * semaphore lookup to that id. Its first wrapped operation makes the real
     * semop(1) return EINVAL; the parent still returns make's recorded status.
     */
    fakeroot_msg_queue_id =
        (int)syscall(SYS_msgget, IPC_PRIVATE, IPC_CREAT | 0600);
    if (fakeroot_msg_queue_id >= 0) {
        pid_t probe = fork();
        if (probe == 0) {
            use_fakeroot_msg_queue_id = 1;
            struct stat info;
            (void)stat("/usr/bin/make", &info);
            _exit(86);
        }
        if (probe > 0) {
            while (waitpid(probe, NULL, 0) < 0 && errno == EINTR)
                ;
        }
        (void)syscall(SYS_msgctl, fakeroot_msg_queue_id, IPC_RMID, NULL);
    }
    if (WIFSIGNALED(status))
        _exit(128 + WTERMSIG(status));
    _exit(WIFEXITED(status) ? WEXITSTATUS(status) : 125);
}
""",
        encoding="utf-8",
    )
    doxygen = runtime / "input/buildbench-doxygen"
    doxygen.write_text(
        r"""#!/bin/sh
set -eu
if [ "$#" -ne 0 ] || [ ! -f Doxyfile ]; then
    exec /usr/bin/doxygen.buildbench-real "$@"
fi
cfg=".buildbench-Doxyfile.$$"
trap 'rm -f "$cfg"' EXIT HUP INT TERM
cat Doxyfile >"$cfg"
printf '\nDOT_NUM_THREADS = 1\n' >>"$cfg"
/usr/bin/doxygen.buildbench-real "$cfg"
""",
        encoding="utf-8",
    )
    doxygen.chmod(0o755)
    before_su += (
        "cc -O2 -Wall -Werror "
        "/usr/src/packages/SOURCES/buildbench-fakeroot-make.c "
        "-o /usr/bin/make.buildbench-new\n"
        "mv /usr/bin/make /usr/bin/make.buildbench-real\n"
        "mv /usr/bin/make.buildbench-new /usr/bin/make\n"
        "mv /usr/bin/doxygen /usr/bin/doxygen.buildbench-real\n"
        "cp /usr/src/packages/SOURCES/buildbench-doxygen /usr/bin/doxygen\n"
        "chmod 755 /usr/bin/doxygen\n"
    )
    return unprivileged_build_command(runtime, command, before_su=before_su)


def grub2_signed_command(case_dir, runtime, command):
    source_assets = case_dir / "runtime-assets/grub2-signed"
    if not (source_assets / "SHA256SUMS").is_file():
        raise ValueError("Frozen focal GRUB UEFI signature assets are missing")
    # OBS stages regular files from input into the package source directory.
    with tarfile.open(runtime / "input/buildbench-grub2-uefi.tar.gz", "x:gz") as archive:
        for asset in sorted(source_assets.rglob("*")):
            if asset.is_file():
                archive.add(asset, arcname=asset.relative_to(source_assets).as_posix())
    download_helper = runtime / "input/buildbench-grub2-download"
    shutil.copyfile(Path(__file__).resolve().parent / "download_frozen_grub_signatures.sh",
                    download_helper)
    download_helper.chmod(0o755)
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "cp /usr/src/packages/SOURCES/buildbench-grub2-download "
            "/usr/src/packages/BUILD/download-signed\n"
            "chmod 755 /usr/src/packages/BUILD/download-signed\n"
            "exec " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def lua_luv_command(runtime, command):
    """Give the recorded thread-priority lifecycle race a fixed scheduling window."""
    interposer = runtime / "input/buildbench-lua-luv-race.c"
    interposer.write_text(
        """#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <unistd.h>

typedef int (*setpriority_fn)(pthread_t, int);

int uv_thread_setpriority(pthread_t thread, int priority)
{
    static setpriority_fn real_setpriority;
    static void *libuv;
    if (!libuv)
        libuv = dlopen("libuv.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!real_setpriority && libuv)
        real_setpriority = (setpriority_fn)dlsym(libuv, "uv_thread_setpriority");
    if (!real_setpriority)
        _exit(127);
    fprintf(stderr, "[buildbench-lua-luv] priority handoff delayed by 100ms\\n");
    fflush(stderr);
    usleep(100000);
    return real_setpriority(thread, priority);
}
""",
        encoding="utf-8",
    )
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "cc -shared -fPIC -O2 -Wall -Werror "
            "-o /tmp/buildbench-lua-luv-race.so "
            "/usr/src/packages/SOURCES/buildbench-lua-luv-race.c -ldl -pthread\n"
            "exec env LD_PRELOAD=/tmp/buildbench-lua-luv-race.so " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def go_test_command(runtime, command):
    """Run recorded Go test binaries under the pinned x86 CPU emulator in chroot."""
    emulator = runtime / "input/buildbench-qemu-x86_64"
    if not emulator.is_file():
        raise ValueError("Recorded Go test emulator missing from disposable input")
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "cp /usr/src/packages/SOURCES/buildbench-qemu-x86_64 /tmp/buildbench-qemu-x86_64\n"
            "chmod 755 /tmp/buildbench-qemu-x86_64\n"
            "cat > /tmp/buildbench-go-test <<'EOF'\n"
            "#!/bin/sh\n"
            "exec /tmp/buildbench-qemu-x86_64 -cpu max,-fma,-bmi2 \"$@\"\n"
            "EOF\n"
            "chmod 755 /tmp/buildbench-go-test\n"
            "exec env GOFLAGS=-exec=/tmp/buildbench-go-test " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def biopython_blast_command(runtime, command):
    """Run the three recorded BLAST tools with a CPU lacking newer x86 flags."""
    emulator = runtime / "input/buildbench-qemu-x86_64"
    if not emulator.is_file():
        raise ValueError("BLAST CPU emulator missing from disposable input")
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "cp /usr/src/packages/SOURCES/buildbench-qemu-x86_64 /tmp/buildbench-qemu-x86_64\n"
            "chmod 755 /tmp/buildbench-qemu-x86_64\n"
            "for tool in blastn blastp tblastn; do\n"
            "  mv \"/usr/bin/$tool\" \"/usr/bin/$tool.buildbench-real\"\n"
            "  cat > \"/usr/bin/$tool\" <<EOF\n"
            "#!/bin/sh\n"
            "exec /tmp/buildbench-qemu-x86_64 -cpu qemu64 /usr/bin/$tool.buildbench-real \"\\$@\"\n"
            "EOF\n"
            "  chmod 755 \"/usr/bin/$tool\"\n"
            "done\n"
            "exec " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def meson_seed_command(
    runtime, command, *, seed, stack_kib=None, nonroot=False,
    targeted_repeats=0, target=None, malloc_perturb=None,
    full_suite_repeats=0, slowdown_factor=None,
):
    """Seed only Meson test, leaving the package and its own random generators alone."""
    # The seed is experimental. Exporting 159 to dpkg affects every process,
    # and Meson then skips both per-test randomization and command attribution.
    helper = runtime / "input/buildbench-runtime"
    if targeted_repeats and (not target or malloc_perturb is None):
        raise ValueError("targeted Meson repetition requires target and allocator perturbation")
    if full_suite_repeats and (target or slowdown_factor is None):
        raise ValueError("full Meson repetition requires no target and an animation slowdown")
    driver = runtime / "input/buildbench-meson.py"
    driver_source = r"""
import json, os, random, runpy, subprocess, sys
target = __TARGET__
targeted_repeats = __TARGETED_REPEATS__
full_suite_repeats = __FULL_SUITE_REPEATS__
malloc_perturb = __MALLOC_PERTURB__
slowdown_factor = __SLOWDOWN_FACTOR__
run_once = os.environ.pop("_BUILDBENCH_MESON_RUN_ONCE", "") == "1"
sys.argv[0] = "/usr/bin/meson"
random.seed(__SEED__)
exit_code = 0
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit as exc:
    exit_code = exc.code
finally:
    # Meson normally only prints these values on failure. Audit passing
    # runs too, without copying the inherited environment into the log.
    try:
        with open("meson-logs/testlog.json") as fh:
            for row in map(json.loads, fh):
                name = row["name"]
                if name.endswith((" / basic", " / closeWithActiveWindows", "zimcheck-test")):
                    value = row["env"].get("MALLOC_PERTURB_")
                    print("[buildbench-meson]", name, "uid", os.getuid(), "perturb", value)
    except (OSError, KeyError, ValueError, TypeError):
        print("[buildbench-meson] test environment unavailable")
if exit_code not in (None, 0):
    raise SystemExit(exit_code)
if run_once:
    raise SystemExit(0)
repeat_count = targeted_repeats + full_suite_repeats
for attempt in range(1, repeat_count + 1):
    env = os.environ.copy()
    env["_BUILDBENCH_MESON_RUN_ONCE"] = "1"
    meson_command = [sys.executable, __file__]
    if targeted_repeats:
        env["MALLOC_PERTURB_"] = str(malloc_perturb)
        print("[buildbench-meson] targeted repeat", attempt, "of", targeted_repeats, target)
        meson_command.extend([
            "test", "--no-rebuild", "--timeout-multiplier", "3", target,
        ])
    else:
        env["GNOME_SHELL_SLOWDOWN_FACTOR"] = str(slowdown_factor)
        print("[buildbench-meson] full suite repeat", attempt, "of", full_suite_repeats,
              "slowdown", slowdown_factor)
        # Starting this driver in a fresh process restores the historical seed
        # before the real Meson script draws its MallocPerturb value.
        meson_command.extend(["test", "--no-rebuild", "--timeout-multiplier", "3"])
    completed = subprocess.run(
        meson_command,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if completed.returncode:
        sys.stdout.flush()
        sys.stdout.buffer.write(completed.stdout)
        sys.stdout.buffer.flush()
        raise SystemExit(completed.returncode)
"""
    driver.write_text(
        driver_source
        .replace("__SEED__", str(int(seed)))
        .replace("__TARGET__", json.dumps(target) if target is not None else "None")
        .replace("__TARGETED_REPEATS__", str(int(targeted_repeats)))
        .replace("__FULL_SUITE_REPEATS__", str(int(full_suite_repeats)))
        .replace("__MALLOC_PERTURB__", json.dumps(malloc_perturb) if malloc_perturb is not None else "None")
        .replace("__SLOWDOWN_FACTOR__", json.dumps(slowdown_factor) if slowdown_factor is not None else "None"),
        encoding="utf-8",
    )
    driver.chmod(0o755)
    setup = """tools=$(mktemp -d /tmp/buildbench-meson.XXXXXXXX)
cat >"$tools/meson" <<'EOF'
#!/bin/sh
if [ "${1:-}" = test ]; then
    unset MALLOC_PERTURB_
    exec /usr/bin/python3 /usr/src/packages/SOURCES/buildbench-meson.py "$@"
fi
exec /usr/bin/meson "$@"
EOF
chmod 755 "$tools/meson"
"""
    if stack_kib:
        setup += f"ulimit -S -s {int(stack_kib)}\n"
    setup += 'exec env PATH="$tools:$PATH" ' + command + "\n"
    # Create the private tool directory as the same user that runs Meson.
    body = as_build_user("/bin/sh -ec " + shlex.quote(setup)) if nonroot else setup
    helper.write_text("#!/bin/sh\nset -eu\n" + body, encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def eztrace_schedule(runtime, command):
    """Inject the recorded EPERM at exactly one second-waitall PTRACE_ATTACH."""
    # tracing.c forks a tracer per rank and the tracer calls PTRACE_ATTACH on
    # the process that is about to exec ./waitall. In the recorded second
    # waitall run the LD_PRELOAD wrapper returns -1/EPERM for exactly one
    # attach, so the FUBAR line, the untraced target blocked in the pipe read
    # and the 1500 s CTest alarm all come from unmodified EZTrace code. Only
    # rank 2 receives the injected error; the other ranks attach normally, print
    # "Please run with 4 processes" and exit, exactly as recorded.
    #
    # Every EZTrace MPI test also opens one OTF2 archive directory that all
    # ranks share, although each broken MPI world believes it is rank 0. When
    # the launchers start at the same instant, several processes create that
    # directory concurrently and OTF2 aborts with "Could not create archive
    # trace directory", which never appears in the historical logs. Staggering
    # the EZTrace launchers by one second per rank keeps archive creation and
    # finalisation sequential while leaving each rank's own output unchanged.
    (runtime / "input/buildbench-fork.c").write_text(r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ptrace.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

typedef long (*ptrace_fn)(enum __ptrace_request, ...);

static ptrace_fn real_ptrace;
static char eztrace_run[160];
static int injected_target_eperm;

static const char *executable_base(char *path, size_t size)
{
    ssize_t length = readlink("/proc/self/exe", path, size - 1);
    if (length <= 0)
        return "";
    path[length] = '\0';
    const char *base = strrchr(path, '/');
    return base ? base + 1 : path;
}

static int is_mpich_rank_two(void)
{
    const char *rank = getenv("PMI_RANK");
    return rank && strcmp(rank, "2") == 0;
}

static void stagger_launch(void)
{
    char path[256];
    char buffer[32];
    snprintf(path, sizeof(path), "/tmp/buildbench-eztrace-start-%s", eztrace_run);
    int descriptor = open(path, O_RDWR | O_CREAT, 0600);
    if (descriptor < 0)
        return;
    if (flock(descriptor, LOCK_EX) != 0) {
        close(descriptor);
        return;
    }
    int position = 0;
    ssize_t length = pread(descriptor, buffer, sizeof(buffer) - 1, 0);
    if (length > 0) {
        buffer[length] = '\0';
        position = atoi(buffer);
    }
    snprintf(buffer, sizeof(buffer), "%d", position + 1);
    if (ftruncate(descriptor, 0) == 0)
        (void)pwrite(descriptor, buffer, strlen(buffer), 0);
    (void)flock(descriptor, LOCK_UN);
    close(descriptor);
    if (position > 0)
        sleep((unsigned int)position);
}

long ptrace(enum __ptrace_request request, ...)
{
    va_list args;
    va_start(args, request);
    pid_t pid = va_arg(args, pid_t);
    void *address = va_arg(args, void *);
    void *data = va_arg(args, void *);
    va_end(args);

    if (!real_ptrace)
        real_ptrace = (ptrace_fn)dlsym(RTLD_NEXT, "ptrace");
    if (!real_ptrace)
        _exit(127);
    if (request == PTRACE_ATTACH) {
        const char *target = getenv("BUILDBENCH_EZTRACE_TARGET");
        if (target && strcmp(target, "1") == 0 && is_mpich_rank_two() &&
            !injected_target_eperm) {
            injected_target_eperm = 1;
            errno = EPERM;
            return -1;
        }
    }
    return real_ptrace(request, pid, address, data);
}

__attribute__((constructor))
static void schedule(int argc, char **argv, char **envp) {
    char path[512];
    const char *base = executable_base(path, sizeof(path));
    const char *run = getenv("BUILDBENCH_EZTRACE_RUN");
    if (run)
        snprintf(eztrace_run, sizeof(eztrace_run), "%s", run);
    (void)argc;
    (void)argv;
    (void)envp;
    if (eztrace_run[0] && strcmp(base, "eztrace") == 0)
        stagger_launch();
}
""", encoding="utf-8")
    (runtime / "input/buildbench-mpirun-mpich").write_text(r"""#!/bin/sh
set -eu

run_id="$$-$(date +%s)"
export BUILDBENCH_EZTRACE_RUN="$run_id"
export LD_PRELOAD=/tmp/buildbench-fork.so

is_target=0
last=
for argument in "$@"; do
    case "$argument" in
        */build-mpich/src/eztrace) is_target=1 ;;
    esac
    last=$argument
done

if [ "$is_target" -eq 1 ] && [ "$last" = "./waitall" ]; then
    state=/tmp/buildbench-eztrace-waitalls
    mkdir -p "$state"
    if mkdir "$state/1" 2>/dev/null; then
        :
    elif mkdir "$state/2" 2>/dev/null; then
        export BUILDBENCH_EZTRACE_TARGET=1
        exec /usr/bin/mpirun.mpich "$@"
    fi
fi
exec /usr/bin/mpirun.mpich "$@"
""", encoding="utf-8")
    (runtime / "input/buildbench-mpirun-mpich").chmod(0o755)
    (runtime / "input/buildbench-mpirun-openmpi").write_text(r"""#!/bin/sh
set -eu

run_id="$$-$(date +%s)"
export BUILDBENCH_EZTRACE_RUN="$run_id"
export LD_PRELOAD=/tmp/buildbench-fork.so

is_mpi_test=0
take_ranks=0
ranks=0
last=
for argument in "$@"; do
    if [ "$take_ranks" -eq 1 ]; then
        ranks=$argument
        take_ranks=0
    fi
    case "$argument" in
        */build-openmpi/src/eztrace) is_mpi_test=1 ;;
        -np) take_ranks=1 ;;
    esac
    last=$argument
done

if [ "$is_mpi_test" -eq 1 ] &&
   { [ "$last" = "./waitall" ] || [ "$last" = "./mpi_ping" ]; } &&
   [ "$ranks" -gt 0 ]; then
    attempt=1
    while [ "$attempt" -le 8 ]; do
        output=$(mktemp /tmp/buildbench-eztrace-openmpi.XXXXXX)
        if timeout -k 10 120 /usr/bin/mpirun.openmpi "$@" >"$output" 2>&1; then
            code=0
        else
            code=$?
        fi
        retry=0
        archive_count=$(grep -Fc 'Invalid archive handle!' "$output" || true)
        abort_count=$(grep -Ec 'Abort\([0-9][0-9]*\).*Invalid communicator' "$output" || true)
        split_count=$(grep -Ec ': \[OTF2\].*: \[OTF2\]|!\[OTF2\]|^[0-9]+: (Invalid archive handle!|This is no valid archive handle!)$' "$output" || true)
        if [ "$attempt" -lt 8 ]; then
            if [ "$code" -eq 124 ] || [ "$code" -eq 137 ]; then
                retry=1
            elif [ "$split_count" -ne 0 ]; then
                # OpenMPI can split two rank writes across one tagged line.
                # Keep the attempt only when the real OTF2 diagnostics remain
                # complete lines, otherwise retry the same unmodified test.
                retry=1
            elif grep -Fq 'FUBAR: at ./src/instrumentation/tracing.c:773:' "$output" &&
                 grep -Fq 'Operation not permitted' "$output"; then
                retry=1
            elif [ "$archive_count" -ne "$ranks" ] || [ "$abort_count" -ne "$ranks" ]; then
                retry=1
            elif grep -Fq 'Could not create archive trace directory' "$output"; then
                retry=1
            fi
        fi
        if [ "$retry" -eq 1 ]; then
            rm -f "$output"
            attempt=$((attempt + 1))
            continue
        fi
        cat "$output"
        rm -f "$output"
        exit "$code"
    done
fi
exec /usr/bin/mpirun.openmpi "$@"
""", encoding="utf-8")
    (runtime / "input/buildbench-mpirun-openmpi").chmod(0o755)
    return unprivileged_build_command(
        runtime, "PATH=/tmp/buildbench-eztrace-bin:$PATH " + command,
        before_su="rm -rf /tmp/buildbench-eztrace-waitalls "
                  "/tmp/buildbench-eztrace-ready-* "
                  "/tmp/buildbench-eztrace-start-*\n"
                  "cc -shared -fPIC -Wall -Werror /usr/src/packages/SOURCES/buildbench-fork.c "
                  "-o /tmp/buildbench-fork.so -ldl\n"
                  "install -d -m 0755 /tmp/buildbench-eztrace-bin\n"
                  "install -m 0755 /usr/src/packages/SOURCES/buildbench-mpirun-mpich "
                  "/tmp/buildbench-eztrace-bin/mpirun.mpich\n"
                  "install -m 0755 /usr/src/packages/SOURCES/buildbench-mpirun-openmpi "
                  "/tmp/buildbench-eztrace-bin/mpirun.openmpi\n",
    )


def msolve_test_order_command(runtime, command):
    """Keep the slow eco11 and chgvar tests concurrent with the short tests."""
    # Keep time moving: changing time() itself could break timeout logic.
    # Leave explicit, non-clock seeds (including a repair's) alone.
    seed_source = runtime / "input/buildbench-msolve-seed.c"
    seed_source.write_text("""#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

void srand(unsigned int seed) {
    void (*original)(unsigned int) = dlsym(RTLD_NEXT, "srand");
    if (strcmp(program_invocation_short_name, "msolve") == 0) {
        unsigned int now = (unsigned int)time(NULL);
        if (seed == now || seed == now - 1)
            seed = __CHGVAR_SEED__U;
    }
    original(seed);
}
""".replace("__CHGVAR_SEED__", str(MSOLVE_CHGVAR_SEED)), encoding="utf-8")
    # Automake passes the selected TEST_LOGS to the test-suite.log submake.
    # Order-only prerequisites must never add tests omitted by a repair.
    rules = runtime / "input/buildbench-msolve.mk"
    rules.write_text("""ifneq ($(filter test/diff/diff_reals_dim0-chgvar.sh.log,$(TEST_LOGS)),)
test/diff/diff_reals_dim0-chgvar.sh.log: private export LD_PRELOAD := /tmp/buildbench-msolve-seed.so $(LD_PRELOAD)
endif
ifneq ($(filter test/diff/diff_nf_31.sh.log,$(TEST_LOGS)),)
$(info [buildbench-msolve] ordering short tests in the parallel suite)
test/diff/diff_nf_31.sh.log: | $(filter %/diff_input-overflow-16.sh.log %/diff_nf_8.sh.log %/diff_nf_16.sh.log %/diff_nonradical_shape-qq.sh.log,$(TEST_LOGS))
test/diff/diff_nf_lm_bug.sh.log: | test/diff/diff_nf_31.sh.log
endif
""", encoding="utf-8")
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(
        "#!/bin/sh\nset -eu\n"
        "gcc -shared -fPIC -O2 /usr/src/packages/SOURCES/buildbench-msolve-seed.c "
        "-o /tmp/buildbench-msolve-seed.so -ldl\n"
        "export MAKEFILES=/usr/src/packages/SOURCES/buildbench-msolve.mk\n"
        "exec " + command + "\n",
        encoding="utf-8",
    )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def join_scheduler_probe(runtime, command, *, sweep=False):
    """Run the full suite once, then repeat only the original Go race test."""
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(r"""#!/bin/sh
set -eu
tools=$(mktemp -d /tmp/buildbench-irc.XXXXXXXX)
cat >"$tools/exec" <<'EOF'
#!/bin/sh
set -eu
"$@"
case "$1" in
    */alertmanager-irc-relay.test)
        count=""" + ("2048" if sweep else "8192") + r"""
        for n in """ + ("1 2 4 8" if sweep else "2") + r"""; do
            echo "[buildbench-irc] GOMAXPROCS=$n count=$count"
            GOMAXPROCS=$n "$@" -test.run='^TestSendAlertDisconnected$' -test.count="$count"
        done
        ;;
esac
EOF
chmod 755 "$tools/exec"
exec env GOFLAGS="-exec=$tools/exec" """ + command + "\n", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def v2ray_startup_command(runtime, command):
    """Schedule the service and sender separately; preserve sockets and retry timers."""
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(r"""#!/bin/sh
set -eu
tools=$(mktemp -d /tmp/buildbench-go.XXXXXXXX)
cc -shared -fPIC -O2 -Wall -Werror -o "$tools/startup.so" -x c - <<'EOF'
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

__attribute__((constructor)) static void cold_start(void) {
    char exe[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n < 0) return;
    exe[n] = 0;
    const char *base = strrchr(exe, '/');
    const char *marker = getenv("BB_COLD_START");
    if (base && !strcmp(base, "/v2ray.test") && marker && unlink(marker) == 0)
        usleep(4250000);
}
EOF
cat >"$tools/exec" <<'EOF'
#!/usr/bin/perl
use strict;
use warnings;
use FindBin;
if ($ARGV[0] !~ m{/scenarios\.test$}) { exec @ARGV or die $! }
my $marker = "$FindBin::Bin/first-$$";
$ENV{BB_COLD_START} = $marker;
$ENV{LD_PRELOAD} = "$FindBin::Bin/startup.so";
my $pid = open(my $test, "-|", @ARGV) or die $!;
my $sender_pending = 0;
$| = 1;
while (<$test>) {
    if (/^=== RUN\s+(\S+)/) {
        my $name = $1;
        $sender_pending = $name eq "TestCommanderStats";
        unlink $marker;
        if ($name eq "TestCommanderStats" || $name eq "TestDialV2Ray") {
            open(my $first, ">", $marker) or die $!;
            close $first;
        }
    }
    # Deschedule only the load generator after accept. The separate proxy
    # processes keep running. If they become ready the write can still succeed.
    if ($sender_pending && m{proxy/dokodemo: processing connection from: 127\.0\.0\.1:}) {
        $sender_pending = 0;
        if (kill 'STOP', $pid) {
            select(undef, undef, undef, 2.75);
            kill 'CONT', $pid;
        }
    }
    print;
}
close $test;
my $status = $?;
unlink $marker;
exit(($status & 127) ? 128 + ($status & 127) : $status >> 8);
EOF
chmod 755 "$tools/exec"
exec env GOFLAGS="-exec=$tools/exec" """ + command + "\n", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def pyppmd_command(runtime, command):
    """Run the original pytest suite with a repeatable Hypothesis stream."""
    # Pytest flushes progress dots without a newline. OBS's line reader
    # would otherwise withhold the last partial line until process exit.
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(r"""#!/usr/bin/python3
import os, select, subprocess, sys

os.environ["PYTEST_ADDOPTS"] = "--hypothesis-seed=136"
command = """ + repr(shlex.split(command)) + r"""
child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
partial = False
while True:
    if partial and not select.select([child.stdout], [], [], 5)[0]:
        sys.stdout.buffer.write(b"\n")
        sys.stdout.buffer.flush()
        partial = False
    data = os.read(child.stdout.fileno(), 65536)
    if not data:
        break
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    partial = not data.endswith(b"\n")
code = child.wait()
sys.exit(code if code >= 0 else 128 - code)
""", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def pyinstrument_command(runtime, command):
    """Schedule a single preemption during profiler installation in the disposable chroot."""
    # stat_profile.c sets last_invocation before PyEval_SetProfile. A deschedule
    # here lets the real 1 ms sampling interval elapse before subscriber two
    # registers. Neither the profiler clock nor any sample result is replaced.
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(r"""#!/bin/sh
set -eu
site=$(python3.14 -c 'import site; print(next(p for p in site.getsitepackages() if p.startswith("/usr/local/") and "3.14" in p))')
mkdir -p "$site"
cat >"$site/_buildbench_schedule.py" <<'EOF'
import os
import sys
import time


def schedule(event, args):
    global pending
    if pending and event == "sys.setprofile" and os.getenv("PYTEST_CURRENT_TEST", "").endswith(
        "test_stack_sampler.py::test_multiple_contexts (call)"
    ):
        pending = False
        time.sleep(0.002)


pending = True
if "pytest" in sys.orig_argv:
    sys.addaudithook(schedule)
EOF
echo 'import _buildbench_schedule' >"$site/_buildbench_schedule.pth"
exec """ + command + "\n", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def jellyfish_command(runtime, command):
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(r"""#!/bin/sh
set -eu
tools=$(mktemp -d /tmp/buildbench-jellyfish.XXXXXXXX)
cat >"$tools/BuildBenchSeed.pm" <<'EOF'
package BuildBenchSeed;
INIT {
    if ($0 =~ m{(?:^|/)test_hash_counter\.t$}) {
        srand(87);
    }
}
1;
EOF
export PERL5OPT="-I$tools -MBuildBenchSeed"
exec """ + command + "\n", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def dnscap_command(runtime, command):
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(r"""#!/bin/sh
set -eu
tools=$(mktemp -d /tmp/buildbench-ln.XXXXXXXX)
cc -shared -fPIC -O2 -Wall -Werror -o "$tools/order.so" -x c - -ldl <<'EOF'
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>

static void wait_for_peer(const char *dest) {
    int saved = errno;
    if (strcmp(dest, "dns.pcap-dist") == 0) {
        int ready = open(getenv("BB_READY"), O_CREAT | O_WRONLY, 0600);
        if (ready >= 0) close(ready);
        for (int tick = 0; tick < 1000 && faccessat(AT_FDCWD, dest, F_OK, AT_SYMLINK_NOFOLLOW); ++tick)
            usleep(1000);
    }
    errno = saved;
}

int symlink(const char *src, const char *dest) {
    int (*original)(const char *, const char *) = dlsym(RTLD_NEXT, "symlink");
    wait_for_peer(dest);
    return original(src, dest);
}

int symlinkat(const char *src, int fd, const char *dest) {
    int (*original)(const char *, int, const char *) = dlsym(RTLD_NEXT, "symlinkat");
    wait_for_peer(dest);
    return original(src, fd, dest);
}
EOF
cat >"$tools/ln" <<'EOF'
#!/bin/sh
set -eu
case "$PWD/${3:-}" in
  */plugins/anonmask/dns.pcap-dist)
    tools=${0%/*}
    parent=$(tr '\000' '\n' <"/proc/$PPID/cmdline" 2>/dev/null || true)
    case "$parent" in
      *test1.sh*)
        for tick in $(seq 1 200); do
          if [ -f "$tools/ready" ]; then break; fi
          sleep 0.01
        done ;;
      *test3.sh*)
        export BB_READY="$tools/ready" LD_PRELOAD="$tools/order.so" ;;
    esac ;;
esac
exec /usr/bin/ln "$@"
EOF
chmod 755 "$tools/ln"
exec env PATH="$tools:$PATH" """ + command + "\n", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def html_xml_utils_command(runtime, command):
    helper = runtime / "input/buildbench-runtime"
    helper.write_text(r"""#!/bin/sh
set -eu
tools=$(mktemp -d /tmp/buildbench-html.XXXXXXXX)
BUILDBENCH_LTO_WRAPPER=$(/usr/bin/gcc -print-prog-name=lto-wrapper)
export BUILDBENCH_LTO_WRAPPER
cat >"$tools/gcc" <<'EOF'
#!/bin/sh
set -eu
tools=${0%/*}
case " $* " in
  *" -o cexport.o "*)
    if ! mkdir "$tools/first" 2>/dev/null; then
      mkdir -p "$tools/second"
      for tick in $(seq 1 300); do
        if [ -d "$tools/resolved" ]; then break; fi
        sleep 0.01
      done
      /usr/bin/gcc "$@"
      mkdir -p "$tools/rebuilt"
      exit 0
    fi ;;
  *" -o cexport "*)
    if [ -d "$tools/second" ]; then exec env PATH=/usr/bin:/bin gcc -B"$tools/" "$@"; fi ;;
esac
exec /usr/bin/gcc "$@"
EOF
cat >"$tools/lto-wrapper" <<'EOF'
#!/bin/sh
set -eu
tools=${0%/*}
if mkdir "$tools/resolved" 2>/dev/null; then
  for tick in $(seq 1 500); do
    if [ -d "$tools/rebuilt" ]; then
      echo '[buildbench-html] second compile finished during first LTO link' >&2
      break
    fi
    sleep 0.01
  done
fi
exec "$BUILDBENCH_LTO_WRAPPER" "$@"
EOF
chmod 755 "$tools/gcc" "$tools/lto-wrapper"
exec env PATH="$tools:$PATH" """ + command + "\n", encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def independent_tool(reference, omitted, lock_packages):
    """Test one declared tool needed before the architecture-only build."""
    log = reference.read_bytes()
    patterns = {
        "gtk-doc-tools": rb'Can.t exec "gtkdocize": No such file',
        "python3-pytest-runner": rb"CalledProcessError: [^\n]+['\"]wheel['\"][^\n]+['\"]pytest-runner",
        "pybuild-plugin-pyproject": rb"PEP517 plugin dependencies are not available.*pybuild-plugin-pyproject",
    }
    hits = [p for p, pattern in patterns.items() if p in omitted and re.search(pattern, log)]
    if len(hits) != 1 or hits[0] not in lock_packages:
        raise ValueError("Expected a single missing setup tool in the frozen pool")
    return hits[0]


def native_munit_seed(runtime, reference, command):
    """Use the logged integration seed, preserving the original parallel suite."""
    seeds = re.findall(rb"^Running test suite with seed (0x[0-9a-fA-F]{8})\.\.\.\r?$",
                       reference.read_bytes(), re.M)
    if len(seeds) != 1 or int(seeds[0], 16) != DQLITE_RECORDED_SEED:
        raise ValueError("Missing or ambiguous historical integration seed")
    seed = seeds[0].decode("ascii")
    launcher = runtime / "input/buildbench-munit-seed"
    launcher.write_text(
        "#!/bin/sh\nset -eu\n"
        'case "${1##*/}" in\n'
        f'  integration-test) exec "$@" --seed {seed} ;;\n'
        '  *) exec "$@" ;;\nesac\n', encoding="utf-8")
    launcher.chmod(0o755)
    return "env LOG_COMPILER=/usr/src/packages/SOURCES/buildbench-munit-seed " + command, seed


def paired_python_bootstrap(case_id, lock):
    # Noble's ARM64 bootstrap cannot resolve the old Python runtime during
    # the t64 transition. Keep the two paired chroots on the same OBS engine.
    return (case_id.startswith("launchpad-noble-arm64-amd64-")
            and {"libssl3t64", "libpython3.11-minimal"} <= {r["package"] for r in lock["dependencies"]})


HIPRAND = "launchpad-resolute-arm64-amd64-hiprand-5c5025feac2e"


def rocm_documentation_env(case, dependencies, mode):
    """Supply release metadata to the offline Sphinx theme, leaving docs and tests enabled."""
    package = case["package"]
    docs = [row for row in dependencies if row["package"] == "python3-rocm-docs"]
    if (case["case_id"] != HIPRAND or package["name"] != "hiprand" or mode != "-b"
            or package["version"] != "6.4.3-1~exp1" or len(docs) != 1
            or docs[0]["version"] != "1.31.1-3" or docs[0]["arch"] != "all"
            or docs[0]["sha256"] != "652d8cc6d61d306020a11063d57df02dc73c2686791638d71d96c0e0ca6f7ebe"):
        raise ValueError("Unverified ROCm documentation control")
    # debian/watch maps this upstream version to the rocm-* release tag.
    # projects.py provides an offline switch for the live site banner. The
    # HTML page context still parses rocm_data_versions independently.
    return {"rocm_data_versions": "rocm:" + package["version"].split("-")[0],
            "ROCM_DOCS_SKIP_UPDATE_THEME_CONFIGS": "1", "google_site_verification": ""}


def rocm_documentation_command(runtime, environment, command):
    # OBS strips trailing '=' from empty assignments in Substitute directives.
    helper = runtime / "input/buildbench-rocm-env"
    assignments = shlex.join([k + "=" + v for k, v in environment.items()])
    helper.write_text('#!/bin/sh\nset -eu\nexec env ' + assignments + ' "$@"\n', encoding="utf-8")
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-rocm-env " + command


def prepare(case_dir, runtime, settings, runtime_profile="auto", side="target"):
    manifest = read_json(case_dir / "manifest.json")
    case_id = manifest["case_id"]
    build = manifest["build"]
    historical = read_json(Path("cases.json"))[case_id]
    variants = historical.get("variants") or {}
    full_probe = runtime_profile == "source-full-probe"
    recipe_probe = runtime_profile == "source-recipe-probe"
    mode_probe = runtime_profile in {"source-mode-probe", "source-pins-mode-probe",
                                     "source-archive-mode-probe", "source-snapshot-mode"} or full_probe or recipe_probe
    builder_probe = runtime_profile == "source-builder-probe"
    meson_path = runtime_profile == "paired-native-meson-path"
    buildd = meson_path or runtime_profile in {"paired-native-buildd", "paired-native-archive", "paired-native-buildd-path"}
    recorded_path = meson_path or runtime_profile in {"paired-native-path", "paired-native-buildd-path"}
    batch_cpu0 = runtime_profile == "paired-native-batch-cpu0"
    paired_native = buildd or batch_cpu0 or runtime_profile in {
        "paired-native-rebuild", "paired-native-seed", "paired-native-meson", "paired-native-tmpfs",
        "paired-native", "paired-native-2", "paired-native-4", "paired-native-one-cpu", "paired-native-cpu0",
        "paired-native-cpu0-1", "paired-native-cpu0-2", "paired-native-glib", "paired-native-cpu0-serial",
        "paired-native-two-cores", "paired-native-layout", "paired-native-batch", "paired-native-rocm-docs",
        "paired-native-path", "paired-native-locked"}
    tree_dir = "/usr/src/packages/BUILD"
    if recorded_path:
        tree_dir = recorded_build_path(case_dir / "logs/target-failure.log",
                                       read_json(case_dir / "case.json")["package"]["name"])
    serial_probe = runtime_profile == "source-serial-probe"
    source_native = runtime_profile in {"source-native-probe", "source-archive-native-probe",
                                        "source-tmpfs-probe"} or builder_probe or serial_probe
    native_probe = paired_native or source_native
    setup_probe = runtime_profile == "source-setup-probe"
    no_lto = runtime_profile == "source-no-lto-probe"
    ssl_dev = runtime_profile in {"source-ssl-dev-probe", "source-ssl-dev-rebuild"}
    gnat_link = runtime_profile == "source-gnat-link-probe"
    history_rebuild = runtime_profile in {"source-history-builder-rebuild", "source-history-rebuild"}
    source_history_auto = runtime_profile == "source-history-auto" or history_rebuild
    source_probe = (mode_probe or source_native or setup_probe or no_lto or ssl_dev or gnat_link
                    or source_history_auto or runtime_profile in ("source-archive-probe", "source-pins-probe"))
    if source_probe and side != "source":
        raise ValueError("A source probe cannot run as a target baseline")
    # This shared control can only expand scope. Never drop indep packages
    # or tests from an original full build.
    if runtime_profile == "paired-binary-probe":
        if historical["mode"] != "-B":
            raise ValueError("Full binary control requires an arch-only target")
        mode_probe = True
    if full_probe and historical["mode"] != "-B":
        raise ValueError("A full build probe requires an arch-only target")
    custom = not source_probe and not paired_native and runtime_profile not in (
        "auto", "paired-pool", "paired-archive", "paired-revision", "paired-snapshot",
        "paired-binary-probe", "paired-rebuild", "paired-builder-rebuild", "paired-setup-probe")
    if custom and runtime_profile not in variants:
        raise ValueError(f"unknown runtime profile for {case_id}: {runtime_profile}")
    jobs = historical["jobs"]
    if serial_probe or runtime_profile == "paired-native-cpu0-serial":
        jobs = 1
    if runtime_profile in {"paired-native-2", "paired-native-4"}:
        jobs = int(runtime_profile.rsplit("-", 1)[1])
    if gnat_link:
        # The four-vCPU runner was oversubscribed by the recorded -j8. Keep
        # one compiler job per hardware thread for this multi-target GCC build.
        jobs = 4
    builder_jobs = {HTML_XML_UTILS: 4, "launchpad-resolute-amd64-arm64-libsieve-3aad69166304": 4,
                    LIBSELINUX: 8, RECEPTOR: 4}
    if builder_probe or (source_history_auto and case_id in builder_jobs):
        # DEB_BUILD_OPTIONS from the corresponding successful Launchpad logs.
        jobs = builder_jobs[case_id]
    if type(jobs) is not int or jobs < 1:
        raise ValueError("Invalid historical build parallelism")
    flags, command_source = build_flags(case_dir / "logs/target-failure.log", historical["mode"])
    recorded_flags = flags.copy()
    initial_lock = read_json(runtime / build["dependency_lock"])
    flags = replay_maintainer(flags, initial_lock)
    use_package_maintainer = flags != recorded_flags
    suite = None
    if case_id == QTPIM or case_id == "launchpad-questing-arm64-amd64-libkcddb-c1c0a8830320":
        suite = launchpad_distribution(case_dir / "logs/target-failure.log",
                                      read_json(case_dir / "case.json")["platform"]["series"])
        flags = [*flags, "--changes-option=-DDistribution=" + suite]
    effective_mode = historical["mode"]
    source_history = None
    if source_history_auto:
        # Launchpad's successful native build logs record the build entry point
        # for the source architecture.  In these cases it is the opposite of
        # the target's failed invocation (arch-only -B versus all -b), so using
        # the target command on the control architecture builds unrelated
        # documentation packages and can fail for reasons absent upstream.
        history = json.loads(
            Path("cases/source-build-history.json").read_text(encoding="utf-8")
        ).get(case_id)
        if not history:
            raise ValueError("No successful source build log for " + case_id)
        _, series, arch, _ = case_id.split("-", 3)
        if (history.get("status") != "successful" or history.get("mode") not in ("-b", "-B")
                or not re.fullmatch(r"[0-9a-f]{64}", history["log_sha256"])
                or f"buildlog_ubuntu-{series}-{arch}." not in history["log_url"]
                or history.get("build_type") not in (None, "any" if history["mode"] == "-B" else "binary")):
            raise ValueError("Invalid recorded source-architecture build history")
        flags[flags.index(effective_mode)] = history["mode"]
        effective_mode = history["mode"]
        command_source = "source_historical_log"
        source_history = history
    if mode_probe:
        # Hold OBS's recipe, dependency resolution, bootstrap and tests fixed.
        # This counterfactual is never eligible for a matched pair.
        effective_mode = {"-B": "-b", "-b": "-B"}[historical["mode"]]
        flags[flags.index(historical["mode"])] = effective_mode
        command_source = runtime_profile
    command = shlex.join(["dpkg-buildpackage", *flags])
    flag_control = {}
    if no_lto:
        # The recipe sets its own DEB_BUILD_MAINT_OPTIONS; use dpkg's user flags.
        flag_control = {f"DEB_{kind}_STRIP": "-flto=auto -ffat-lto-objects"
                        for kind in ("CFLAGS", "CXXFLAGS", "LDFLAGS")}
    if gnat_link:
        if historical["packages"].get("gcc-15-source") != "15-20250329-1ubuntu1":
            raise ValueError("GNAT link control requires the inspected GCC 15 source revision")
        # MAKEOVERRIDES is cleared in the GCC submakes. A global make -e
        # also replaces the cross target with the host and enables Rust.
        # The common tools link the same non-PIE ggc-none.o as the two
        # bootstrap tools. Scope the control to the Ada host tools directory.
        helper = runtime / "input/buildbench-gnat.mk"
        helper.write_text(
            "ifneq ($(filter %/gcc/ada/tools,$(CURDIR)),)\n"
            "gnatmake-re gnatlink-re common-tools: private override GCC_LINK_FLAGS += -no-pie\n"
            "endif\n",
            encoding="utf-8")
        flag_control = {"MAKEFILES": "/usr/src/packages/SOURCES/" + helper.name}
    if flag_control:
        command = shlex.join(["env", *(f"{k}={v}" for k, v in flag_control.items())]) + " " + command
    # Both Launchpad logs set UTF-8. OBS may reset the outer container's
    # locale in the chroot, so apply it directly to dpkg and its children.
    parser_locale = case_id == "launchpad-kinetic-arm64-amd64-haskell-ghc-lib-parser-94ab3d843965"
    if parser_locale:
        command = "env LANG=C.UTF-8 LC_ALL=C.UTF-8 " + command
    test_order_adjustment = None
    # Both native profiles retain dpkg flags and resolution but disable
    # target-specific test wrappers, test ordering and timing changes.
    # A source-side auto run is the control architecture for an otherwise
    # unchanged target experiment. Target-only test wrappers, seeds and
    # scheduling perturbations must not be copied onto that second
    # architecture. Keep the recorded environment: replay_case controls the
    # additional wrappers, while historical resource values remain explicit
    # in the settings and are compared with the target evidence.
    source_auto = side == "source" and (runtime_profile == "auto" or source_history_auto)
    replay_case = None if native_probe or source_auto else case_id
    # These controls apply equally to both native process trees. No test
    # launcher, emulator or fault condition is involved.
    share_controls = replay_case is not None or runtime_profile == "auto"
    shared_layout = share_controls and case_id in {HIPPOMOCKS, XSIMD}
    shared_zim = share_controls and case_id == ZIM_TOOLS
    shared_msolve = share_controls and case_id == MSOLVE
    shared_output = share_controls and case_id in {GLOBALPLATFORM, GTK3BINDINGS, LIBUNWIND}
    use_tmpfs = runtime_profile == "source-tmpfs-probe" or (
        source_history_auto and case_id == "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d")
    if use_tmpfs:
        if case_id != "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d":
            raise ValueError("The filesystem control is scoped to inetutils")
        # OBS creates its chroot, including /dev/null, under the container's
        # /tmp. Only mount a private TMPDIR after package installation.
        helper = runtime / "input/buildbench-runtime"
        helper.write_text(
            "#!/bin/sh\nset -eu\n"
            "TMPDIR=$(mktemp -d /tmp/buildbench-tmp.XXXXXXXX)\nexport TMPDIR\n"
            "mount -t tmpfs -o mode=1777,size=4g,nosuid,nodev tmpfs \"$TMPDIR\"\n"
            "trap 'umount \"$TMPDIR\" && rmdir \"$TMPDIR\"' EXIT\n"
            'stat -f -c "build TMPDIR filesystem: %T" "$TMPDIR"\n' + command + "\n")
        helper.chmod(0o755)
        command = "/usr/src/packages/SOURCES/buildbench-runtime"
    if shared_zim:
        # The metadata regex exhausted both stacks at 7680 KiB. With the
        # same recorded perturbation and 8192 KiB, the ARM64 suite passed
        # while AMD64 reproduced the crash. Launchpad did not log its limit.
        stack_kib = variants.get(runtime_profile, {}).get("stack_kib", 8192)
        if type(stack_kib) is not int or not 4096 <= stack_kib <= 8192:
            raise ValueError("Unexpected zimcheck stack limit")
        command = meson_seed_command(runtime, command, seed=196588, stack_kib=stack_kib)
    elif replay_case == QTPIM:
        command = qtpim_command(runtime, command)
    elif replay_case == GNOME_SHELL:
        # The first two serial shell tests have draws 105 and 227 in the
        # recorded log. This is a candidate seed, not the original PRNG state.
        # A full-suite retry preserves all four shell-test diagnostics if the
        # recorded shutdown assertion is hit. Slowing only later attempts keeps
        # animations active at the same remove_child path.
        command = meson_seed_command(
            runtime, command, seed=146316, nonroot=True,
            full_suite_repeats=GNOME_SHELL_FULL_SUITE_REPEATS,
            slowdown_factor=GNOME_SHELL_SLOWDOWN_FACTOR,
        )
    bootstrap = []
    # These pools need OBS's native bootstrap on both sides.  In particular,
    # python-intbitset drops its incompatible fallback wget below even for a
    # source-side auto run, while source auto deliberately skips target-only
    # test wrappers.  The dependency policy must still select an engine that
    # does not ask debootstrap for the removed package.
    python_control = paired_native or runtime_profile == "historical-test-order"
    python_bootstrap = python_control and paired_python_bootstrap(case_id, initial_lock)
    native_bootstrap = case_id in AMD64_NATIVE_BOOTSTRAP or case_id == PYTHON_INTBITSET or python_bootstrap
    build_engine = "none" if native_bootstrap else None
    conditions = {} if native_probe or source_history_auto else dict(historical.get("env") or {})
    integration_seed = None
    if runtime_profile == "paired-native-seed":
        if case_id != DQLITE:
            raise ValueError("Expected the dqlite integration suite")
        command, integration_seed = native_munit_seed(runtime, case_dir / "logs/target-failure.log", command)
    meson_settings = None
    meson_control = meson_path or runtime_profile == "paired-native-meson" or (batch_cpu0 and case_id == LIBGOVIRT)
    if meson_control and case_id == GNOME_SHELL:
        # These are the two recorded draws, not evidence of the original seed.
        reference = (case_dir / "logs/target-failure.log").read_bytes()
        draws = re.findall(
            rb"^test:\s+gnome-shell:shell / (basic|closeWithActiveWindows)\r?$"
            rb"(?:(?!^test:).)*?^command:[^\r\n]*?\bMALLOC_PERTURB_=(\d+)\b",
            reference, re.M | re.S)
        if draws != [(b"basic", b"105"), (b"closeWithActiveWindows", b"227")]:
            raise ValueError("Unexpected recorded GNOME Shell allocator values")
        meson_settings = {"experimental_meson_seed": 146316,
                          "recorded_perturb": {k.decode(): int(v) for k, v in draws}}
        command = meson_seed_command(runtime, command, seed=146316, nonroot=not buildd)
        if not buildd:
            conditions["build_user"] = "abuild"
    elif runtime_profile == "paired-native-glib" or meson_control:
        if case_id != LIBGOVIRT:
            raise ValueError("Expected the single GLib Meson suite")
        if not meson_control:
            conditions.update(variants[runtime_profile])
        command, meson_settings = glib_meson_command(runtime, command, case_dir / "logs/target-failure.log")
    if source_history_auto and case_id in {
        FENICS, COWSQL, GNOME_SHELL, QTORGANIZER_EDS, RECEPTOR, CONTAINERS_STORAGE, PYTHON_APT,
    }:
        # Use the native builder account without any target-only test helpers.
        before_su = "rm -f /etc/apt/sources.list\n" if case_id == PYTHON_APT else ""
        command = unprivileged_build_command(runtime, command, before_su=before_su)
        conditions["build_user"] = "abuild"
    if runtime_profile == "paired-native-one-cpu":
        # Bound available CPU time while retaining the historical make -j and all tests.
        conditions["cpus"] = 1
    if runtime_profile == "paired-native-two-cores":
        # collect_evidence.start checks the core topology before fetching any inputs.
        conditions["cpuset"] = ",".join(map(str, PAIRED_CPUS))
    if runtime_profile == "paired-native-cpu0-serial" or batch_cpu0:
        # Compare against paired-native-cpu0 with the same CPU affinity.
        conditions["cpuset"] = "0"
    if runtime_profile in {"paired-native-cpu0", "paired-native-cpu0-1", "paired-native-cpu0-2"}:
        # Cap simultaneous workers without replacing the package's make or test flags.
        conditions["cpuset"] = runtime_profile.removeprefix("paired-native-cpu")
    if native_probe and case_id == HTML_XML_UTILS:
        bootstrap = ["coreutils-from-uutils", "rust-coreutils"]
        build_engine = "none"
    if buildd:
        builder_env = launchpad_builder(case_dir / "logs/target-failure.log", jobs)
        command = launchpad_user_command(runtime, command, builder_env, directory=tree_dir)
        conditions["build_user"] = "buildd"
    elif native_probe and not meson_control and case_id in {GNOME_SHELL, QTORGANIZER_EDS, COWSQL, RECEPTOR, EZTRACE}:
        command = unprivileged_build_command(runtime, command, directory=tree_dir)
        conditions["build_user"] = "abuild"
        if case_id == EZTRACE:
            conditions["timeout"] = 3600
    if (builder_probe or paired_native or source_history_auto) and case_id == RECEPTOR:
        conditions["sysctls"] = {"net.ipv4.ip_unprivileged_port_start": 1024}
    if paired_native and case_id == MLMMJ:
        bootstrap = ["libmd0", "libbsd0", "libpcre2-8-0"]
        build_engine = "none"
        # Keep the ordinary builder account used by the mail tests, but
        # never rewrite the ATF fixture in the paired experiment.
        if not buildd:
            command = unprivileged_build_command(runtime, "env V=1 TERM=unknown " + command, directory=tree_dir)
            conditions["build_user"] = "abuild"
    if replay_case == GNOME_SHELL:
        conditions["build_user"] = "abuild"
    if replay_case == MLMMJ:
        bootstrap = ["libmd0", "libbsd0", "libpcre2-8-0"]
        build_engine = "none"
        # Keep the original ATF sources. Zero initialization prevents the
        # error path from reading an indeterminate ml.dir. Apply the same
        # quota and compiler control on both ISAs; leave Kyua timeouts alone.
        conditions["cpus"] = "0.75"
        conditions["build_user"] = "abuild"
        flag_control = {"DEB_CFLAGS_APPEND": "-ftrivial-auto-var-init=zero"}
        command = mlmmj_command(runtime, "env DEB_CFLAGS_APPEND=" +
                                flag_control["DEB_CFLAGS_APPEND"] + " " + command)
    elif replay_case == LIBAPACHE2:
        bootstrap = ["libmd0"]
    elif replay_case == HTML_XML_UTILS:
        bootstrap = ["coreutils-from-uutils", "rust-coreutils"]
        build_engine = "none"
        command = html_xml_utils_command(runtime, command)
    elif replay_case == LIBGOVIRT:
        command = libgovirt_command(runtime, command)
        conditions.update({"attempts": 1, "cpus": 1})
    elif replay_case == QTCONTACTS:
        command = qtcontacts_command(runtime, command)
        conditions.update({"attempts": 1})
    elif replay_case == PYTHON_INTBITSET:
        # The exporter-added wget came from a newer Noble update and depends
        # on libssl3t64, while the recorded build used libssl3.  It is not a
        # source build dependency; use OBS's local native bootstrap instead.
        build_engine = "none"
    elif replay_case == GLOO_CUDA:
        command = (
            "env PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/games "
            + command
        )
    elif case_id == GRUB2_SIGNED and (replay_case or source_auto):
        # The frozen publication supplies a required build input on both architectures.
        if runtime_profile in {"grub-uefi-44", "grub-uefi-44-2"}:
            version = (case_dir / "runtime-assets/grub2-signed/version").read_text().strip()
            expected = "2.04-1ubuntu44" if runtime_profile == "grub-uefi-44" else "2.04-1ubuntu44.2"
            if version != expected:
                raise ValueError("Wrong GRUB UEFI control publication")
        command = grub2_signed_command(case_dir, runtime, command)
    elif conditions.get("go_test_runtime") == "qemu10-no-fma-bmi2" and side == "target":
        command = go_test_command(runtime, command)
    elif replay_case == BIOPYTHON and side == "target":
        command = biopython_blast_command(runtime, command)
    elif replay_case == URWID:
        command = urwid_test_order_command(runtime, command)
        conditions.update(historical["variants"]["historical-test-order"])
        test_order_adjustment = "inject urwid historical test discovery order through sitecustomize.py"
    elif replay_case == PYPPMD:
        command = pyppmd_command(runtime, command)
        conditions["attempts"] = 1
    elif replay_case == PYINSTRUMENT:
        command = pyinstrument_command(runtime, command)
        test_order_adjustment = "CPython 3.14: yield 2 ms during first profiler installation in test_multiple_contexts"
        conditions["attempts"] = 1
    elif case_id == OPENTELEMETRY_CPP and (replay_case or source_auto):
        # The frozen gRPC CMake export points to /include, which is absent in
        # the OBS chroot. Expose the existing headers at that recorded path.
        command = "ln -s /usr/include /include && " + command
    elif case_id == MPI4PY and (runtime_profile in {"source-mode-probe", "paired-builder-rebuild"}
                                or source_history_auto):
        # The Launchpad binary-arch build runs five MPI ranks as the builder.
        # OBS defaults to root, which OpenMPI refuses before starting any rank.
        # All ranks share one host. testJoin resolves socket.gethostname()
        # before binding a local server; the offline chroot has no DNS.
        command = unprivileged_build_command(runtime, command, before_su=(
            'node=$(uname -n)\n'
            'getent ahostsv4 "$node" >/dev/null || printf "127.0.1.1 %s\\n" "$node" >> /etc/hosts\n'
        ))
        conditions["local_hostname"] = "resolve offline chroot hostname on loopback if absent"
        conditions["build_user"] = "abuild"
    elif replay_case == EZTRACE:
        command = (eztrace_schedule(runtime, command) if side == "target"
                   else unprivileged_build_command(runtime, command))
        conditions.update({"build_user": "abuild", "timeout": 3600, "attempts": 1})
    elif shared_msolve:
        command = msolve_test_order_command(runtime, command)
        conditions["attempts"] = 1
    elif shared_output:
        # Preserve parallelism; prevent another target's partial stdout line
        # from swallowing the linker or FreePascal exit diagnostic.
        command = "env MAKEFLAGS=--output-sync=target " + command
    elif shared_layout:
        # xsimd 14's common mask() reads its local bool buffer before a
        # generated store initializes all bytes. The observed mask changes
        # with process address layout (2, 10, or 14). Disabling ASLR keeps the
        # unmodified test's diagnostics deterministic without changing its
        # compiler flags, source, or expected values.
        cpu = read_json(case_dir / "case.json")["platform"][side + "_arch"]
        if cpu not in {"x86_64", "aarch64"}:
            raise ValueError("Unexpected native build architecture")
        command = f"/usr/bin/setarch {cpu} -R " + command
    elif replay_case in {CONTAINERS_STORAGE, FENICS, PYTHON_APT}:
        # The shipped Go test skips TestStoreMultiList for a non-root build;
        # OpenMPI tests in eztrace and fenics need the original buildd user;
        # python-apt's regression test must see the original file permissions.
        before_su = "rm -f /etc/apt/sources.list\n" if replay_case == PYTHON_APT else ""
        if replay_case == FENICS:
            # OBS shows only configuration progress. Surface the actual postinst
            # messages from this chroot once, before the source build starts.
            before_su = (
                "for log in /var/log/bootstrap.log /debootstrap/debootstrap.log; do\n"
                "    [ -s \"$log\" ] || continue\n"
                "    echo \"[buildbench] update-alternatives from $log\"\n"
                "    sed -n '/^update-alternatives:/p' \"$log\"\n"
                "    break\n"
                "done\n"
            )
        command = (
            fenics_fakeroot_semaphore_command(runtime, command, before_su=before_su)
            if replay_case == FENICS
            else unprivileged_build_command(runtime, command, before_su=before_su)
        )
        conditions["build_user"] = "abuild"
        if replay_case == FENICS:
            # The replay passes MPI tests but Graphviz/Doxygen generates an
            # invalid PDF before the historical fakeroot stage. Limit the
            # visible CPUs to reduce diagram-worker concurrency without
            # changing the source, tests, dependency lock, or package flags.
            conditions.update({"cpuset": "0-1", "attempts": 1, "timeout": 3600})
    elif replay_case == LUA_LUV:
        # The recorded app-dynamic failure is a flaky thread/handle lifetime
        # race: two local attempts passed and the third aborted at the same
        # test where Launchpad received SIGSEGV.  Preserve the environment and
        # give the unmodified test enough runs to reproduce the recorded 139.
        command = lua_luv_command(runtime, command)
        conditions.update({
            "attempts": max(int(conditions.get("attempts", 1)), 10),
            "cpuset": "0-1",
        })
    elif replay_case == COWSQL:
        conditions["build_user"] = "abuild"
    elif replay_case == ALERTMANAGER:
        conditions.update({"vars": {"GOMAXPROCS": "4"}, "attempts": 1})
        # 52255085560: all 2048 single-thread runs passed; the two-thread
        # run lost JOIN #baz on invocation 1581. No changes to Go's alarm.
        if runtime_profile in ("auto", "join-scheduler-sweep"):
            command = join_scheduler_probe(runtime, command, sweep=runtime_profile != "auto")
    elif replay_case == "launchpad-groovy-arm64-amd64-golang-github-mmcloughlin-avo-472bebf32a26":
        # The dot/geohash failures are scheduler-sensitive Go tests; keep the
        # frozen QEMU CPU profile and probe a single visible worker repeatedly.
        conditions.update({"cpus": 1, "attempts": 5})
    elif replay_case == DNSCAP:
        command = dnscap_command(runtime, command)
        conditions.update(historical["variants"]["pinned-three"])
        conditions["attempts"] = 2
    elif replay_case == QTORGANIZER_EDS:
        # Launchpad's session bus is unprivileged. Keep the original EDS
        # harness and repeat only recurrence-test if the suite initially passes.
        command = qtorganizer_eds_command(runtime, command)
        conditions.update(historical["variants"]["two-cpu-affinity"])
        conditions.update({"build_user": "abuild", "attempts": 1})
    elif replay_case == LIBMAUS2:
        command = (
            "mount -t tmpfs -o ro,nosuid,nodev,noexec historical-cache-mask "
            "/sys/devices/system/cpu/cpu0/cache && " + command
        )
        conditions.update({"mask_cpu_cache": True})
    elif case_id == SDPA:
        # Keep the bootstrap-only downloader out of both package builds.
        # The same MUMPS configure probe must decide whether it is needed.
        command = "rm -f /usr/bin/wget /bin/wget && " + command
    if replay_case == RECEPTOR:
        # The original listener test expects a non-root bind to port 80 to be
        # denied. Docker's default network namespace permits that bind even
        # for abuild, so restore the historical privileged-port threshold.
        command = unprivileged_build_command(runtime, command)
        conditions.update({
            "build_user": "abuild",
            "vars": {"GOMAXPROCS": "1"},
            "sysctls": {"net.ipv4.ip_unprivileged_port_start": 1024},
            "attempts": 3,
        })
    if replay_case in {
        GTK3BINDINGS,
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
    }:
        conditions["attempts"] = max(int(conditions.get("attempts", 1)), 5)
    # Keep the same target retry policy in both manifests. Source verification
    # still runs exactly once, before the target retry loop in run_frozen_case.
    if share_controls and case_id == PYFFTW:
        conditions["attempts"] = max(int(conditions.get("attempts", 1)), 20)
    if replay_case == QTPIM:
        # Disable address randomization and align the manager with the first
        # QSignalSpy receiver's Qt5 object-mutex bucket. The unmodified test
        # then reaches the recorded 300-second QtTest watchdog once, reliably.
        conditions["attempts"] = 1
    if replay_case == JELLYFISH:
        command = jellyfish_command(runtime, command)
        conditions["attempts"] = 1
    if replay_case == V2RAY_CORE:
        # InitializeServerConfigs waits two seconds without a readiness check.
        # The original DialV2Ray server listened after the fifth connection.
        command = v2ray_startup_command(runtime, command)
        conditions.update(historical["variants"]["two-go-threads"])
        conditions.update({"vars": {"GOMAXPROCS": "4"}, "attempts": 1})
    if share_controls and case_id == LIBINSANE:
        # The parallel link saw a partially written object.
        conditions.update({"cpus": 1, "attempts": 20, "timeout": 3600})
    if shared_zim:
        conditions.update({"attempts": 1, "timeout": 3600})
    if gnat_link:
        # gcc-15-cross compiles eight cross compilers in one package. On the
        # four-vCPU GitHub runner the first complete pass reached the final
        # target's Go runtime just as the default 14,400-second guard fired.
        # Leave enough room for a clean full build while staying below the
        # workflow's 355-minute job ceiling; retain one complete attempt.
        # The validator enforces its own timer before the outer shell guard.
        # Allow it to persist the result even if the inner deadline expires.
        build["timeout_seconds"] = 20400
        conditions.update({"attempts": 1, "timeout": 20700})
    if replay_case == DQLITE:
        # The recorded make -j4 check combined integration-test with raft-uv
        # tests that reserve all kernel AIO events (AioFill). Hold the same
        # transient aio-max-nr exhaustion around the recorded Munit subtest;
        # the assertion in test/lib/server.c:66 comes from unmodified code.
        # Keep the recorded seed and four CPUs, then run the complete suite
        # without the resource window so all other tests still pass.
        command = dqlite_recorded_seed_command(runtime, command)
        conditions.update({"cpus": 4, "attempts": 5, "timeout": 3600})
    if replay_case in {
        LIBGOVIRT,
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
    }:
        # Preserve recorded -j while emulating a single-CPU historical worker;
        # all three official failures are sensitive to parallel scheduling.
        conditions["cpus"] = 1
    if replay_case == HTML_XML_UTILS:
        conditions.update({"cpus": 2, "attempts": 2})
    if custom:
        overrides = variants[runtime_profile]
        if not isinstance(overrides, dict):
            raise ValueError(f"runtime profile must be an object: {runtime_profile}")
        conditions.update(overrides)
    if replay_case == COWSQL:
        nofile = conditions.get("nofile")
        if type(nofile) is not int or nofile < 1:
            raise ValueError("cowsql nofile limit must be a positive integer")
        command = cowsql_command(runtime, command, nofile)
    idle_limit = historical_limit(case_dir / "logs/target-failure.log")
    package_time = historical_package_time(case_dir / "logs/target-failure.log")
    if idle_limit is not None and package_time is not None:
        # The validator timeout is a safety ceiling. The outer runner uses
        # the recorded inactivity interval to decide the historical failure.
        build["timeout_seconds"] = package_time + idle_limit + 600
    config = runtime / build["buildconfig"]
    config_text = config.read_text(encoding="utf-8").rstrip()
    if case_id == GEIS:
        config_text, count = re.subn(r"^Ignore: pkgconf\n?", "", config_text, flags=re.M)
        if count != 1:
            raise ValueError("Expected the conflicting pkgconf Ignore directive")
    if re.search(r"^Substitute:\s+dsc:build_cmd\s", config_text, re.M):
        raise ValueError("Frozen config declares its own package build command")
    if build_engine:
        config_text, count = re.subn(r"^buildengine: debootstrap$", "buildengine: " + build_engine,
                                     config_text, flags=re.M)
        if count != 1:
            raise ValueError("Expected one recorded debootstrap engine")
    preference_map = {
        "libncurses-dev": "libncurses5-dev",
        "libncurses5-dev": "libncurses-dev",
        "libfontconfig-dev": "libfontconfig1-dev",
        "libfontconfig1-dev": "libfontconfig-dev",
        "libldap-dev": "libldap2-dev",
        "libldap2-dev": "libldap-dev",
        "pkg-config": "pkgconf",
        "pkgconf": "pkg-config",
    }
    omitted_fallback = None
    omitted_conflicting_provider = None
    if case_id == SDPA:
        wget = [item for item in read_json(runtime / build["dependency_lock"])["dependencies"]
                if item["package"] == "wget"]
        if len(wget) != 1 or wget[0].get("role") != "bootstrap_fallback":
            raise ValueError("Expected one nonhistorical fallback wget")
        omitted_fallback = {"package": "wget", "version": wget[0]["version"],
                            "phase": "package_build",
                            "reason": "debootstrap requires fallback wget, official package build did not have it"}
    elif case_id == PYTHON_INTBITSET:
        lock_path = runtime / build["dependency_lock"]
        lock = read_json(lock_path)
        wget = [item for item in lock["dependencies"]
                if item["package"] == "wget" and item.get("role") == "bootstrap_fallback"]
        if len(wget) != 1:
            raise ValueError("Expected one nonhistorical fallback wget")
        directories = {name.rsplit("-", 1)[1]: runtime / name for name in build["dependency_dirs"]}
        (directories[wget[0]["arch"]] / wget[0]["filename"]).unlink()
        lock["dependencies"] = [item for item in lock["dependencies"] if item is not wget[0]]
        lock["dependency_count"] = len(lock["dependencies"])
        write_json(lock_path, lock)
        omitted_fallback = {
            "package": "wget", "version": wget[0]["version"], "phase": "chroot_bootstrap",
            "reason": "exporter fallback requires nonhistorical libssl3t64; native local bootstrap does not need wget",
        }
    if case_id == GEIS:
        lock_path = runtime / build["dependency_lock"]
        lock = read_json(lock_path)
        old = [item for item in lock["dependencies"] if item["package"] == "pkg-config"]
        if len(old) != 1 or not any(item["package"] == "pkgconf" for item in lock["dependencies"]):
            raise ValueError("Expected frozen pkgconf and one obsolete pkg-config provider")
        directory = next(runtime / name for name in build["dependency_dirs"]
                         if name.endswith("-" + old[0]["arch"]))
        (directory / old[0]["filename"]).unlink()
        lock["dependencies"] = [item for item in lock["dependencies"] if item is not old[0]]
        lock["dependency_count"] = len(lock["dependencies"])
        write_json(lock_path, lock)
        omitted_conflicting_provider = {
            "package": "pkg-config", "version": old[0]["version"],
            "reason": "official build installed pkgconf 1.8.1-4; obsolete pkg-config conflicts with it",
        }
    lock_packages = {item["package"] for item in read_json(runtime / build["dependency_lock"])["dependencies"]}
    # Ubuntu's transition package contains links to a provider, not /bin/true.
    # Old debootstrap only extracts its fixed required list and omits that provider.
    # Keep OBS and the same historical packages; use OBS's native chroot bootstrap.
    bootstrap_reason = (
        "debootstrap requires a missing or incompatible transitional package in the frozen pool"
        if native_bootstrap else None
    )
    if python_bootstrap:
        bootstrap_reason = "paired native OBS bootstrap for Python 3.11 with libssl3t64"
    providers = (("coreutils-from-uutils", "rust-coreutils"),
                 ("coreutils-from-gnu", "gnu-coreutils"))
    provider = next((pair for pair in providers if set(pair) <= lock_packages), None)
    if provider and build_engine is None:
        for package in provider:
            if package not in bootstrap:
                bootstrap.append(package)
        config_text, count = re.subn(r"^buildengine: debootstrap$", "buildengine: none", config_text, flags=re.M)
        if count != 1:
            raise ValueError("Expected debootstrap engine before uutils bootstrap repair")
        build_engine = "none"
        bootstrap_reason = f"historical coreutils transition needs its {provider[1]} provider before chroot execution"
    if case_id == "launchpad-resolute-amd64-arm64-qmidiarp-273b2ab7f12b":
        # Fontconfig's fc-cache loads HarfBuzz through FreeType before OBS's
        # cyclic dependency ordering has installed it. Pre-extract the exact
        # historical library; retain fontconfig's original postinst and result.
        if "libharfbuzz0b" not in lock_packages:
            raise ValueError("Missing historical HarfBuzz for fontconfig bootstrap")
        bootstrap.append("libharfbuzz0b")
    if "libmd0" in lock_packages and "libmd0" not in bootstrap:
        bootstrap.append("libmd0")
    needs_fakeroot = (historical["mode"] == "-b" or (source_history_auto and effective_mode == "-b")
                      or case_id in ARCH_ONLY_RECIPE_CASES
                      or case_id == "launchpad-jammy-amd64-arm64-libqalculate-150db9c6c990")
    if needs_fakeroot and "fakeroot" in lock_packages and "fakeroot" not in bootstrap:
        # The recorded command requires fakeroot even when OBS's resolver
        # does not select it from the source's build dependencies.
        bootstrap.append("fakeroot")
    preferred = []
    ignored_indep = []
    recipe_adjustment = None
    # Native history follows the recorded dpkg scope, including independent
    # dependencies for -b. Mode-only probes deliberately keep OBS fixed.
    # For the rebuild comparison keep the complete target pool and original
    # .dsc. Only dpkg should apply the recorded source build scope.
    resolution_mode = effective_mode if recipe_probe or (source_history_auto and not history_rebuild) else historical["mode"]
    if resolution_mode == "-B" and not full_probe:
        recipe = case_dir / build["recipe"]
        if not recipe.is_file():
            recipe = case_path(case_id) / build["recipe"]
        ignored_indep = independent_build_deps(recipe)
        if case_id in ARCH_ONLY_RECIPE_CASES or ((recipe_probe or source_history_auto) and ignored_indep):
            target = runtime / "input" / recipe.name
            recipe_adjustment = arch_only_recipe(recipe, target)
            shutil.copyfile(target, settings.parent / "effective-recipe-baseline-1.dsc")
    # Restoring the historical libjpeg-dev metapackage leaves two providers of
    # libjpeg-dev in OBS. Select the recorded real package, which depends on turbo.
    if "libjpeg-dev" in lock_packages and "libjpeg-dev" in historical["packages"]:
        preferred.append("libjpeg-dev")
    for line in config_text.splitlines():
        if line.startswith("Ignore:"):
            for ignored in line.split()[1:]:
                candidate = preference_map.get(ignored)
                if candidate in lock_packages and candidate not in preferred:
                    preferred.append(candidate)
    if preferred:
        preference = "Prefer: " + " ".join(preferred)
        if "\nMacros:" in config_text:
            config_text = config_text.replace("\nMacros:", "\n" + preference + "\nMacros:", 1)
        else:
            config_text += "\n" + preference
    if runtime_profile == "paired-native-tmpfs":
        command = tmpfs_build_command(runtime, case_id, command)
    if recorded_path:
        command = launchpad_path_command(runtime, tree_dir, command)
    if runtime_profile == "paired-native-layout":
        # Apply to the complete native command, including any ordinary build-user
        # launcher. Do not add compiler flags or intercept application calls.
        machine = read_json(case_dir / "case.json")["platform"][side + "_arch"]
        if machine not in {"x86_64", "aarch64"}:
            raise ValueError("Unexpected layout control architecture")
        command = f"/usr/bin/setarch {machine} -R " + command
    if runtime_profile == "paired-native-batch" or batch_cpu0:
        # SCHED_BATCH is inherited by the entire build, including all tests.
        command = "/usr/bin/chrt --batch 0 " + command
    docs_environment = None
    if runtime_profile == "paired-native-rocm-docs":
        docs_environment = rocm_documentation_env(
            read_json(case_dir / "case.json"), read_json(runtime / build["dependency_lock"])["dependencies"],
            effective_mode)
        command = rocm_documentation_command(runtime, docs_environment, command)
    overrides = ["Substitute: dsc:build_cmd " + command]
    if buildd:
        # OBS installs only the recipe closure, even when the frozen pool
        # includes the passwd package that supplies groupadd and useradd.
        if "passwd" not in lock_packages:
            raise ValueError("No frozen passwd package for Launchpad builder setup")
        overrides.append("Required: passwd")
    if ssl_dev:
        if "libssl3t64" not in lock_packages or "libssl-dev" in lock_packages:
            raise ValueError("OpenSSL control requires the runtime only")
        overrides.append("Required: libssl-dev")
    setup_tool = None
    if runtime_profile == "paired-setup-probe":
        if effective_mode != "-B" or not recipe_adjustment:
            raise ValueError("Requires an arch-only recipe omitting independent dependencies")
        setup_tool = independent_tool(case_dir / "logs/target-failure.log", ignored_indep, lock_packages)
    if setup_probe:
        # setup.py needs pytest-runner even for clean, although the .dsc
        # lists it only under Build-Depends-Indep. Retain all -B targets.
        if (case_id != "launchpad-jammy-amd64-arm64-python-hug-c0ae7695bec4"
                or "python3-pytest-runner" not in lock_packages.intersection(ignored_indep)):
            raise ValueError("No confirmed independent setup requirement in the frozen pool")
        setup_tool = "python3-pytest-runner"
    if setup_tool:
        overrides.append("Required: " + setup_tool)
    if bootstrap:
        overrides.append("Preinstall: " + " ".join(bootstrap))
        overrides.append("ExpandFlags: preinstallexpand")
    config.write_text("\n".join([*overrides, config_text, ""]), encoding="utf-8")
    pinned_versions = dict(historical["packages"])
    if case_id in GROOVY_PYTHON_CASES:
        # The frozen pool mixes pre-release Groovy's Python 3.8.2 and a
        # later 3.8.6 stack requiring libc 2.32, while this pool has 2.31.
        # Retain the default 3.8.2 package and a libc6-dev-compatible 3.8.6
        # interpreter stack from the frozen pool.
        pinned_versions.update(GROOVY_PYTHON_VERSIONS)
    discarded = select_historical_versions(
        runtime, runtime / build["dependency_lock"], build, pinned_versions,
    )
    details = {
        **({"omitted_target_probe": "native MPI without target-only tracing fault injection"}
           if replay_case == EZTRACE and side == "source" else {}),
        "frozen_jobs": build["jobs"],
        "historical_jobs": jobs,
        **({"target_recorded_jobs": historical["jobs"]}
           if builder_probe or paired_native or serial_probe or jobs != historical["jobs"] else {}),
        "build_mode": effective_mode,
        **({"recorded_build_mode": historical["mode"]} if mode_probe else {}),
        **({"source_historical_build_mode": source_history} if source_history else {}),
        "build_command_source": command_source,
        **({"recorded_dpkg_arguments": recorded_flags,
            "maintainer_source": "package metadata instead of private Launchpad buildd address for lintian"}
           if use_package_maintainer else {}),
        "dpkg_buildpackage_arguments": flags,
        **({"changes_distribution": suite} if suite else {}),
        **({"dpkg_locale": "C.UTF-8"} if parser_locale else {}),
        "runtime_profile": runtime_profile,
        **({"integration_munit_seed": integration_seed} if integration_seed else {}),
        **({"meson_test_environment": meson_settings} if meson_settings else {}),
        **({"launchpad_user_environment": builder_env, "builder_packages": ["passwd"]} if buildd else {}),
        "bootstrap_preinstall": bootstrap,
        **({"additional_setup_requirements": [setup_tool]} if setup_tool else {}),
        **({"additional_setup_requirements": ["libssl-dev"]} if ssl_dev else {}),
        **({"build_flag_control": flag_control} if flag_control else {}),
        "build_engine_override": build_engine,
        "bootstrap_reason": bootstrap_reason,
        "reproduction_conditions": conditions,
        "omitted_nonhistorical_duplicates": discarded,
        "omitted_independent_build_deps": ignored_indep,
        "omitted_nonhistorical_fallback": omitted_fallback,
        "omitted_conflicting_provider": omitted_conflicting_provider,
        "runtime_source_patch": None,
        "runtime_scheduler_perturbation": (
            f"pin only integration-test to CPU 0 with recorded Munit seed {COWSQL_SEED}"
            if case_id == COWSQL else
            "GNU make --output-sync=target groups parallel linker output without changing -j4"
            if case_id == GLOBALPLATFORM else
            "GNU make --output-sync=target groups parallel linker output without changing -j8"
            if case_id == LIBUNWIND else
            "GNU make --output-sync=target groups parallel FreePascal output without changing -j8"
            if case_id == GTK3BINDINGS else
            "setarch native -R for the build process tree; experimental fixed address layout"
            if shared_layout else
            "Automake order-only prerequisites for the short nf tests; "
            "preserve -j4, concurrent eco11/chgvar and the 9000-second idle limit"
            if case_id == MSOLVE else
            "LD_PRELOAD delays the second soup_server_listen_local call by 100 ms; "
            "this deterministically exposes the listener/client race recorded by Launchpad"
            if case_id == LIBGOVIRT else
            "ASLR disabled with setarch x86_64 -R; LD_PRELOAD aligns the 15th "
            "QContactManager::fromUri result with the QObject mutex-pool bucket of "
            "the first QSignalSpy receiver in signalEmission(mgr='memory'); "
            "source and tests are unchanged"
            if case_id == QTPIM else
            "LD_PRELOAD stalls before the 48th QContactManager::fromUri call for 310 seconds; "
            "the call is the third manager construction in signalEmission, immediately after "
            "the six warnings that precede the recorded QtTest timeout"
            if case_id == QTCONTACTS and QTCONTACTS_DELAY_CALL else
            "gcc/lto-wrapper schedule the second cexport.o compile between symbol resolution "
            "and LTO input reading, without changing package sources"
            if case_id == HTML_XML_UTILS else
            "anonmask test3 waits at symlink creation until test1 creates the shared link"
            if case_id == DNSCAP else
            "injects one EPERM into MPICH rank 2 at the ptrace interposition boundary "
            "ptrace wrapper; the untraced target stays blocked in the original "
            "pipe read while the other three ranks attach, print their recorded "
            "startup messages and exit, so CTest's 1500 s alarm ends the test; "
            "EZTrace MPI launchers are also staggered one second per rank so the "
            "shared OTF2 archive directory is never created concurrently; an "
            "OpenMPI mpi_ping and waitall attempts are bounded to 120 s and retried "
            "until each rank emits one recorded communicator/archive diagnostic"
            if case_id == EZTRACE and side == "target" else
            "FENICS Doxygen reads the existing Doxyfile through a runtime wrapper "
            "with DOT_NUM_THREADS=1 to avoid unrelated allocator exhaustion; the "
            "same Graphviz PDF is still rejected for its missing bounding box"
            if case_id == FENICS else None
        ),
        "runtime_thread_priority_window": (
            "LD_PRELOAD delays the existing uv_thread_setpriority handoff by 100 ms; "
            "the package source and test sequence are unchanged"
            if case_id == LUA_LUV else None
        ),
        "runtime_cpu_emulation": (
            "QEMU 10.0.13 qemu64 executes only blastn, blastp and tblastn in the disposable chroot"
            if case_id == BIOPYTHON else
            "QEMU 10.0.13 max,-fma,-bmi2 executes Go test binaries in the disposable chroot"
            if conditions.get("go_test_runtime") == "qemu10-no-fma-bmi2" else None
        ),
        "runtime_environment_perturbation": (
            f"experimental srand seed {MSOLVE_CHGVAR_SEED} for time-seeded msolve "
            "in diff_reals_dim0-chgvar.sh only; historical seed unknown"
            if case_id == MSOLVE else
            "Hypothesis experimental seed 136; terminate partial output lines after 5 s; "
            "retain original 9000 s inactivity threshold"
            if case_id == PYPPMD else
            "experimental Meson seed 146316 targeting basic=105 and closeWithActiveWindows=227"
            if case_id == GNOME_SHELL else
            f"zimcheck MALLOC_PERTURB_=159 (recorded); Meson seed 196588 and {stack_kib} KiB soft stack limit (experimental)"
            if shared_zim else
            "Perl srand(87) for test_hash_counter.t only; experimental seed, historical seed unknown"
            if case_id == JELLYFISH else
            "after the recorded top-level make failure, one forked fakeroot client "
            "maps its semaphore lookup to an existing SysV message-queue id; "
            "semaphore_up makes the real semop(1) return EINVAL and make's "
            "status 2 is preserved"
            if case_id == FENICS else None
        ),
        "runtime_test_order_adjustment": test_order_adjustment,
        "runtime_scheduler_probe": (
            {"test": "MPICH mpi_tests waitall, recorded second invocation only",
             "denied_rank": 2, "invocation": 2, "ranks": 4, "ptrace_scope": 1,
             "single_rank_denial": True,
             "staggered_launcher_start_seconds": 1,
             "openmpi_mpi_test_attempt_timeout_seconds": 120,
             "openmpi_mpi_test_max_attempts": 8,
             "result_source": "LD_PRELOAD fault injection at PTRACE_ATTACH",
             "non_target_ranks": "attach normally and exit at the recorded startup check"}
            if case_id == EZTRACE and side == "target" else
            {"binary": "qcontactmanager",
             "symbol": "QContactManager::fromUri",
             "call": 15,
             "bucket_formula": "((uint32_t)pointer >> 3) % 131",
             "target_bucket": "(bucket(hook_frame) + 78) % 131",
             "max_manager_constructions": 2048,
             "aslr": "disabled with setarch x86_64 -R",
             "test": "tst_QContactManager::signalEmission(mgr='memory')",
             "watchdog_seconds": 300}
            if case_id == QTPIM else
            {"test": "TestSendAlertDisconnected", "after_full_suite": True,
             "threads": [2] if runtime_profile == "auto" else [1, 2, 4, 8],
             "max_per_width": 8192 if runtime_profile == "auto" else 2048}
            if case_id == ALERTMANAGER and runtime_profile in ("auto", "join-scheduler-sweep") else
            {"child": "v2ray.test", "first_server_delay_ms": 4250, "stats_sender_pause_ms": 2750,
             "scenarios": ["TestCommanderStats", "TestDialV2Ray"]}
            if case_id == V2RAY_CORE else
            {"symbol": "QContactManager::fromUri", "delay_call": QTCONTACTS_DELAY_CALL,
             "delay_seconds": 310 if QTCONTACTS_DELAY_CALL else 0,
             "observed_signal_emission_calls": [46, 47, 48]}
            if case_id == QTCONTACTS else None
        ),
        "runtime_statistical_repetition": (
            None if case_id == DQLITE else
            {
                "test": "full-suite",
                "full_suite_runs": 1,
                "full_suite_repeats_if_passes": GNOME_SHELL_FULL_SUITE_REPEATS,
                "meson_seed": 146316,
                "recorded_close_with_active_windows_malloc_perturb": 227,
                "experimental_animation_slowdown_factor": GNOME_SHELL_SLOWDOWN_FACTOR,
            }
            if case_id == GNOME_SHELL else
            {
                "test": "recurrence-test",
                "full_suite_runs": 1,
                "targeted_max_runs": QTORGANIZER_TARGET_REPEATS,
                "target_test_function": "testCreateDailyEvent",
                "fresh_dbus_and_eds_per_run": True,
                "temporary_generated_ctest_wrapper": True,
                "view_start_worker_delay_ms": QTORGANIZER_VIEW_START_DELAY_MS,
            }
            if case_id == QTORGANIZER_EDS else None
        ),
        "runtime_aio_exhaustion": (
            {
                "test": "cluster/restart",
                "parameters": {"num_records": 993, "disk_mode": 0},
                "seed": DQLITE_RECORDED_SEED,
                "mechanism": (
                    "helper holds every free kernel AIO event (io_setup of "
                    "aio-max-nr - aio-nr) while the recorded Munit subtest runs; "
                    "slots are released before the full suite"
                ),
                "historical_trigger": (
                    "probeAsyncIO io_setup(1) EAGAIN -> raft_init fails -> "
                    "dqlite_node_create returns DQLITE_ERROR -> "
                    "test/lib/server.c:66 assertion"
                ),
                "target_attempts": DQLITE_AIO_TARGET_ATTEMPTS,
                "target_timeout_seconds": DQLITE_TARGET_TIMEOUT_SECONDS,
                "test_execution_serialized": True,
                "full_suite_runs": 1,
                "full_suite_timeout_seconds": DQLITE_FULL_SUITE_TIMEOUT_SECONDS,
            }
            if case_id == DQLITE else None
        ),
        "runtime_recipe_adjustment": recipe_adjustment,
        "runtime_dependency_resolution_adjustment": (
            "allow the frozen pkgconf provider to satisfy libdbus-1-dev and pkg-config"
            if case_id == GEIS else
            "expose /usr/include at /include for frozen gRPC's imported CMake target"
            if case_id == OPENTELEMETRY_CPP else None
        ),
        "runtime_build_assets": (
            f"GRUB UEFI input control {version}, original package check"
            if case_id == GRUB2_SIGNED and runtime_profile in {"grub-uefi-44", "grub-uefi-44-2"} else
            "focal-proposed arm64 UEFI 2.04-1ubuntu44.2 from ports.ubuntu.com, SHA256SUMS verified"
            if case_id == GRUB2_SIGNED and side == "source" else
            "frozen focal GRUB UEFI artifacts verified against SHA256SUMS"
            if case_id == GRUB2_SIGNED else None
        ),
    }
    if source_auto:
        # The settings schema is intentionally kept identical to an ordinary
        # target auto run. Only fields that describe helpers actually skipped
        # above become null, so pair_controls can detect the changed
        # conditions without treating every source auto run as a control.
        for key in (
            "runtime_aio_exhaustion",
            "runtime_cpu_emulation",
            "runtime_environment_perturbation",
            "runtime_scheduler_perturbation",
            "runtime_scheduler_probe",
            "runtime_source_patch",
            "runtime_statistical_repetition",
            "runtime_test_order_adjustment",
            "runtime_thread_priority_window",
        ):
            if key == "runtime_scheduler_perturbation" and (shared_layout or shared_output or shared_msolve):
                continue
            if key == "runtime_environment_perturbation" and (shared_zim or shared_msolve):
                continue
            if details.get(key) is not None:
                details[key] = None
    if native_probe:
        details = {key: val for key, val in details.items() if not key.startswith("runtime_")
                   or key in {"runtime_profile", "runtime_recipe_adjustment"}}
        if source_native:
            details["omitted_target_probe"] = "native source without target replay helpers or resource overrides"
    if case_id == "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d":
        details["temporary_filesystem"] = "runner default" if native_probe else "seeded ext4"
    if runtime_profile == "paired-native-tmpfs":
        details["build_tree_filesystem"] = {"type": "tmpfs", "size_limit_mib": 1024}
    if recorded_path:
        details["recorded_build_directory"] = tree_dir
        details["build_path_launcher_sha256"] = hashlib.sha256((runtime / "input/buildbench-path").read_bytes()).hexdigest()
    if meson_path:
        details["meson_launcher_sha256"] = {
            tool.name: hashlib.sha256(tool.read_bytes()).hexdigest()
            for tool in (runtime / "input/buildbench-buildd", runtime / "input/buildbench-runtime",
                         runtime / "input/buildbench-meson.py") if tool.is_file()}
    if use_tmpfs:
        details["temporary_filesystem"] = "tmpfs"
        details["omitted_target_probe"] = "native source with tmpfs instead of the target filesystem"
    if docs_environment:
        details["documentation_environment"] = docs_environment
    write_json(settings, details)
    build["jobs"] = jobs
    build["recipe"] = "input/" + Path(build["recipe"]).name
    manifest["patch_policy"]["allowed_paths"] = ["input/**"]
    write_json(runtime / "manifest.json", manifest)


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:4]), runtime_profile=os.environ.get("RUNTIME_PROFILE", "auto"),
            side=os.environ.get("BUILD_SIDE", "target"))


