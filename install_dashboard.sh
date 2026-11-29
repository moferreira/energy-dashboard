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
TOPICS="$APP/config/mqtt_topics.json"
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

if [[ ! -e "$TOPICS" ]]; then
    install -o root -g energy-dashboard -m 0640 "$REPO/config/mqtt_topics.json.example" "$TOPICS"
    echo "MQTT mapping created: $TOPICS"
fi
chown root:energy-dashboard "$TOPICS"
chmod 0640 "$TOPICS"

if [[ ! -e "$CONFIG" ]]; then
    install -o root -g energy-dashboard -m 0640 "$REPO/config/dashboard.json.example" "$CONFIG"
    echo "Private configuration created: $CONFIG"
    echo "Edit broker.host and other settings, then run this script again."
    echo "The existing web page has not been changed."
    exit 0
fi
chown root:energy-dashboard "$CONFIG"
chmod 0640 "$CONFIG"

# Run tests before migrating the local mapping and validating the deployment.
PYTHONPATH="$REPO/backend" python3 -m unittest discover -s "$REPO/tests" -v
python3 "$REPO/backend/migrate_topics.py" "$TOPICS" "$REPO/config/mqtt_topics.json.example"
python3 "$REPO/backend/migrate_config.py" "$CONFIG" "$REPO/config/dashboard.json.example"
python3 "$REPO/backend/dashboard.py" --config "$CONFIG" --topics "$TOPICS" --check-config

# Remove obsolete mapping options after validation; retain a protected backup.
python3 - "$CONFIG" <<'PY'
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

path = Path(sys.argv[1])
with path.open(encoding="utf-8") as stream:
    cfg = json.load(stream)
legacy = {"topic_prefix", "extra_topics", "derive_solaredge_ac", "derive_victron_dc"}
if legacy.intersection(cfg):
    backup = path.with_name("dashboard.json.pre-v0.4")
    if not backup.exists():
        with backup.open("xb") as target, path.open("rb") as source:
            os.fchmod(target.fileno(), 0o600)
            shutil.copyfileobj(source, target)
    if cfg.get("derive_solaredge_ac") or cfg.get("derive_victron_dc") or any(cfg.get("extra_topics", {}).values()):
        print("NOTICE: Previous custom topic options are in the protected backup; review mqtt_topics.json.")
    for key in legacy:
        cfg.pop(key, None)
    stat = path.stat()
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".dashboard-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(cfg, stream, indent=2)
            stream.write("\n")
            os.fchown(stream.fileno(), stat.st_uid, stat.st_gid)
            os.fchmod(stream.fileno(), 0o640)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    print("Obsolete configuration options removed; previous configuration retained.")
PY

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
echo "=== Dashboard v0.9.14 installed successfully ==="
echo "MQTT service: energy-dashboard.service"
echo "Private configuration: $CONFIG"
echo "MQTT mapping: $TOPICS"
