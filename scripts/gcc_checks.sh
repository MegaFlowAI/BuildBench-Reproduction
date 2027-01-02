#!/usr/bin/env bash
# All operations below run as the ordinary builder inside the pinned chroot.
set -euo pipefail
part=$1
export DEB_BUILD_OPTIONS="$DEB_BUILD_OPTIONS parallel=4"
if [[ "$part" == compile ]]; then
    debian/rules pre-build control
    make -j4 -f debian/rules2 stamps/05-build-stamp
    test -f stamps/05-build-stamp
    test ! -e stamps/06-check-stamp
    sha256sum build/gcc/{xgcc,xg++,cc1,cc1plus} > ../compiler.sha256
    cp /var/lib/build-packages.tsv ../build-packages.tsv
    cd ..
    tar --format=posix -cf - src compiler.sha256 build-packages.tsv |
        zstd -T4 -4 -o tree.tar.zst
    exit 0
fi

cmp /var/lib/build-packages.tsv ../build-packages.tsv
sha256sum -c ../compiler.sha256
test ! -e stamps/06-check-stamp
case "$part" in
    *-standard) board=unix ;;
    *-ssp) board=unix/-fno-stack-protector ;;
    *) exit 1 ;;
esac
mkdir ../checks
cp ../compiler.sha256 ../build-packages.tsv ../checks/
group=${part%-*}
drivers=$(cat /tmp/inputs/vector-drivers)
case "$group" in
    core)
        # This is the complement of the two explicitly dispatched driver
        # lists. No result can be published without both lists on both boards.
        cat > ../core-runtest <<'DRIVER'
#!/bin/sh
exec /usr/bin/runtest "$@" --ignore "$(cat /tmp/inputs/vector-drivers)"
DRIVER
        chmod +x ../core-runtest
        make -f debian/rules2 check NJOBS_TESTS=-j4 RUNTEST="$HOME/core-runtest" \
            RUNTESTFLAGS="RUNTESTFLAGS=--target_board=$board"
        test -f stamps/06-check-stamp
        cp test-summary ../checks/
        tools=(gcc g++)
        ;;
    c|cxx)
        if [[ "$group" == c ]]; then tool=gcc; else tool=g++; fi
        # Match the environment of Debian's check target for these tests.
        ln -sf gcc build/prev-gcc
        ln -sf aarch64-linux-gnu build/prev-aarch64-linux-gnu
        export EXTRA_TEST_PFLAGS=-g0 DEJAGNU_TIMEOUT=300 DEB_GCC_NO_O3=1
        export PATH="$PWD/bin:/usr/lib/gcc/bin:$PATH" LOCPATH="$PWD/locales"
        DEB_BUILD_OPTIONS="$DEB_BUILD_OPTIONS gcc-ice=nodump,norepro" \
            make -j4 -C build/gcc "check-$tool" RUNTESTFLAGS="--target_board=$board $drivers"
        tools=("$tool")
        ;;
    *) exit 1 ;;
esac
for tool in "${tools[@]}"; do
    cp "build/gcc/testsuite/$tool/$tool.sum" ../checks/
done
sha256sum -c ../compiler.sha256
if [[ "$part" == core-standard ]]; then
    # Only this job creates candidate packages. The downstream join checks
    # all six raw summaries and the immutable tree hash before releasing pins.
    before=$(stat -c '%y' stamps/05-build-stamp)
    dpkg-buildpackage -B -nc -us -uc -j4
    [[ "$before" == "$(stat -c '%y' stamps/05-build-stamp)" ]]
fi
