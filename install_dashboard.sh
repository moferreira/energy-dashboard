#!/bin/bash
# Install the dashboard backend and publish only public frontend files.
set -euo pipefail
trap 'printf "ERROR: Dashboard installation failed at line %s.\n" "$LINENO" >&2' ERR

if [[ $EUID -ne 0 ]]; then
    echo "ERROR: Run this script as root." >&2
    exit 1
fi

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP=/opt/energy-dashboard
WEB_ROOT=/var/www/html
CONFIG="$APP/config/dashboard.json"
LEGACY_CONFIG="$APP/privado/dashboard.json"

if [[ ! -d "$WEB_ROOT" ]]; then
    echo "ERROR: Apache2 document root does not exist: $WEB_ROOT" >&2
    exit 1
fi
systemctl is-active --quiet apache2

# First invocation prepares the private configuration without replacing the page.
if ! id energy-dashboard >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /nonexistent \
        --shell /usr/sbin/nologin energy-dashboard
fi
install -d -o root -g root -m 0755 "$APP"
install -d -o root -g energy-dashboard -m 0750 "$APP/config"

# Preserve existing credentials when upgrading from the previous directory layout.
# Retain the old file for rollback; never replace an existing configuration.
if [[ ! -e "$CONFIG" && -f "$LEGACY_CONFIG" ]]; then
    install -o root -g energy-dashboard -m 0640 "$LEGACY_CONFIG" "$CONFIG"
    echo "Existing configuration migrated to: $CONFIG"
    echo "Previous configuration retained for rollback."
elif [[ -f "$LEGACY_CONFIG" && -f "$CONFIG" ]] && ! cmp -s "$LEGACY_CONFIG" "$CONFIG"; then
    echo "NOTICE: Both configuration files exist and differ. Using $CONFIG."
fi

if [[ ! -e "$CONFIG" ]]; then
    install -o root -g energy-dashboard -m 0640 "$REPO/config/dashboard.json.example" "$CONFIG"
    echo "Private configuration created: $CONFIG"
    echo "Edit broker.host and other settings, then run this script again."
    echo "The existing web page has not been changed."
    exit 0
fi
chown root:energy-dashboard "$CONFIG"
chmod 0640 "$CONFIG"

# Validate configuration and run the unit tests before changing the deployment.
python3 "$REPO/backend/dashboard.py" --config "$CONFIG" --check-config
PYTHONPATH="$REPO/backend" python3 -m unittest discover -s "$REPO/tests" -v

install -o root -g root -m 0644 "$REPO/backend/dashboard.py" "$APP/dashboard.py"
install -o root -g root -m 0644 "$REPO/backend/requirements.txt" "$APP/requirements.txt"
if [[ ! -x "$APP/venv/bin/python" ]]; then
    python3 -m venv "$APP/venv"
fi
"$APP/venv/bin/python" -m pip install --disable-pip-version-check -r "$APP/requirements.txt"

install -o root -g root -m 0644 "$REPO/config/energy-dashboard.service" /etc/systemd/system/energy-dashboard.service
systemctl daemon-reload
systemctl enable energy-dashboard.service
systemctl restart energy-dashboard.service

# Wait for the loopback HTTP server; MQTT does not have to be online yet.
for attempt in {1..15}; do
    if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8765/health >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8765/health

a2enmod proxy proxy_http
install -o root -g root -m 0644 "$REPO/config/apache2.conf" /etc/apache2/conf-available/energy-dashboard.conf
a2enconf energy-dashboard
apache2ctl configtest
systemctl reload apache2

# Verify that SSE actually reaches a client through Apache.
python3 - <<'PY'
import json
import urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open("http://127.0.0.1/api/events", timeout=10) as response:
    if response.headers.get_content_type() != "text/event-stream":
        raise RuntimeError("Invalid SSE response type")
    line = response.readline().decode()
    if not line.startswith("data: "):
        raise RuntimeError("Missing SSE event")
    assert "mqtt_connected" in json.loads(line[6:])
print("Apache SSE test: OK")
PY

# Stage only the public files, then replace the entry point last.
STAGE="$(mktemp -d "$WEB_ROOT/.energy-dashboard.XXXXXX")"
trap 'rm -rf -- "$STAGE"' EXIT
for file in dashboard.css dashboard.js index.html; do
    install -o root -g root -m 0644 "$REPO/frontend/$file" "$STAGE/$file"
done
for file in dashboard.css dashboard.js index.html; do
    mv -fT -- "$STAGE/$file" "$WEB_ROOT/$file"
done
for file in index.html dashboard.css dashboard.js; do
    curl --noproxy '*' --fail --silent --show-error --max-time 10 \
        "http://127.0.0.1/$file" | cmp -s - "$WEB_ROOT/$file"
done
echo "=== Dashboard v0.3.1 installed successfully ==="
echo "MQTT service: energy-dashboard.service"
echo "Private configuration: $CONFIG"
