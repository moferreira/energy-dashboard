#!/bin/bash
# Bootstrap energy-dashboard on a minimal Debian 13 system.
set -euo pipefail
trap 'printf "ERROR: Full installation failed at line %s.\n" "$LINENO" >&2' ERR

REPO=/root/energy-dashboard
REPO_URL=https://github.com/moferreira/energy-dashboard.git
RESTORE=""

usage() {
    echo "Usage: bash install.sh [--restore-config DIRECTORY]"
    echo "The optional directory must contain dashboard.json and mqtt_topics.json."
}

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    usage
    exit 0
fi
if [[ $# -ne 0 ]]; then
    if [[ $# -ne 2 || $1 != --restore-config ]]; then
        usage >&2
        exit 1
    fi
    RESTORE="$(realpath -e -- "$2")"
    if [[ ! -f "$RESTORE/dashboard.json" || ! -f "$RESTORE/mqtt_topics.json" ]]; then
        echo "ERROR: Both private configuration files are required." >&2
        exit 1
    fi
fi

if [[ $EUID -ne 0 ]]; then
    echo "ERROR: Run this script as root." >&2
    exit 1
fi
source /etc/os-release
if [[ ${ID:-} != debian || ${VERSION_ID:-} != 13 ]]; then
    echo "ERROR: This script requires Debian 13." >&2
    exit 1
fi

# Install runtime and deployment requirements, not development tools.
# Do not upgrade unrelated operating system packages.
echo "=== Installing system dependencies ==="
apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates git curl apache2 python3 python3-venv

echo "=== Preparing Apache2 ==="
apache2ctl configtest
systemctl enable --now apache2
systemctl is-active --quiet apache2

echo "=== Preparing dashboard repository ==="
if [[ -e "$REPO/.git" ]]; then
    origin="$(git -C "$REPO" remote get-url origin)"
    case "$origin" in
        "$REPO_URL"|https://github.com/moferreira/energy-dashboard|git@github.com:moferreira/energy-dashboard.git|ssh://git@github.com/moferreira/energy-dashboard.git) ;;
        *) echo "ERROR: Unexpected repository origin in $REPO." >&2; exit 1 ;;
    esac
    if [[ "$(git -C "$REPO" branch --show-current)" != main ]]; then
        echo "ERROR: The existing repository must be on main." >&2
        exit 1
    fi
    if [[ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]]; then
        echo "ERROR: The existing repository has local tracked changes." >&2
        exit 1
    fi
    # Public HTTPS access requires no GitHub credentials or SSH key.
    git -C "$REPO" pull --ff-only "$REPO_URL" main
else
    git clone --branch main --single-branch "$REPO_URL" "$REPO"
fi

echo "=== Preparing private configuration ==="
python3 - "$REPO" "$RESTORE" <<'PY'
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile
import warnings

repo = Path(sys.argv[1])
restore = Path(sys.argv[2]) if sys.argv[2] else None
directory = Path("/opt/energy-dashboard/config")
config = directory / "dashboard.json"
topics = directory / "mqtt_topics.json"
legacy = directory.parent / "privado" / "dashboard.json"
sys.path.insert(0, str(repo / "backend"))
from dashboard import load_config, Store


def write_private(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".setup-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def prepare():
    if restore is not None:
        if any(path.exists() or path.is_symlink() for path in (config, topics, legacy)):
            raise ValueError("Existing configuration found; restore is only allowed on a clean installation. Rerun without --restore-config to preserve it.")
        backup_config = restore / "dashboard.json"
        backup_topics = restore / "mqtt_topics.json"
        Store(load_config(backup_config), read_json(backup_topics))
        write_private(config, backup_config.read_bytes())
        write_private(topics, backup_topics.read_bytes())
        print("Private configuration restored.")
        return

    if not config.exists() and legacy.exists():
        print("Existing legacy configuration will be migrated by install_dashboard.sh.")
        return

    cfg = read_json(config if config.exists() else repo / "config/dashboard.json.example")
    broker = cfg["broker"]
    if isinstance(broker.get("host"), str) and broker["host"].strip():
        print("Existing broker configuration retained.")
        return

    # Read from the controlling terminal, not the script's standard input.
    # This also permits the bootstrap script to be invoked through a pipe.
    with open("/dev/tty", "r", encoding="utf-8") as terminal_in, \
         open("/dev/tty", "w", encoding="utf-8") as terminal_out:
        def ask(prompt):
            terminal_out.write(prompt)
            terminal_out.flush()
            answer = terminal_in.readline()
            if not answer:
                raise ValueError("Configuration input was cancelled.")
            return answer.strip()

        while True:
            host = ask("MQTT broker host: ")
            if host and not any(ch.isspace() for ch in host):
                break
        while True:
            tls = ask("Use TLS? [y/N]: ").lower()
            if tls in ("", "n", "no", "y", "yes"):
                tls = tls in ("y", "yes")
                break
        default_port = 8883 if tls else 1883
        while True:
            port = ask(f"MQTT broker port [{default_port}]: ")
            try:
                port = int(port or default_port)
                if 1 <= port <= 65535:
                    break
            except ValueError:
                pass
            terminal_out.write("Enter a port between 1 and 65535.\n")
        username = ask("MQTT username (blank for anonymous access): ")
        password = ""
        if username:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("MQTT password: ", stream=terminal_out)

    broker.update(host=host, port=port, username=username, password=password, tls=tls)
    write_private(config, (json.dumps(cfg, indent=2) + "\n").encode("utf-8"))
    print("Private broker configuration created.")


try:
    prepare()
except (OSError, ValueError, KeyError, TypeError, EOFError, getpass.GetPassWarning) as exc:
    # Do not print exception details that may contain private configuration data.
    if isinstance(exc, ValueError) and str(exc).startswith("Existing configuration found;"):
        print("ERROR: " + str(exc), file=sys.stderr)
    else:
        print("ERROR: Unable to prepare private configuration. Check backup files or use an interactive terminal.", file=sys.stderr)
    sys.exit(1)
PY

echo "=== Installing dashboard ==="
"$REPO/install_dashboard.sh"

# The existing installer verifies Apache/SSE, but intentionally allows the
# broker to be temporarily offline. Report the actual connection separately.
systemctl is-active --quiet energy-dashboard
echo "=== Checking MQTT connection ==="
python3 - <<'PY'
import json
import time
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
deadline = time.monotonic() + 15
connected = False
try:
    with opener.open("http://127.0.0.1/api/events", timeout=5) as response:
        while time.monotonic() < deadline:
            line = response.readline()
            if not line:
                break
            if line.startswith(b"data: "):
                connected = json.loads(line[6:]).get("mqtt_connected") is True
                if connected:
                    break
except (OSError, ValueError):
    pass
if connected:
    print("MQTT connection: OK")
else:
    print("WARNING: MQTT connection not confirmed. Check broker settings and journalctl -u energy-dashboard.")
PY

echo "=== Full dashboard installation completed ==="
echo "Repository: $REPO"
echo "Private settings: /opt/energy-dashboard/config"
echo "Dashboard: http://<VM-address>/"
