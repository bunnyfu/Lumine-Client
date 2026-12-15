#!/usr/bin/env bash
# Client installation (macOS): run in Terminal from client/.
# Steps: prepare Python -> install Client -> check entry point -> check macOS permissions.
set -euo pipefail
APP_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
CACHE_DIR="$APP_DIR/.install-cache"
usage() {
    cat <<'USAGE'
Usage: bash client/install_macos.sh
Installs Python 3.11 and the client into client/.venv, then checks Screen Recording and
Accessibility permissions. System settings are only checked, never changed; follow the printed hints.
USAGE
}
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown option: $1 (use --help)" ;;
    esac
done
trap 'printf "Installation failed at line %s. Fix the error above and rerun install_macos.sh.\n" "$LINENO" >&2' ERR
[[ $(uname -s) == Darwin ]] || fail 'Run client/install_macos.sh on macOS. Use install.sh on Linux or install.ps1 on Windows.'
cd "$APP_DIR"

# Keep Python and download caches beside the project.
export UV_PYTHON_INSTALL_DIR="$CACHE_DIR/python"
export UV_MANAGED_PYTHON=1
export UV_CACHE_DIR="$CACHE_DIR/uv-cache"
export PIP_CACHE_DIR="$CACHE_DIR/pip"
export TMPDIR="$CACHE_DIR/tmp"
mkdir -p "$TMPDIR" "$UV_PYTHON_INSTALL_DIR" "$UV_CACHE_DIR" "$PIP_CACHE_DIR"

# 1/4 - Prepare Python
printf '[1/4] Preparing a macOS Python environment\n'
if [[ ! -e "$APP_DIR/.venv" ]]; then
    if command -v uv >/dev/null; then
        UV_BIN=$(command -v uv)
    else
        command -v curl >/dev/null || fail 'curl is needed to download uv. Install curl or uv, then rerun install_macos.sh.'
        curl --fail --location --retry 3 https://astral.sh/uv/install.sh -o "$CACHE_DIR/install-uv.sh"
        UV_INSTALL_DIR="$CACHE_DIR/uv" UV_NO_MODIFY_PATH=1 sh "$CACHE_DIR/install-uv.sh"
        UV_BIN="$CACHE_DIR/uv/uv"
    fi
    "$UV_BIN" venv --python 3.11 --seed "$APP_DIR/.venv"
fi
PYTHON="$APP_DIR/.venv/bin/python"
[[ -x "$PYTHON" ]] || fail 'client/.venv is not a macOS environment. Move it aside and rerun install_macos.sh.'
"$PYTHON" -c "import sys; assert sys.platform == 'darwin' and sys.version_info >= (3, 10), 'macOS Python 3.10+ required'"

# 2/4 - Install Client
printf '[2/4] Installing the client\n'
"$PYTHON" -m pip install --upgrade pip
"$PYTHON" -m pip install -e "$APP_DIR"

# 3/4 - Check the entry point
printf '[3/4] Checking the client entry point\n'
"$PYTHON" -m lumine2_client --help >/dev/null

# 4/4 - Check macOS permissions
# Screen Recording is needed for ScreenCaptureKit; Accessibility is needed to post input events.
printf '[4/4] Checking screen capture and input permissions\n'
WARNINGS=0
check_permission() {
    local label="$1" check="$2" help="$3"
    if "$PYTHON" -c "import sys; sys.exit(0 if $check else 1)" 2>/dev/null; then
        printf '  %s: granted\n' "$label"
    else
        printf 'WARNING: %s permission is missing. %s\n' "$label" "$help"
        WARNINGS=$((WARNINGS + 1))
    fi
}
check_permission "Screen Recording" \
    "import Quartz; Quartz.CGPreflightScreenCaptureAccess()" \
    "Open System Settings -> Privacy & Security -> Screen & System Audio Recording (Screen Recording on older macOS), enable Terminal (or the app running this client), then restart it."
check_permission "Accessibility" \
    "import ApplicationServices; ApplicationServices.AXIsProcessTrusted()" \
    "Open System Settings -> Privacy & Security -> Accessibility, enable Terminal (or the app running this client), then restart it."

if ((WARNINGS)); then
    printf 'Client installation complete, with %s permission warning(s) above.\n' "$WARNINGS"
else
    printf 'Client installation complete. Start Server and open your game.\n'
fi
cat <<'USAGE'
From client/:
  MODEL_API_URL=http://<server-address>:8000/v1/chat/completions \
    ./.venv/bin/python run.py --game wow_en --process-name "World of Warcraft" \
    --instruction "Progress through the main storyline" --max-steps 0
USAGE
