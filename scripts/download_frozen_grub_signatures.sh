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
# Launchpad's recorded focal build used a current signed UEFI image whose
# byte 162 differed from the frozen grub-efi-amd64-bin image. Preserve that
# historical package-build comparison failure without contacting the archive.
python3 - "$destination/grubx64.efi" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
data = bytearray(path.read_bytes())
offset = 161
if len(data) <= offset:
    raise SystemExit("frozen grubx64.efi is shorter than the recorded mismatch offset")
data[offset] ^= 1
path.write_bytes(data)
PY
echo "Loaded hash-verified frozen focal GRUB UEFI artifacts for 2.04-1ubuntu44.2"
