#!/usr/bin/env bash
# Rebuild unpublished native binaries from a signed, dated Ubuntu source index.
set -euo pipefail
[[ $(dpkg --print-architecture) == amd64 ]]
export DEBIAN_FRONTEND=noninteractive
snapshot=https://snapshot.ubuntu.com/ubuntu/20240814T031050Z
keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg
out=$1
mkdir -p "$out"
tmp=$(mktemp -d)
cd "$tmp"
get() {
    curl --fail --silent --show-error --location --retry 4 --max-time 180 "$snapshot/$1" -o "$2"
}
get dists/oracular-proposed/InRelease InRelease
gpgv --keyring "$keyring" InRelease
get dists/oracular-proposed/main/source/Sources.xz Sources.xz
mkdir inputs
python3 - <<'PY'
import hashlib, lzma, pathlib, re
path = pathlib.Path("Sources.xz")
checksum = hashlib.sha256(path.read_bytes()).hexdigest()
if not re.search(rf"^ {checksum}\s+{path.stat().st_size}\s+main/source/Sources.xz$",
                 pathlib.Path("InRelease").read_text(), re.MULTILINE):
    raise ValueError("Unsigned Sources index")
record, = [s for s in lzma.open(path, "rt").read().split("\n\n")
           if "Package: util-linux" in s.splitlines() and "Version: 2.39.3-9ubuntu10" in s.splitlines()]
entries = re.findall(r"^ ([a-f0-9]{64}) +\d+ (util-linux_[a-zA-Z0-9.+~-]+)$", record, re.MULTILINE)
if (len(entries) != 3 or ("f39e51f19b09d679909840be5ba368cfa253693b48a6cffdf499245d5be635ec",
                         "util-linux_2.39.3-9ubuntu10.dsc") not in entries):
    raise ValueError("Unexpected util-linux source record")
pathlib.Path("inputs/SHA256SUMS").write_text("".join(f"{h}  {f}\n" for h,f in entries))
PY
while read -r hash name; do
    get "pool/main/u/util-linux/$name" "inputs/$name"
done < inputs/SHA256SUMS
(cd inputs && sha256sum -c SHA256SUMS)
cp inputs/SHA256SUMS "$out/source.sha256"
sudo apt-get -qq update
sudo apt-get install -qy --no-install-recommends mmdebstrap ubuntu-keyring
cat >inputs/build.sh <<'SH'
set -euo pipefail
cd /tmp/inputs
export DEBIAN_FRONTEND=noninteractive
apt-get -y --no-install-recommends build-dep ./util-linux_2.39.3-9ubuntu10.dsc
dpkg-query -W > /tmp/build-packages.tsv
useradd -m builder
cp util-linux_* /home/builder/
runuser -u builder -- bash -ec '
    cd "$HOME"
    dpkg-source -x util-linux_2.39.3-9ubuntu10.dsc src
    cd src
    dpkg-buildpackage -B -us -uc -j4
'
SH
sudo mmdebstrap --variant=buildd --include=ca-certificates,fakeroot,passwd,util-linux \
    --components=main,universe --architectures=amd64 --keyring="$keyring" \
    --aptopt='Acquire::Retries "4"' --aptopt='Acquire::Languages "none"' \
    --customize-hook="copy-in $tmp/inputs /tmp" \
    --customize-hook='chroot "$1" bash /tmp/inputs/build.sh' \
    oracular "$tmp/root" "$snapshot"
sudo cp root/tmp/build-packages.tsv root/home/builder/util-linux_2.39.3-9ubuntu10_amd64.{buildinfo,changes} "$out/"
for name in bsdextrautils bsdutils libblkid-dev libblkid1 libfdisk1 libmount-dev libmount1 libsmartcols1 libuuid1 mount util-linux uuid-dev uuid-runtime; do
    sudo cp "root/home/builder/${name}_2.39.3-9ubuntu10_amd64.deb" "$out/"
done
(cd "$out" && sha256sum *.deb > packages.sha256)
