#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
runtime="${CADENCE_HOME:-$HOME/.cadence}/runtime"
uv="$runtime/tools/uv"

if [ "${1:-}" != --ensure-uv ]; then
    echo "Opening Cadence. Keep this window open while you work."
    python=$(command -v python3 || true)
    # Avoid the developer tools installation prompt on a new Mac.
    if [ "$python" = /usr/bin/python3 ] && [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
        python=
    fi
    if [ -n "$python" ] && "$python" -Es -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        exec "$python" -Es server.py --open
    fi
fi

# Fetch only the pinned uv executable, without changing the user's shell or PATH.
if [ ! -x "$uv" ]; then
    case "$(uname -s)-$(uname -m)" in
        Darwin-arm64)
            target=aarch64-apple-darwin
            hash=fd5de59c5e2bb987ee79ecfc4176973a0ad0befa8a8833e2dbf09a17678a6c21 ;;
        Darwin-x86_64)
            target=x86_64-apple-darwin
            hash=75e3ab5a3697d6dcc63c1a164d22e1737b7f3d14f81ee0a139eae6727f95def5 ;;
        Linux-x86_64)
            target=x86_64-unknown-linux-gnu
            hash=0bfe1e1319fcf977189b2cae1e39de6525f9412714a580b5c6d209d03e7dceab ;;
        Linux-aarch64)
            target=aarch64-unknown-linux-gnu
            hash=9c7ffc5ef480251577f6388ef1c09b5d717a61df5b23bdbd03ebf63ee9102767 ;;
        *) echo "Automatic setup needs a 64-bit Mac or Linux computer with an Intel, AMD or ARM processor." >&2; exit 1 ;;
    esac
    echo "Downloading the Cadence setup tool (uv)…"
    mkdir -p "$runtime/tools"
    temp=$(mktemp -d "$runtime/tools/setup.XXXXXXXX")
    trap 'rm -f "$temp/archive" "$temp/uv"; rmdir "$temp"' EXIT
    url="https://github.com/astral-sh/uv/releases/download/0.13.15/uv-$target.tar.gz"
    if command -v curl >/dev/null; then
        curl -qfsSL --proto '=https' --retry 2 --connect-timeout 20 --max-time 300 -o "$temp/archive" "$url"
    else
        wget -q --https-only -O "$temp/archive" "$url"
    fi
    if command -v sha256sum >/dev/null; then
        actual=$(sha256sum < "$temp/archive")
    else
        actual=$(shasum -a 256 < "$temp/archive")
    fi
    if [ "${actual%% *}" != "$hash" ]; then
        echo "The setup download could not be verified. Check your connection and try again." >&2
        exit 1
    fi
    tar -xzf "$temp/archive" -C "$temp" --strip-components=1 "uv-$target/uv"
    mv "$temp/uv" "$uv"
    rm -f "$temp/archive"
    rmdir "$temp"
    trap - EXIT
fi
[ "${1:-}" != --ensure-uv ] || exit 0
export UV_PYTHON_INSTALL_DIR="$runtime/python" UV_CACHE_DIR="$runtime/cache"
echo "Preparing Cadence’s copy of Python…"
exec "$uv" run --quiet --no-project --no-config --managed-python --python 3.12 python -Es server.py --open
