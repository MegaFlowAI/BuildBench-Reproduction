#!/usr/bin/env bash
# Run this once per unpublished source version on its native Actions runner.
set -euo pipefail
recipe=$1
out=$2
plan=$(jq -ce --arg id "$recipe" '.[$id]' scripts/rebuild-pins.json)
arch=$(jq -r .arch <<< "$plan")
[[ $(dpkg --print-architecture) == "$arch" ]]
snapshot=https://snapshot.ubuntu.com/ubuntu/$(jq -r .snapshot <<< "$plan")
suite=$(jq -r .suite <<< "$plan")
source=$(jq -r .source <<< "$plan")
version=$(jq -r .version <<< "$plan")
binary_version=$(jq -r '.binary_version // .version' <<< "$plan")
jobs=$(jq -r .jobs <<< "$plan")
control=$(jq -r '.compiler_control // "default"' <<< "$plan")
proposed=none
if jq -e '.proposed == true' <<< "$plan" >/dev/null; then
    proposed=$suite-proposed
fi
if [[ ${REBUILD_PROFILE:-} == paired-builder-rebuild || ${REBUILD_PROFILE:-} == source-history-builder-rebuild ]]; then
    suite=$(jq -er '.alternate_builder.suite' <<< "$plan")
    if jq -e '.alternate_builder.snapshot' <<< "$plan" >/dev/null; then
        snapshot=https://snapshot.ubuntu.com/ubuntu/$(jq -er '.alternate_builder.snapshot' <<< "$plan")
        if jq -e '.alternate_builder.proposed' <<< "$plan" >/dev/null; then
            proposed=$suite-proposed
        fi
    else
        snapshot=https://ports.ubuntu.com/ubuntu-ports
    fi
    plan=$(jq -c 'del(.binary_sha256)' <<< "$plan")
    control=default
fi
case "$arch:$source:$control" in
    arm64:gcc-12:native-gcc12-c-cxx|arm64:gcc-14:native-gcc14-c-cxx|arm64:gcc-14:native-gcc14-matrix-c-cxx) ;;
    *:*:default|arm64:libunwind:-mno-outline-atomics|arm64:rocm-hipamd:-D__HIP_ENABLE_PCH=OFF|arm64:gcc-mingw-w64:strip-target-mbranch-protection-none) ;;
    *) echo "Unexpected dependency compiler control" >&2; exit 1 ;;
esac
keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg
mkdir -p "$out"
tmp=$(mktemp -d)
python3 scripts/rebuild_pins.py "$recipe" "$tmp/inputs" "${REBUILD_PROFILE:-}"
part=${GCC_CHECK_PART:-none}
if [[ "$control" == native-gcc14-matrix-c-cxx ]]; then
    [[ "$part" == compile || "$part" =~ ^(core|c|cxx)-(standard|ssp)$ ]]
    cp scripts/gcc_checks.sh "$tmp/inputs/"
    python3 scripts/gcc_checks.py drivers > "$tmp/inputs/vector-drivers"
    if [[ "$part" != compile ]]; then
        [[ "$GCC_TREE_SHA" =~ ^[a-f0-9]{64}$ ]]
        echo "$GCC_TREE_SHA  $RUNNER_TEMP/gcc-tree/tree.tar.zst" | sha256sum -c -
        cp "$RUNNER_TEMP/gcc-tree/tree.tar.zst" "$tmp/inputs/"
    fi
else
    [[ "$part" == none ]]
fi
if [[ "$proposed" != none ]]; then
    printf 'deb %s %s main universe\n' "$snapshot" "$proposed" > "$tmp/inputs/proposed.list"
fi
if [[ "$proposed" != none || "$control" == native-gcc12-c-cxx ]]; then
    jq -er '(.alternate_builder.packages // .builder_packages) | to_entries[] | "\(.key)=\(.value)"' \
        <<< "$plan" > "$tmp/inputs/proposed.pins"
fi
cd "$tmp"
cp inputs/SHA256SUMS "$out/source.sha256"
sudo apt-get -qq update
sudo apt-get install -qy --no-install-recommends mmdebstrap ubuntu-keyring
cat >inputs/build.sh <<'SH'
set -euo pipefail
cd /tmp/inputs
export DEBIAN_FRONTEND=noninteractive
extra=()
if [[ "$3" != none ]]; then
    cp proposed.list /etc/apt/sources.list.d/rebuild-proposed.list
    apt-get update
    extra=(-t "$3")
fi
if [[ -f proposed.pins ]]; then
    # build-dep accepts the preinstalled release libc even when the record
    # requires its proposed revision. Install the exact versions explicitly.
    mapfile -t pins < proposed.pins
    apt-get -y --no-install-recommends "${extra[@]}" install "${pins[@]}"
fi
apt-get -y --no-install-recommends --arch-only "${extra[@]}" build-dep ./*.dsc
if [[ "$2" == native-gcc*-c-cxx ]]; then
    # The fixincludes check uses autogen even when only the native
    # frontends are requested. It is absent in the minimal buildd image.
    apt-get -y --no-install-recommends install autogen gdb expect
    if [[ "$4" != none ]]; then apt-get -y --no-install-recommends install zstd; fi
    autogen --version
fi
if [[ -f proposed.pins ]]; then
    for pin in "${pins[@]}"; do
        actual=$(dpkg-query -W -f='${Version}' "${pin%%=*}")
        printf 'Builder pin %s=%s\n' "${pin%%=*}" "$actual"
        [[ "$actual" == "${pin#*=}" ]]
    done
fi
useradd -m builder
dpkg-query -W > /var/lib/build-packages.tsv
(. /etc/os-release; printf '%s\n' "$VERSION_CODENAME"; gcc -dumpfullversion) > /var/lib/actual-builder.txt
for file in *.dsc *.tar.*; do
    if [[ "$file" != tree.tar.zst ]]; then cp -- "$file" /home/builder/; fi
done
if [[ "$2" == native-gcc*-c-cxx ]]; then
    # GCC checks expect as the ordinary user before configure. Keep both
    # ends of each PTY in a private devpts instance inside the builder.
    mkdir -p /dev/pts
    mount -t devpts -o newinstance,ptmxmode=0666,mode=0620,gid=5 devpts /dev/pts
    trap 'umount /dev/pts' EXIT
    if [[ ! -L /dev/ptmx ]]; then
        mount --bind /dev/pts/ptmx /dev/ptmx
        trap 'umount /dev/ptmx; umount /dev/pts' EXIT
    fi
    runuser -u builder -- expect -c '
        if {[catch {spawn /bin/true; set status [wait]} why]} {
            puts stderr $why
            exit 1
        }
        exit [lindex $status 3]
    '
    # Exercise a real native debug session before an expensive GCC build.
    # Fail closed on a timeout, or if GDB cannot launch the program.
    runuser -u builder -- bash -ec '
        cd "$HOME"
        export DEBUGINFOD_URLS=""
        gdb --version
        echo "int main() { return 0; }" | g++ -g -x c++ - -o check-gdb
        timeout -k 5 45 gdb -nx -nw -quiet -batch -ex start -ex continue ./check-gdb \
            > check-gdb.log 2>&1 || { cat check-gdb.log; exit 1; }
        cat check-gdb.log
        grep -F "exited normally" check-gdb.log
    '
fi
runuser -u builder -- bash -ec '
    cd "$HOME"
    if [[ "$3" == none || "$3" == compile ]]; then
        dpkg-source -x ./*.dsc src
    else
        tar --zstd -xf /tmp/inputs/tree.tar.zst
    fi
    cd src
    if [[ "$2" == -mno-outline-atomics ]]; then
        # Inline atomics in this dependency only. The evaluated project runs in a separate job.
        export DEB_CFLAGS_APPEND="$2" DEB_CXXFLAGS_APPEND="$2"
        dpkg-buildflags --get CFLAGS | grep -F -- "$2"
    elif [[ "$2" == native-gcc*-c-cxx ]]; then
        # Use the original GCC packaging options for a single native build.
        # Keep checks enabled. Only C, C++ and their runtimes feed these builds.
        export DEB_BUILD_OPTIONS="nostrap nolang=ada,go,d,fortran,objc,m2,jit nonvptx nogcn"
        echo "$2 dependency build options: $DEB_BUILD_OPTIONS"
        export DEBUGINFOD_URLS=""
        # DejaGNU buffers the test summaries. Retain progress if a runner
        # reaches its limit, without terminating or replacing any test.
        (
            while sleep 180 >/dev/null 2>&1; do
                date -u
                ps -C gdb,runtest,expect -o pid,stat,etime,comm,wchan:24 || true
                find build -type f \( -name g++.log -o -name gcc.log -o -name libstdc++.log \) \
                    -mmin -5 -print -exec tail -n 2 {} \; | cut -c 1-200 || true
            done
        ) &
        monitor=$!
        trap "kill $monitor 2>/dev/null || true" EXIT
        df -h .
    elif [[ "$2" == strip-target-mbranch-protection-none ]]; then
        # debian/rules requests hardening=-all for MinGW target libraries.
        # Only ARM dpkg emits this negative switch, which xgcc cannot parse.
        # Check all host flags remain identical and the target loses exactly that token.
        host_options="hardening=+all,-format,-pie"
        target_options="hardening=-all qa=-bug-implicit-func,-elfpackagemetadata"
        bad=-mbranch-protection=none
        for flag in CFLAGS CPPFLAGS CXXFLAGS FCFLAGS FFLAGS LDFLAGS; do
            host=$(DEB_BUILD_MAINT_OPTIONS="$host_options" dpkg-buildflags --get "$flag")
            before=$(DEB_BUILD_MAINT_OPTIONS="$target_options" dpkg-buildflags --get "$flag")
            if [[ "$flag" == CFLAGS ]]; then
                [[ " $before " == *" $bad "* ]] || exit 1
            fi
            export "DEB_${flag}_STRIP=$bad"
            [[ "$host" == "$(DEB_BUILD_MAINT_OPTIONS="$host_options" dpkg-buildflags --get "$flag")" ]] || exit 1
            after=$(DEB_BUILD_MAINT_OPTIONS="$target_options" dpkg-buildflags --get "$flag")
            expected=()
            read -ra tokens <<< "$before"
            for token in "${tokens[@]}"; do
                if [[ "$token" != "$bad" ]]; then expected+=("$token"); fi
            done
            [[ "${expected[*]}" == "$after" ]] || exit 1
            echo "MinGW $flag host unchanged, target before: $before"
            echo "MinGW $flag target after: $after"
        done
    elif [[ "$2" == -D__HIP_ENABLE_PCH=OFF ]]; then
        # HIP exposes this option for building without the embedded device PCH.
        # Use the initial CMake cache only for this dependency build.
        export CMAKE_TOOLCHAIN_FILE="$HOME/hip-options.cmake"
        echo "set(__HIP_ENABLE_PCH OFF CACHE BOOL \"Build without embedded device PCH\")" > "$CMAKE_TOOLCHAIN_FILE"
    fi
    if [[ "$3" != none ]]; then
        bash /tmp/inputs/gcc_checks.sh "$3"
        exit 0
    fi
    if dpkg-buildpackage -B -us -uc -j"$1"; then
        :
    else
        status=$?
        # Keep the compiler probe diagnostic even if mmdebstrap removes the failed chroot.
        for file in build/*/*/libgcc/config.log; do
            [[ -f "$file" ]] || continue
            echo "=== $file ==="
            grep -F -B 4 -A 25 "checking for suffix of object files" "$file" || true
        done
        exit "$status"
    fi
    if [[ "$2" == -D__HIP_ENABLE_PCH=OFF ]]; then
        grep -Fx "__HIP_ENABLE_PCH:BOOL=OFF" obj-aarch64-linux-gnu/CMakeCache.txt
    fi
' -- "$1" "$2" "$4"
SH
builder=(mmdebstrap)
include=ca-certificates,fakeroot,passwd,util-linux
enter='chroot "$1"'
if [[ "$control" == native-gcc*-c-cxx ]]; then
    builder=(unshare --mount --propagation private mmdebstrap)
    include+=,mount
    # mmdebstrap presents a read-only procfs. GDB cannot place a breakpoint
    # in its own child there. Mount procfs for only this build's PID namespace.
    enter='unshare --mount --pid --fork --propagation private --mount-proc="$1/proc" chroot "$1"'
fi
sudo "${builder[@]}" --variant=buildd --include="$include" \
    --components=main,universe --architectures="$arch" --keyring="$keyring" \
    --aptopt='Acquire::Retries "4"' --aptopt='Acquire::Languages "none"' \
    --customize-hook="copy-in $tmp/inputs /tmp" \
    --customize-hook="$enter bash /tmp/inputs/build.sh $jobs $control $proposed $part" \
    "$suite" "$tmp/root" "$snapshot"
if [[ "$part" == compile ]]; then
    sudo cp root/home/builder/tree.tar.zst "$out/"
    sha256sum "$out/tree.tar.zst" | awk '{print "tree=" $1}' >> "$GITHUB_OUTPUT"
    exit 0
elif [[ "$part" != none ]]; then
    sudo cp -r root/home/builder/checks "$out/"
    printf '%s\n' "$GCC_TREE_SHA" | sudo tee "$out/checks/tree.sha256" >/dev/null
    if [[ "$part" != core-standard ]]; then exit 0; fi
fi
sudo cp root/var/lib/{build-packages.tsv,actual-builder.txt} "root/home/builder/${source}_${version}_${arch}."{buildinfo,changes} "$out/"
while read -r name; do
    sudo cp "root/home/builder/${name}_${binary_version}_${arch}.deb" "$out/"
done < <(jq -r '.pins[]' <<< "$plan")
(cd "$out" && sha256sum *.deb > packages.sha256)
if jq -e 'has("binary_sha256")' <<< "$plan" >/dev/null; then
    jq -r '.binary_sha256 | to_entries[] | "\(.value)  \(.key)"' <<< "$plan" |
        (cd "$out" && sha256sum --strict --check -)
fi
printf '%s\n' "$control" > "$out/compiler-control.txt"
if [[ "$control" == -D__HIP_ENABLE_PCH=OFF ]]; then
    sudo cp root/home/builder/hip-options.cmake "$out/"
fi
