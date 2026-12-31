#!/usr/bin/env python3
"""Apply the recorded build invocation to a disposable OBS work directory."""

import hashlib
import json
import re
import shlex
import shutil
import sys
from pathlib import Path
from pilot import case_path, pilots


MLMMJ = "launchpad-questing-amd64-arm64-mlmmj-67f08081ad07"
HTML_XML_UTILS = "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84"
GRUB2_SIGNED = "launchpad-focal-arm64-amd64-grub2-signed-cfe07d1b84a1"
GIR2PAS = "launchpad-resolute-amd64-arm64-gir2pas-069f38ecdb7b"
SPHDE = "launchpad-resolute-amd64-arm64-sphde-591617b87ae9"
MSOLVE = "launchpad-noble-arm64-amd64-msolve-931635f4ebc2"
LIBCRCUTIL = "launchpad-plucky-arm64-amd64-libcrcutil-df3791b75863"
LIBGOVIRT = "launchpad-plucky-amd64-arm64-libgovirt-627f7c04c776"
QTCONTACTS = "launchpad-oracular-amd64-arm64-qtcontacts-sqlite-40ab5e5a848d"
PYTHON_INTBITSET = "launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446"
LUA_LUV = "launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8"
COWSQL = "launchpad-noble-arm64-amd64-cowsql-cfbcbf2fa889"
DNSCAP = "launchpad-resolute-arm64-amd64-dnscap-1198fcbd04b6"
QTORGANIZER_EDS = "launchpad-oracular-arm64-amd64-qtorganizer-eds-3a12a7097a09"
QTPIM = "launchpad-oracular-arm64-amd64-qtpim-opensource-src-2b5c2f205d2b"
JELLYFISH = "launchpad-noble-arm64-amd64-jellyfish-8dcccdb01571"
V2RAY_CORE = "launchpad-hirsute-arm64-amd64-golang-v2ray-core-3202fdcc8203"
LIBINSANE = "launchpad-focal-arm64-amd64-libinsane-d2cacbf5f310"
ZIM_TOOLS = "launchpad-noble-arm64-amd64-zim-tools-435516320f16"
DQLITE = "launchpad-oracular-arm64-amd64-dqlite-73a783215973"
GNOME_SHELL = "launchpad-oracular-arm64-amd64-gnome-shell-c7d8316b3552"
LIBMAUS2 = "launchpad-oracular-amd64-arm64-libmaus2-12ed4994dfc2"
LIBAPACHE2 = "launchpad-oracular-amd64-arm64-libapache2-mod-auth-openidc-c9b2ba1cd30f"
GEIS = "launchpad-plucky-arm64-amd64-geis-fd1a3919010f"
ALERTMANAGER = "launchpad-groovy-arm64-amd64-alertmanager-irc-relay-6dae554a134b"
BIOPYTHON = "launchpad-focal-arm64-amd64-python-biopython-46662840e6ac"
OPENTELEMETRY_CPP = "launchpad-plucky-arm64-amd64-opentelemetry-cpp-f8f80a84f833"
CONTAINERS_STORAGE = "launchpad-resolute-arm64-amd64-golang-github-containers-storage-be92af2ba501"
EZTRACE = "launchpad-noble-arm64-amd64-eztrace-6704f0f70e95"
INETUTILS = "launchpad-questing-arm64-amd64-inetutils-4a8b233bde7d"
FENICS = "launchpad-mantic-arm64-amd64-fenics-dolfinx-d7bc0ff9f8a5"
PYTHON_APT = "launchpad-plucky-arm64-amd64-python-apt-f8750ff50ddf"
RECEPTOR = "launchpad-noble-arm64-amd64-receptor-8f326a503236"
PYFFTW = "launchpad-focal-arm64-amd64-pyfftw-f9b533c96808"
URWID = "launchpad-noble-arm64-amd64-urwid-51226e8a6f4a"
GROOVY_PYTHON_CASES = {
    ALERTMANAGER,
    "launchpad-groovy-arm64-amd64-golang-github-mmcloughlin-avo-472bebf32a26",
}
GROOVY_PYTHON_VERSIONS = {
    "python3": "3.8.2-0ubuntu2",
    "python3-minimal": "3.8.2-0ubuntu2",
    "libpython3-stdlib": "3.8.2-0ubuntu2",
    "python3.8": "3.8.2-1ubuntu1",
    "python3.8-minimal": "3.8.2-1ubuntu1",
    "libpython3.8-stdlib": "3.8.2-1ubuntu1",
    "libpython3.8-minimal": "3.8.2-1ubuntu1",
}
ALERTMANAGER_PYTHON_VERSION = "3.8.5-1~20.04.2"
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


def cowsql_command(runtime, command):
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
                "ulimit -n 104 && cd /usr/src/packages/BUILD && "
                "env HOME=/sbuild-nonexistent LC_ALL=C.UTF-8 LANG=C.UTF-8 "
                "V=1 TERM=unknown APT_CONFIG=/var/lib/sbuild/apt.conf " + command
            ) + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def unprivileged_build_command(runtime, command, *, before_su=""):
    """Run a historical non-root build in OBS's normally root-owned source tree."""
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            + before_su +
            "chown -R abuild:abuild /usr/src/packages/BUILD\n"
            "chown abuild:abuild /usr/src/packages\n"
            "exec su -s /bin/sh abuild -c " + shlex.quote(
                "cd /usr/src/packages/BUILD && "
                "env HOME=/sbuild-nonexistent LC_ALL=C.UTF-8 LANG=C.UTF-8 " + command
            ) + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def urwid_test_order_command(runtime, command):
    """Use the module discovery order recorded in the official test log."""
    shutil.copyfile(Path(__file__).with_name("urwid_test_order.py"),
                    runtime / "input/sitecustomize.py")
    return "env PYTHONPATH=/usr/src/packages/SOURCES " + command


def dqlite_recorded_seed_command(runtime, command):
    """Use the recorded seed and print the failing node-init stage, if any."""
    shutil.copyfile(Path(__file__).with_name("dqlite_init_diagnostic.patch"),
                    runtime / "input/buildbench-dqlite-init.patch")
    compiler = runtime / "input/buildbench-dqlite-log-compiler"
    compiler.write_text(
        "#!/bin/sh\nset -eu\n"
        "case \"${1##*/}\" in\n"
        "  integration-test) exec \"$@\" --seed 3680394044 ;;\n"
        "  *) exec \"$@\" ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    compiler.chmod(0o755)
    helper = runtime / "input/buildbench-dqlite-runtime"
    helper.write_text(
        "#!/bin/sh\nset -eu\n"
        "patch -p0 --batch -i /usr/src/packages/SOURCES/buildbench-dqlite-init.patch\n"
        "export MAKEFLAGS=LOG_COMPILER=/usr/src/packages/SOURCES/buildbench-dqlite-log-compiler\n"
        "exec " + command + "\n",
        encoding="utf-8",
    )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-dqlite-runtime"


def mlmmj_command(runtime, command):
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "sed -i '/^ATF_TC_BODY(mod_get_addr_type, tc)/,/^ATF_TC_BODY(send_probe, tc)/"
            "s/struct ml ml;/struct ml ml = {.dir = \".\"};/' tests/mlmmj.c\n"
            "chown --reference=/usr/src/packages/BUILD /usr/src/packages\n"
            "exec runuser --user=abuild -- env HOME=/sbuild-nonexistent LANG=C.UTF-8 "
            "LC_ALL=C.UTF-8 V=1 TERM=unknown " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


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


def html_xml_utils_command(runtime, command):
    """Make the two recorded cexport LTO links overlap at the linker boundary."""
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            """#!/bin/sh
set -eu
tools=/tmp/buildbench-html-tools
barrier=/tmp/buildbench-cexport-link
mkdir -p "$tools" "$barrier"
cat >"$tools/gcc" <<'EOF'
#!/bin/sh
exec /usr/bin/gcc -B/tmp/buildbench-html-tools/ "$@"
EOF
cat >"$tools/ld" <<'EOF'
#!/bin/sh
set -eu
case " $* " in
  *" -o cexport "*)
    barrier=/tmp/buildbench-cexport-link
    if (set -C; : >"$barrier/first") 2>/dev/null; then
      echo "[buildbench-html] first cexport linker waiting for peer" >&2
      count=0
      while [ ! -e "$barrier/second" ] && [ "$count" -lt 1000 ]; do
        sleep 0.01
        count=$((count + 1))
      done
      echo "[buildbench-html] releasing first cexport linker" >&2
    else
      : >"$barrier/second"
      attempt=${BUILD_BENCH_ATTEMPT:-1}
      case "$attempt" in
        1) delay=0.010 ;; 2) delay=0.015 ;; 3) delay=0.020 ;;
        4) delay=0.025 ;; 5) delay=0.030 ;; 6) delay=0.035 ;;
        7) delay=0.040 ;; 8) delay=0.045 ;; 9) delay=0.050 ;;
        10) delay=0.060 ;; *) delay=0.030 ;;
      esac
      echo "[buildbench-html] second cexport linker delay ${delay}s on attempt $attempt" >&2
      sleep "$delay"
    fi
    ;;
esac
case "${0##*/}" in
  aarch64-linux-gnu-ld) exec /usr/bin/aarch64-linux-gnu-ld "$@" ;;
  *) exec /usr/bin/ld "$@" ;;
esac
EOF
chmod 755 "$tools/gcc" "$tools/ld"
ln -sf ld "$tools/aarch64-linux-gnu-ld"
exec env PATH="$tools:$PATH" """ + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def grub2_signed_command(runtime, command):
    """Load the frozen signed GRUB UEFI block instead of internal ftpmaster."""
    archive = runtime / "input/buildbench-grub2-uefi.tar.gz"
    if not archive.is_file() or archive.stat().st_size == 0:
        raise ValueError("Missing frozen GRUB UEFI signature archive")
    downloader = runtime / "input/buildbench-grub2-download-signed"
    shutil.copyfile(Path(__file__).with_name("download_frozen_grub_signatures.sh"), downloader)
    downloader.chmod(0o755)
    helper = runtime / "input/buildbench-runtime"
    with helper.open("x", encoding="utf-8") as script:
        script.write(
            "#!/bin/sh\nset -eu\n"
            "cp /usr/src/packages/SOURCES/buildbench-grub2-download-signed ./download-signed\n"
            "chmod 755 ./download-signed\n"
            "exec " + command + "\n"
        )
    helper.chmod(0o755)
    return "/usr/src/packages/SOURCES/buildbench-runtime"


def prepare(case_dir, runtime, settings):
    manifest = read_json(case_dir / "manifest.json")
    case_id = manifest["case_id"]
    build = manifest["build"]
    historical = read_json(Path("cases.json"))[case_id]
    jobs = historical["jobs"]
    if type(jobs) is not int or jobs < 1:
        raise ValueError("Invalid historical build parallelism")
    flags, command_source = build_flags(case_dir / "logs/target-failure.log", historical["mode"])
    command = shlex.join(["dpkg-buildpackage", *flags])
    bootstrap = []
    build_engine = None
    conditions = dict(historical.get("env") or {})
    if case_id == MLMMJ:
        bootstrap = ["libmd0", "libbsd0", "libpcre2-8-0"]
        build_engine = "none"
        # The test's child prints ml.dir on an expected error path without
        # initializing it. Keep shell metacharacters in a disposable helper,
        # not OBS's Substitute directive parser.
        command = mlmmj_command(runtime, command)
    elif case_id == LIBAPACHE2:
        bootstrap = ["libmd0"]
    elif case_id == HTML_XML_UTILS:
        bootstrap = ["coreutils-from-uutils", "rust-coreutils"]
        build_engine = "none"
        command = html_xml_utils_command(runtime, command)
    elif case_id == GRUB2_SIGNED:
        command = grub2_signed_command(runtime, command)
    elif case_id == LIBGOVIRT:
        command = libgovirt_command(runtime, command)
        conditions.update({"attempts": 1, "cpus": 1})
    elif case_id == QTCONTACTS:
        # --cpus is a CPU-time quota, not a two-core affinity. Keep the
        # recorded build parallelism while probing the unmodified test on
        # two specific cores.
        conditions.update(historical["variants"]["two-cpus"])
        conditions.pop("cpus", None)
        conditions["cpuset"] = "0-1"
    elif case_id == PYTHON_INTBITSET:
        # The exporter-added wget came from a newer Noble update and depends
        # on libssl3t64, while the recorded build used libssl3.  It is not a
        # source build dependency; use OBS's local native bootstrap instead.
        build_engine = "none"
    elif case_id == URWID:
        # Python 3.12 falls back to old_str_util.py; the recorded test order
        # leaves wide encoding active before test_escapes. Preserve that
        # discovery order without changing the package source or tests.
        command = urwid_test_order_command(runtime, command)
        conditions.update(historical["variants"]["historical-test-order"])
    elif case_id == JELLYFISH:
        # Run the unchanged Perl binding test as a normal build user, as on
        # Launchpad, while retaining the native bootstrap for this pool. The
        # original test has an unrecorded Perl random seed; seed 87 reproduced
        # the historical two assertions in five consecutive standalone runs.
        # Apply it only to that test, without editing the package source.
        build_engine = "none"
        (runtime / "input/BuildbenchJellyfishSeed.pm").write_text(
            "package BuildbenchJellyfishSeed;\n"
            "INIT { srand(87) if $0 =~ m{(?:^|/)test_hash_counter\\.t$}; }\n"
            "1;\n",
            encoding="utf-8",
        )
        command = unprivileged_build_command(
            runtime,
            "PERL5LIB=/usr/src/packages/SOURCES "
            "PERL5OPT=-MBuildbenchJellyfishSeed " + command,
        )
        conditions["build_user"] = "abuild"
    elif case_id in AMD64_NATIVE_BOOTSTRAP:
        build_engine = "none"
    elif conditions.get("go_test_runtime") == "qemu10-no-fma-bmi2":
        command = go_test_command(runtime, command)
    elif case_id == BIOPYTHON:
        command = biopython_blast_command(runtime, command)
    elif case_id == OPENTELEMETRY_CPP:
        # The frozen gRPC CMake export points to /include, which is absent in
        # the OBS chroot. Expose the existing headers at that recorded path.
        command = "ln -s /usr/include /include && " + command
    elif case_id in {CONTAINERS_STORAGE, EZTRACE, FENICS, PYTHON_APT}:
        # The shipped Go test skips TestStoreMultiList for a non-root build;
        # OpenMPI tests in eztrace and fenics need the original buildd user;
        # python-apt's regression test must see the original file permissions.
        command = unprivileged_build_command(
            runtime, command,
            before_su="rm -f /etc/apt/sources.list\n" if case_id == PYTHON_APT else "",
        )
        conditions["build_user"] = "abuild"
        if case_id == EZTRACE:
            # Probe the original PTRACE_ATTACH denial in a full package build.
            # One attempt avoids repeating multiple 1500-second CTest stalls.
            conditions.update({"timeout": 7200, "attempts": 1})
        elif case_id == FENICS:
            # The replay passes MPI tests but Graphviz/Doxygen generates an
            # invalid PDF before the historical fakeroot stage. Limit the
            # visible CPUs to reduce diagram-worker concurrency without
            # changing the source, tests, dependency lock, or package flags.
            conditions.update({"cpuset": "0-1", "attempts": 1, "timeout": 3600})
    elif case_id == LUA_LUV:
        # The recorded app-dynamic failure is a flaky thread/handle lifetime
        # race: two local attempts passed and the third aborted at the same
        # test where Launchpad received SIGSEGV.  Preserve the environment and
        # give the unmodified test enough runs to reproduce the recorded 139.
        command = lua_luv_command(runtime, command)
        conditions.update({
            "attempts": max(int(conditions.get("attempts", 1)), 10),
            "cpuset": "0-1",
        })
    elif case_id == COWSQL:
        command = cowsql_command(runtime, command)
        # Three independent replays at 104 hit the historical socket() assertion;
        # the previous 112 limit let the same integration test pass.
        conditions.update({"build_user": "abuild", "nofile": 104})
    elif case_id == DNSCAP:
        # The recorded failure is a race between the package's parallel
        # symlink-creating shell tests.  The catalogued single-CPU worker
        # profile suppressed it; test the pinned-three profile while retaining
        # the historical package parallelism and unmodified sources.
        conditions.update(historical["variants"]["pinned-three"])
    elif case_id == QTORGANIZER_EDS:
        # The official recurrence test loses an asynchronous EDS add event.
        # Check the catalogued single-CPU worker profile without changing the
        # test or the frozen package dependencies.
        conditions.update(historical["variants"]["single-cpu"])
    elif case_id == INETUTILS:
        command = unprivileged_build_command(runtime, command)
        conditions["build_user"] = "abuild"
        conditions.setdefault("sysctls", {})["net.ipv4.ping_group_range"] = "1 0"
    elif case_id == LIBMAUS2:
        command = (
            "mount -t tmpfs -o ro,nosuid,nodev,noexec historical-cache-mask "
            "/sys/devices/system/cpu/cpu0/cache && " + command
        )
        conditions.update({"mask_cpu_cache": True})
    elif case_id == SDPA:
        # OBS's debootstrap needs its fallback wget, but the recorded package
        # build did not have wget. Remove only its executable after bootstrap.
        command = "rm -f /usr/bin/wget && " + command
    if case_id == RECEPTOR:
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
    if case_id in {
        "launchpad-resolute-amd64-arm64-gtk3bindings-fa3384ba04fa",
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
    }:
        conditions["attempts"] = max(int(conditions.get("attempts", 1)), 5)
    if case_id == PYFFTW:
        conditions["attempts"] = max(int(conditions.get("attempts", 1)), 5)
    if case_id == JELLYFISH:
        conditions["attempts"] = 2
    if case_id == V2RAY_CORE:
        # Both historical socket failures can occur before the child process
        # listens; the tests only sleep two seconds after starting it. The
        # earlier GOMAXPROCS=2 probe passed six times. Run with Go's recorded
        # default scheduler and unchanged tests to check startup timing.
        conditions.update({"attempts": 3, "timeout": 2700})
    if case_id == LIBINSANE:
        # The official parallel link saw a partially written object.
        conditions.update({"cpus": 1, "attempts": 5, "timeout": 3600})
    if case_id == ZIM_TOOLS:
        # 2, 4, and 8 MiB stacks reproduced the recorded test_metadata
        # SIGSEGV; 8 MiB matched in three independent runs. The historical
        # log does not record its stack limit, so this pins the observed
        # failure condition without claiming the original limit was 8 MiB.
        conditions.update({"attempts": 1, "timeout": 3600,
                           "stack": 8 * 1024 * 1024,
                           "vars": {"MALLOC_PERTURB_": "159"}})
    if case_id == DQLITE:
        # Keep the recorded seed, unprivileged user, and frozen dependencies.
        # The diagnostic patch writes only when node initialization fails.
        command = dqlite_recorded_seed_command(runtime, command)
        command = unprivileged_build_command(runtime, command)
        conditions.update({"build_user": "abuild", "attempts": 3, "timeout": 3600})
    if case_id == GNOME_SHELL:
        # Meson recorded this allocator perturbation for the failing test.
        # Launchpad used an unprivileged buildd user for the D-Bus/Xvfb tests.
        command = unprivileged_build_command(runtime, command)
        conditions.update({"build_user": "abuild",
                           "vars": {"MALLOC_PERTURB_": "227"}, "attempts": 3})
    if case_id in {
        LIBGOVIRT,
        "launchpad-resolute-amd64-arm64-html-xml-utils-fe68b3f14b84",
    }:
        # Preserve recorded -j while emulating a single-CPU historical worker;
        # all three official failures are sensitive to parallel scheduling.
        conditions["cpus"] = 1
    if case_id == HTML_XML_UTILS:
        conditions.update({"cpus": 2, "attempts": 10})
    config = runtime / build["buildconfig"]
    config_text = config.read_text(encoding="utf-8").rstrip()
    if case_id == QTPIM:
        # OBS runs lintian only after dpkg-buildpackage succeeds. Its metadata
        # checks reject the frozen Launchpad .changes file even when every
        # package test passes. nochecks skips this OBS postbuild check for dsc
        # recipes; it does not add DEB_BUILD_OPTIONS=nocheck to the package.
        if config_text.count("\nMacros:") != 1:
            raise ValueError("Expected one Macros section in qtpim buildconfig")
        config_text = config_text.replace("\nMacros:", "\nBuildFlags: nochecks\nMacros:", 1)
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
        if case_id in AMD64_NATIVE_BOOTSTRAP else None
    )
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
    if (historical["mode"] == "-b" or case_id in ARCH_ONLY_RECIPE_CASES) and "fakeroot" in lock_packages and "fakeroot" not in bootstrap:
        # The recorded command requires fakeroot even when OBS's resolver
        # does not select it from the source's build dependencies.
        bootstrap.append("fakeroot")
    preferred = []
    ignored_indep = []
    recipe_adjustment = None
    if historical["mode"] == "-B":
        recipe = case_dir / build["recipe"]
        if not recipe.is_file():
            recipe = case_path(case_id) / build["recipe"]
        ignored_indep = independent_build_deps(recipe)
        if case_id in ARCH_ONLY_RECIPE_CASES:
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
    overrides = ["Substitute: dsc:build_cmd " + command]
    if bootstrap:
        overrides.append("Preinstall: " + " ".join(bootstrap))
        overrides.append("ExpandFlags: preinstallexpand")
    config.write_text("\n".join([*overrides, config_text, ""]), encoding="utf-8")
    pinned_versions = dict(historical["packages"])
    if case_id in GROOVY_PYTHON_CASES:
        # The frozen pool mixes pre-release Groovy's Python 3.8.2 and a
        # later 3.8.6 stack requiring libc 2.32, while this pool has 2.31.
        # Retain the coherent 3.8.2 set found in the adjacent Focal lock.
        pinned_versions.update(GROOVY_PYTHON_VERSIONS)
        if case_id == ALERTMANAGER:
            # Its newer libc6-dev explicitly Breaks python3.8 << 3.8.2-1+b1.
            # The archived 3.8.5 set keeps the 2.31 ABI and clears that Breaks.
            pinned_versions.update({name: ALERTMANAGER_PYTHON_VERSION for name in (
                "python3.8", "python3.8-minimal", "libpython3.8-stdlib", "libpython3.8-minimal")})
    discarded = select_historical_versions(
        runtime, runtime / build["dependency_lock"], build, pinned_versions,
    )
    write_json(settings, {
        "frozen_jobs": build["jobs"],
        "historical_jobs": jobs,
        "build_mode": historical["mode"],
        "build_command_source": command_source,
        "dpkg_buildpackage_arguments": flags,
        "bootstrap_preinstall": bootstrap,
        "build_engine_override": build_engine,
        "bootstrap_reason": bootstrap_reason,
        "reproduction_conditions": conditions,
        "omitted_nonhistorical_duplicates": discarded,
        "omitted_independent_build_deps": ignored_indep,
        "omitted_nonhistorical_fallback": omitted_fallback,
        "omitted_conflicting_provider": omitted_conflicting_provider,
        "runtime_source_patch": ("initialize ml.dir only in mod_get_addr_type ATF fixture"
                                 if case_id == MLMMJ else
                                 "log dqlite node initialization stage only on failure"
                                 if case_id == DQLITE else None),
        "runtime_scheduler_perturbation": (
            "LD_PRELOAD delays the second soup_server_listen_local call by 100 ms; "
            "this deterministically exposes the listener/client race recorded by Launchpad"
            if case_id == LIBGOVIRT else
            "gcc/ld wrappers synchronize the two existing cexport LTO links and sweep a "
            "recorded 10-60 ms scheduling window across attempts, without changing package sources"
            if case_id == HTML_XML_UTILS else None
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
        "runtime_scheduler_probe": (
            {"profile": "cpuset-0-1", "purpose": "unmodified Qt contact signal test scheduling probe"}
            if case_id == QTCONTACTS else None
        ),
        "runtime_recipe_adjustment": recipe_adjustment,
        "runtime_signature_assets": (
            {
                "asset": "grub2-focal-updates-uefi-2.04-1ubuntu44.tar.gz",
                "archive": "buildbench-grub2-uefi.tar.gz",
                "replaces": "./download-signed",
                "purpose": "use hash-verified frozen focal-updates GRUB UEFI signatures instead of ftpmaster.internal",
            }
            if case_id == GRUB2_SIGNED else None
        ),
        "runtime_dependency_resolution_adjustment": (
            "allow the frozen pkgconf provider to satisfy libdbus-1-dev and pkg-config"
            if case_id == GEIS else
            "expose /usr/include at /include for frozen gRPC's imported CMake target"
            if case_id == OPENTELEMETRY_CPP else None
        ),
    })
    build["jobs"] = jobs
    if case_id == GIR2PAS:
        # The historical build was stopped after 9000 seconds of silence in
        # help2man. The frozen validator's 14400-second absolute cap can run
        # past the hosted runner's lifetime without producing evidence.
        # Leave enough time for the preceding few seconds of compilation.
        build["timeout_seconds"] = 9060
    elif case_id == SPHDE:
        # Launchpad stopped the silent test after 9000 seconds; its total
        # build time was 9090 seconds. Keep the same test and leave a small
        # margin for the build steps before the stalled test starts.
        build["timeout_seconds"] = 9180
    elif case_id == MSOLVE:
        # The last official test output preceded the 9000-second idle kill by
        # about 103 seconds of build work. Allow that setup and a margin while
        # finishing before the hosted runner can disappear on a 4-hour wait.
        build["timeout_seconds"] = 9600
    elif case_id == LIBCRCUTIL:
        # Launchpad's build lasted 10524 seconds: roughly 1524 seconds before
        # its final benchmark row, then 9000 seconds without output. Keep the
        # unmodified benchmark and stop near that total to compare progress.
        build["timeout_seconds"] = 10560
    build["recipe"] = "input/" + Path(build["recipe"]).name
    manifest["patch_policy"]["allowed_paths"] = ["input/**"]
    write_json(runtime / "manifest.json", manifest)


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
