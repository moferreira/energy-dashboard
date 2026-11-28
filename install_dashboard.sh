#!/bin/bash
# Deploy the static energy-dashboard frontend to Apache2's default document root.
set -euo pipefail

trap 'printf "ERROR: Dashboard installation failed at line %s.\n" "$LINENO" >&2' ERR

if [[ $EUID -ne 0 ]]; then
    echo "ERROR: Run this script as root." >&2
    exit 1
fi

SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/frontend"
WEB_ROOT=/var/www/html

if [[ ! -d "$WEB_ROOT" ]]; then
    echo "ERROR: Apache2 document root does not exist: $WEB_ROOT" >&2
    exit 1
fi

systemctl is-active --quiet apache2

# Stage only the public frontend files. Never copy Git metadata or secrets.
STAGE="$(mktemp -d "$WEB_ROOT/.energy-dashboard.XXXXXX")"
trap 'rm -rf -- "$STAGE"' EXIT

for file in dashboard.css index.html; do
    install -o root -g root -m 0644 "$SOURCE_DIR/$file" "$STAGE/$file"
done

# Publish CSS before the HTML entry point. Each rename is atomic.
for file in dashboard.css index.html; do
    mv -fT -- "$STAGE/$file" "$WEB_ROOT/$file"
done

# Check that Apache serves the installed files.
for file in index.html dashboard.css; do
    curl --noproxy '*' --fail --silent --show-error --max-time 10 \
        "http://127.0.0.1/$file" | cmp -s - "$WEB_ROOT/$file"
done

echo "=== Dashboard v0.1.1 installed successfully ==="
echo "Document root: $WEB_ROOT"
echo "Demo mode: simulated values only."
