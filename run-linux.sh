#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

HYPR_DIR="$ROOT/src/open_skydive/adapters/hyprland"
if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
    if [[ ! -x "$HYPR_DIR/dexter-hyprland-capture" || ! -x "$HYPR_DIR/dexter-hyprland-input" ]]; then
        echo "Building native Hyprland Wayland helpers..."
        "$HYPR_DIR/native/build.sh"
    fi
fi

if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "Created .env from .env.example."
    echo "Fill in OPENAI_BASE_URL, OPENAI_API_KEY and OPENAI_MODEL in $ROOT/.env, then run this script again."
    exit 1
fi

DEXTER_PID=""
cleanup() {
    if [[ -n "$DEXTER_PID" ]] && kill -0 "$DEXTER_PID" 2>/dev/null; then
        echo "Stopping dexter-server (pid $DEXTER_PID)..."
        kill "$DEXTER_PID" 2>/dev/null || true
        wait "$DEXTER_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

if ! ss -tln 2>/dev/null | grep -q ':8765 '; then
    echo "Starting dexter-server on cuda:0 (ws://127.0.0.1:8765/ws)..."
    (
        cd "$ROOT/dexter/src/server"
        exec uv run dexter-server serve --host 127.0.0.1 --port 8765 --device cuda:0
    ) &
    DEXTER_PID=$!

    for _ in $(seq 1 120); do
        if ! kill -0 "$DEXTER_PID" 2>/dev/null; then
            echo "dexter-server exited unexpectedly!" >&2
            exit 1
        fi
        if ss -tln 2>/dev/null | grep -q ':8765 '; then
            echo "dexter-server is listening on 127.0.0.1:8765"
            break
        fi
        sleep 1
    done
fi

echo "Starting OpenSkydive..."
exec uv run open-skydive
