#!/bin/sh
# Write the dock chip's firmware with Sipeed's own driver. Runs on the KVM as root.
#   dock_firmware.sh status
#   dock_firmware.sh stock              Sipeed's file, as installed on the KVM
#   dock_firmware.sh write CRC < FILE   another image; CRC is what the chip must report
#
# The chip checks itself after writing. A failed write is repeated, and if it keeps
# failing the stock image goes back. The new firmware runs after the next redock.
set -eu

proc=/proc/lt7911_info/fw_update
# The kernel looks here before /lib/firmware, so Sipeed's file is never touched.
override=/lib/firmware/updates/Lontium/lt7911exc_fw.bin

flash() {
  for try in 1 2 3 4; do
    echo start > "$proc" 2>/dev/null || true
    i=0
    while [ $i -lt 60 ]; do
      state=$(cat "$proc")
      case "$state" in *state=done* | *state=error*) break ;; esac
      sleep 1
      i=$((i + 1))
    done
    echo "write $try: $state"
    case "$state" in *state=done*) return 0 ;; esac
    sleep 1
  done
  return 1
}

stock() {
  rm -f "$override"
  flash || { echo "the stock image could not be written; run this again, do not redock" >&2; exit 1; }
}

case "${1:-}" in
  status)
    cat "$proc"
    if [ -e "$override" ]; then echo "next write: modified image"; else echo "next write: stock"; fi
    ;;
  stock)
    stock
    ;;
  write)
    crc=${2:?CRC missing}
    mkdir -p "$(dirname "$override")"
    cat > "$override"
    sync
    if ! flash || ! grep -q "crc_actual=0x$crc" "$proc"; then
      echo "writing failed, putting the stock image back" >&2
      stock
      exit 1
    fi
    ;;
  *)
    sed -n '2,5p' "$0" >&2
    exit 2
    ;;
esac
