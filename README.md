# energy-dashboard

Read-only, real-time solar energy monitoring dashboard.

## v0.3.1 — MQTT integration

The approved responsive desktop/Android layout is unchanged. The seven cards
display live measurements received over MQTT. The six solid connections have
static arrows; no animations, controls, automatic demo scenarios or historical
database are used. Missing or expired data is shown as a grey dash and unknown
flows have no arrow. MQTT disconnect clears all readings immediately.

## Installation on Debian 13 / Apache2

Run as root, without sudo. On a fresh machine run ./install-dependencies.sh.
Clone into /root/energy-dashboard, then:

```bash
cd /root/energy-dashboard
git pull --ff-only
./install_dashboard.sh
```

On the first invocation the script creates
/opt/energy-dashboard/config/dashboard.json and stops, leaving the old page
intact. Edit that file locally, then rerun the installer. It runs Python unit
tests, creates a venv, installs Paho MQTT, configures systemd and Apache,
tests SSE through Apache and finally deploys only the public frontend files
to /var/www/html. It never overwrites the private configuration.

The repository's config/ directory contains versioned templates and service
configuration. The deployed /opt/energy-dashboard/config/ directory contains
the actual private dashboard.json, owned by root:energy-dashboard with mode
0640; the directory has mode 0750. If upgrading an earlier installation,
the installer copies the legacy configuration to the new location only if the
new file does not exist. The old file remains available for rollback and can
be removed manually after validating the new deployment.

```bash
nano /opt/energy-dashboard/config/dashboard.json
./install_dashboard.sh
systemctl status energy-dashboard
journalctl -u energy-dashboard -n 50 --no-pager
```

Set broker.host, port, username, password and tls as required. The account
should have subscribe-only permissions. The broker is on the receiving side
of the data diode. The dashboard never publishes MQTT messages or connects to
the isolated production network. The browser only connects to Apache.
The backend binds to 127.0.0.1:8765 and serves SSE at /api/events via Apache.

## MQTT input

Set topic_prefix to an empty string for power_data or to power_production
if the actual received topics have that prefix. Default freshness is 180
seconds; retained messages are ignored. Timestamps, if present, are UTC
(naive ISO timestamps are interpreted as UTC). Raw values are divided by scale.

Known topics (relative to topic_prefix):

| Topic | Fields / calculation |
| --- | --- |
| power_data | grid_importing_power minus grid_exporting_power |
| power_data | home_importing_power minus home_exporting_power (real AC load; negative is unavailable) |
| power_data | victron_exporting_power minus victron_importing_power |
| power_data/victron_battery_soc | soc / scale, unit % |
| power_data/solaredge_battery_soc | soc / scale, unit % |

Power fields in power_data are objects with value, scale and unit W.
Additional topics are initially disabled: fill their **exact full MQTT topic
names** in extra_topics once their actual payloads are confirmed.

| Config key | Meaning of positive value |
| --- | --- |
| solaredge_ac_w | Total net AC output of both SolarEdge inverters |
| smartsolar_w | DC production from SmartSolar (non-negative) |
| victron_dc_w | DC bus to MultiPlus (negative = MultiPlus to DC bus) |
| victron_state | Operating state, text instead of number |
| victron_battery_charge_w | Net charging of Victron battery (negative = discharging); internal only |
| solaredge_battery_discharge_w | SolarEdge battery to inverter (negative = charging) |

Numeric extra topics use JSON such as {"value":21810,"scale":10,"unit":"W"}.
State uses {"value":"External control"}. All may include timestamp.
Do not assign a meter measuring only one SolarEdge to solaredge_ac_w.
A single inverter's AC power does not establish total SolarEdge production.
Net AC output includes any battery contribution and is not gross PV production.

Optional derivations are disabled by default until the electrical topology
is confirmed: derive_solaredge_ac uses AC loads minus Victron AC output
(from the same aggregate message). derive_victron_dc uses SmartSolar DC
production minus net battery charge, provided the two measurements are at
most 10 seconds apart and no other significant DC loads exist. A direct fresh
measurement takes precedence. The Victron battery card represents the common
DC bus for its two connections; net battery charge alone does not determine
the inverter DC port direction.

## Security and deployment

The source repository is separate from the deployed site. Never commit
credentials, internal network addresses or private config. The deployed configuration is outside the Git repository and readable only
by root and the service group. A local config/dashboard.json is also ignored
by Git.
Backend runs as an unprivileged user under systemd. Apache serves only
frontend files and proxies the read-only local API.

## Language convention

Use English throughout the project: source code, comments, documentation,
file and directory names, identifiers, user interface text, log messages,
error messages and commit messages.
