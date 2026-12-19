
#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------

DEV_INSTALL=false

if [[ "${1:-}" == "--dev" && $# -eq 1 ]]; then
    DEV_INSTALL=true
elif [[ $# -gt 0 ]]; then
    echo "Usage: $0 [--dev]"
    exit 1
fi

# ---------------------------------------------------------------------------
# Python prerequisites
# ---------------------------------------------------------------------------

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3.14 or newer is required."
    exit 1
fi

PYTHON_VERSION="$(python3 --version 2>&1)"

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 14) else 1)'; then
    echo "Configuration Engine requires Python 3.14 or newer."
    echo "Installed version: $PYTHON_VERSION"
    exit 1
fi

echo "Python: $PYTHON_VERSION"

# ---------------------------------------------------------------------------
# Virtual environment
# ---------------------------------------------------------------------------

VENV="$SCRIPT_DIR/.venv"
PYTHON="$VENV/bin/python"

if [[ -d "$VENV" ]]; then
    echo "Refreshing existing virtual environment..."

    if [[ -x "$PYTHON" ]] && "$PYTHON" --version >/dev/null 2>&1; then
        python3 -m venv --upgrade "$VENV"
    else
        echo "Existing virtual environment is unusable. Recreating it..."
        python3 -m venv --clear "$VENV"
    fi
else
    echo "Creating Python virtual environment..."
    python3 -m venv "$VENV"
fi

"$PYTHON" -m ensurepip --upgrade

if [[ ! -x "$PYTHON" ]] || ! "$PYTHON" --version >/dev/null 2>&1; then
    echo "Failed to create or repair the Python virtual environment."
    exit 1
fi

if ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 14) else 1)'; then
    echo "Virtual environment Python must be version 3.14 or newer."
    exit 1
fi

echo "Virtual environment ready."

# ---------------------------------------------------------------------------
# Install Configuration Engine
# ---------------------------------------------------------------------------

echo ""
echo "Installing Configuration Engine..."

if [[ "$DEV_INSTALL" == true ]]; then
    "$PYTHON" -m pip install -e ".[dev]"
else
    "$PYTHON" -m pip install -e .
fi

# ---------------------------------------------------------------------------
# Application icon
# ---------------------------------------------------------------------------

if [[ ! -f "$SCRIPT_DIR/configuration_engine.png" ]]; then
    if ! command -v magick >/dev/null 2>&1; then
        echo "ImageMagick is required to extract the application icon."
        exit 1
    fi

    magick "$SCRIPT_DIR/configuration_engine.ico[6]" \
        "$SCRIPT_DIR/configuration_engine.png"
fi

# ---------------------------------------------------------------------------
# Desktop integration
# ---------------------------------------------------------------------------

mkdir -p "$HOME/.local/share/icons" \
         "$HOME/.local/share/applications"

cp "$SCRIPT_DIR/configuration_engine.png" \
   "$HOME/.local/share/icons/configuration_engine.png"

cat > "$HOME/.local/share/applications/configuration-engine.desktop" <<DESKTOP
[Desktop Entry]
Version=1.0
Type=Application
Name=Configuration Engine
Comment=Device configuration management
Exec="$SCRIPT_DIR/run_ce.sh"
Path=$SCRIPT_DIR
Icon=$HOME/.local/share/icons/configuration_engine.png
Terminal=true
Categories=Utility;
DESKTOP

chmod +x "$HOME/.local/share/applications/configuration-engine.desktop"

DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"

if [[ -n "$DESKTOP_DIR" && -d "$DESKTOP_DIR" ]]; then
    cp "$HOME/.local/share/applications/configuration-engine.desktop" \
       "$DESKTOP_DIR/"

    chmod +x "$DESKTOP_DIR/configuration-engine.desktop"

    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_DIR/configuration-engine.desktop" \
            metadata::trusted true || \
            echo "Warning: Could not mark Desktop shortcut as trusted."
    fi
fi

echo ""
echo "Configuration Engine installation completed."
