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
jobs=$(jq -r .jobs <<< "$plan")
control=$(jq -r '.compiler_control // "default"' <<< "$plan")
[[ "$control" == default || ("$control" == -mno-outline-atomics && "$arch" == arm64 && "$source" == libunwind) ]]
keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg
mkdir -p "$out"
tmp=$(mktemp -d)
python3 scripts/rebuild_pins.py "$recipe" "$tmp/inputs"
cd "$tmp"
cp inputs/SHA256SUMS "$out/source.sha256"
sudo apt-get -qq update
sudo apt-get install -qy --no-install-recommends mmdebstrap ubuntu-keyring
cat >inputs/build.sh <<'SH'
set -euo pipefail
cd /tmp/inputs
export DEBIAN_FRONTEND=noninteractive
apt-get -y --no-install-recommends --arch-only build-dep ./*.dsc
useradd -m builder
dpkg-query -W > /var/lib/build-packages.tsv
cp -- *.dsc *.tar.* /home/builder/
runuser -u builder -- bash -ec '
    cd "$HOME"
    dpkg-source -x ./*.dsc src
    cd src
    if [[ "$2" != default ]]; then
        # Inline atomics in this dependency only. The evaluated project runs in a separate job.
        export DEB_CFLAGS_APPEND="$2" DEB_CXXFLAGS_APPEND="$2"
        dpkg-buildflags --get CFLAGS | grep -F -- "$2"
    fi
    dpkg-buildpackage -B -us -uc -j"$1"
' -- "$1" "$2"
SH
sudo mmdebstrap --variant=buildd --include=ca-certificates,fakeroot,passwd,util-linux \
    --components=main,universe --architectures="$arch" --keyring="$keyring" \
    --aptopt='Acquire::Retries "4"' --aptopt='Acquire::Languages "none"' \
    --customize-hook="copy-in $tmp/inputs /tmp" \
    --customize-hook="chroot \"\$1\" bash /tmp/inputs/build.sh $jobs $control" \
    "$suite" "$tmp/root" "$snapshot"
sudo cp root/var/lib/build-packages.tsv "root/home/builder/${source}_${version}_${arch}."{buildinfo,changes} "$out/"
while read -r name; do
    sudo cp "root/home/builder/${name}_${version}_${arch}.deb" "$out/"
done < <(jq -r '.pins[]' <<< "$plan")
(cd "$out" && sha256sum *.deb > packages.sha256)
printf '%s\n' "$control" > "$out/compiler-control.txt"
