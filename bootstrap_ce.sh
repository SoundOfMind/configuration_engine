
#!/usr/bin/env bash

set -euo pipefail

echo ""
echo "Configuration Engine Installer"
echo "================================"
echo ""

# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------

DEV_INSTALL=false
BRANCH="main"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dev)
            DEV_INSTALL=true
            shift
            ;;
        --branch)
            if [[ $# -lt 2 || -z "$2" || "$2" == --* ]]; then
                echo "Error: --branch requires a branch name."
                exit 1
            fi
            BRANCH="$2"
            shift 2
            ;;
        *)
            echo "Usage: $0 [--dev] [--branch BRANCH]"
            exit 1
            ;;
    esac
done

# ---------------------------------------------------------------------------
# Prerequisites
# ---------------------------------------------------------------------------

if ! command -v git >/dev/null 2>&1; then
    echo "Git was not found."
    echo "Install Git and run this installer again."
    exit 1
fi

echo "Git:    $(command -v git)"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3.14 or newer is required."
    exit 1
fi

PYTHON_VERSION="$(python3 --version 2>&1)"

if [[ ! "$PYTHON_VERSION" =~ ^Python[[:space:]]+([0-9]+)\.([0-9]+) ]]; then
    echo "Unable to determine the Python version."
    exit 1
fi

PYTHON_MAJOR="${BASH_REMATCH[1]}"
PYTHON_MINOR="${BASH_REMATCH[2]}"

if (( PYTHON_MAJOR < 3 || (PYTHON_MAJOR == 3 && PYTHON_MINOR < 14) )); then
    echo "Configuration Engine requires Python 3.14 or newer."
    echo "Installed version: $PYTHON_VERSION"
    exit 1
fi

echo "Python: $PYTHON_VERSION"

echo ""
echo "Prerequisite check passed."

# ---------------------------------------------------------------------------
# Installation location
# ---------------------------------------------------------------------------

INSTALL_PARENT="$(pwd -P)"
HOME_DIRECTORY="$(cd -- "$HOME" && pwd -P)"

echo ""
echo "Installation parent:"
echo "  $INSTALL_PARENT"

# Require the installation parent to be inside the user's home directory.
if [[ "$INSTALL_PARENT" != "$HOME_DIRECTORY" &&
      "$INSTALL_PARENT" != "$HOME_DIRECTORY/"* ]]; then
    echo ""
    echo "Installation location is not permitted."
    echo "Configuration Engine must be installed inside your home directory."
    exit 1
fi

if [[ ! -w "$INSTALL_PARENT" ]]; then
    echo ""
    echo "Installation directory is not writable:"
    echo "  $INSTALL_PARENT"
    exit 1
fi

REPOSITORY_PATH="$INSTALL_PARENT/configuration_engine"

# Reject existing directories, files, and symbolic links.
if [[ -e "$REPOSITORY_PATH" || -L "$REPOSITORY_PATH" ]]; then
    echo ""
    echo "The target already exists:"
    echo "  $REPOSITORY_PATH"
    echo "Choose another installation parent."
    exit 1
fi

echo ""
echo "Target repository:"
echo "  $REPOSITORY_PATH"

# ---------------------------------------------------------------------------
# Clone repository
# ---------------------------------------------------------------------------

echo ""
echo "Cloning Configuration Engine..."

git clone --branch "$BRANCH" \
    https://github.com/SoundOfMind/configuration_engine.git \
    "$REPOSITORY_PATH"

# ---------------------------------------------------------------------------
# Install application
# ---------------------------------------------------------------------------

echo ""
echo "Installing Configuration Engine..."

if [[ "$DEV_INSTALL" == true ]]; then
    bash "$REPOSITORY_PATH/install_ce.sh" --dev
else
    bash "$REPOSITORY_PATH/install_ce.sh"
fi

echo ""
echo "Configuration Engine installed successfully."
echo ""
