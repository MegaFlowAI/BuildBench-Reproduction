#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" != grub2-common || "${2:-}" != current ||
      "${3:-}" != grub2 || "${4:-}" != uefi ]]; then
    echo "unexpected grub2-signed download request" >&2
    exit 2
fi

asset_root=/usr/src/packages/SOURCES/buildbench-grub2-signed
destination=$2
mkdir -p "$destination"
cp "$asset_root/SHA256SUMS" "$destination/SHA256SUMS"
while IFS= read -r entry; do
    member=${entry#* }
    member=${member#\*}
    mkdir -p "$destination/$(dirname "$member")"
    cp "$asset_root/$member" "$destination/$member"
done < "$asset_root/SHA256SUMS"
(cd "$destination" && sha256sum --check --status SHA256SUMS)
echo "Loaded hash-verified frozen focal GRUB UEFI artifacts for 2.04-1ubuntu44.2"
