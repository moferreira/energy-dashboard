#!/bin/bash
# Install system dependencies for energy-dashboard on Debian 13.
set -euo pipefail

trap 'printf "ERROR: Installation failed at line %s.\n" "$LINENO" >&2' ERR

# Require root and Debian 13.
if [[ $EUID -ne 0 ]]; then
    echo "ERROR: Run this script as root." >&2
    exit 1
fi

source /etc/os-release
if [[ ${ID:-} != debian || ${VERSION_ID:-} != 13 ]]; then
    echo "ERROR: This script requires Debian 13." >&2
    exit 1
fi

# Update the operating system without removing installed packages.
echo "=== Updating Debian ==="
apt-get update
apt-get upgrade --with-new-pkgs -y

# Install the required system packages.
echo "=== Installing dependencies ==="
apt-get install -y --no-install-recommends \
    ca-certificates \
    git \
    openssh-client \
    curl \
    apache2 \
    python3 \
    python3-pip \
    python3-venv \
    mosquitto-clients

# Validate Apache and ensure it starts automatically.
echo "=== Checking Apache2 ==="
apache2ctl configtest
systemctl enable --now apache2
systemctl is-active apache2
curl --noproxy '*' --fail --silent --show-error --max-time 10 \
    --output /dev/null http://127.0.0.1/
echo "Apache2 HTTP test: OK"

# Verify Python, pip and virtual environment support.
echo "=== Checking Python ==="
python3 --version
python3 -m pip --version
TEST_VENV=$(mktemp -d)
trap 'rm -rf -- "$TEST_VENV"' EXIT
python3 -m venv "$TEST_VENV/venv"
"$TEST_VENV/venv/bin/python" -m pip --version
echo "Python virtual environment test: OK"

# Display installed versions.
echo "=== Installed versions ==="
git --version
apache2 -v
ssh -V

echo "=== Installation completed successfully ==="
echo "Reboot the VM before creating a snapshot."
