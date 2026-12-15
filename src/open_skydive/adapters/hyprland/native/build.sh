#!/usr/bin/env bash
set -euo pipefail

NATIVE_DIR="$(cd "$(dirname "$0")" && pwd)"
OUT_DIR="$(cd "$NATIVE_DIR/.." && pwd)"
GEN_DIR="$NATIVE_DIR/generated"
mkdir -p "$GEN_DIR"

for proto in wlr-screencopy-unstable-v1 wlr-virtual-pointer-unstable-v1 virtual-keyboard-unstable-v1; do
    wayland-scanner client-header "$NATIVE_DIR/protocols/$proto.xml" "$GEN_DIR/$proto-client-protocol.h"
    wayland-scanner private-code  "$NATIVE_DIR/protocols/$proto.xml" "$GEN_DIR/$proto-protocol.c"
done

"${CC:-cc}" -O2 -Wall -Wextra -I"$GEN_DIR" \
    "$NATIVE_DIR/hyprland_capture.c" \
    "$GEN_DIR/wlr-screencopy-unstable-v1-protocol.c" \
    -o "$OUT_DIR/dexter-hyprland-capture" -lwayland-client

"${CC:-cc}" -O2 -Wall -Wextra -I"$GEN_DIR" \
    "$NATIVE_DIR/hyprland_input.c" \
    "$GEN_DIR/wlr-virtual-pointer-unstable-v1-protocol.c" \
    "$GEN_DIR/virtual-keyboard-unstable-v1-protocol.c" \
    -o "$OUT_DIR/dexter-hyprland-input" -lwayland-client
