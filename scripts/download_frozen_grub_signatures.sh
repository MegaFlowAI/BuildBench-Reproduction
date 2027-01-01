#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" != grub2-common || "${2:-}" != current ||
      "${3:-}" != grub2 || "${4:-}" != uefi ]]; then
    echo "unexpected grub2-signed download request" >&2
    exit 2
fi

destination=$2
mkdir -p "$destination"
tar -xzf /usr/src/packages/SOURCES/buildbench-grub2-uefi.tar.gz -C "$destination"
(cd "$destination" && sha256sum --check --status SHA256SUMS)
echo "UEFI publication $(cat "$destination/version")"
case "$(dpkg --print-architecture)" in
    amd64) image=grubx64.efi; platform=x86_64-efi ;;
    arm64) image=grubaa64.efi; platform=arm64-efi ;;
    *) echo "Unsupported GRUB platform" >&2; exit 2 ;;
esac
sha256sum "$destination/$image" "/usr/lib/grub/$platform/monolithic/$image"
echo "Loaded hash-verified frozen focal GRUB UEFI artifacts"
