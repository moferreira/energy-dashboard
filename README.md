# energy-dashboard

Read-only, real-time solar energy monitoring dashboard.

## v0.9.17 — grid outage alarm

The Grid card turns red and shows white "Grid Down!" text when the live
`power_data/alarms/victron/grid_lost` MQTT message is 1. A live 0 restores
the regular power display; only the explicit alarm determines an outage.
During a confirmed outage the grid flow arrow and repeated grid power on
the Victron card are suppressed. Missing, invalid or expired alarm data
is reported as "Grid status unavailable", not as a confirmed outage.
The alarm expires after 30 seconds; retained messages are ignored.
The installer adds the missing alarm mapping without replacing existing
custom mappings, with a `mqtt_topics.json.pre-v0.9.17` backup on change.

## v0.9.16 — current MQTT mappings and scale correction

The default topics follow the new `power_data/` namespace. Structured power
messages use `value / scale` in watts; use multiplier 1, or -1 to reverse
the SolarEdge battery sign. Never apply the scale a second time through
the multiplier. Upgrades correct the known 0.1/-0.1 mistake only on the
matching new power topics, migrate exact former defaults, and preserve
other custom or disabled mappings. The two battery SoC values and reserve
use a 360-second freshness limit. A changed mapping is backed up as
`mqtt_topics.json.pre-v0.9.16`.

## v0.9.15 — production forecast card

The rightmost information card shows today’s and tomorrow’s predicted solar
production in kWh, with two decimals. The existing irradiation forecast is
unchanged. Four information cards share one row on wide screens, reflowing
on narrower displays. Upgrades add only the two missing production mappings.

## v0.9.14 — consistent forecast unit size

The approved responsive desktop/Android layout is unchanged. Required Reserve
shares the regular card title and battery status typography. Solar Forecast
uses larger For today and For tomorrow labels, and its Wh/m² unit uses the
same font sizes as the Stored Energy units. The seven cards
display live measurements received over MQTT. Home Loads shows Ground Floor,
First Floor and Gym consumption above the independently published total. The Victron card repeats the Grid reading on the left (red when importing),
shows signed AC output on the right, and emphasizes signed net inverter power
(Total) below an inverted T separator. All readings remain in watts. SolarEdge shows signed AC power with Supplying,
Consuming or Idle captions. Negative SolarEdge power and negative Victron
Total appear in red, indicating power absorption.
The Grid reading describes the whole grid connection, not necessarily the
Victron's own contribution; Total remains an independent measurement. All displayed
numbers group thousands with a narrow non-breaking space, and information
card units are slightly larger. Filled circles mark each physical connection at the card edge and both AC/DC
junctions on desktop and mobile, with a shared diameter of 2.4 line widths. They remain visible even when a flow is idle or unknown. The solid connections have
static arrows; no animations, controls, automatic demo scenarios or historical
database are used. Missing or expired data is shown as a grey dash and unknown
flows have no arrow. MQTT disconnect clears all readings immediately.

A two-pixel blue horizontal divider separates the electrical topology from
the independent information panels on desktop and mobile, without changing
card positions. An independent information row below the electrical diagram shows stored
energy in each battery and their combined total, in Wh. A second card shows
tomorrow's minimum Victron reserve as a percentage and a battery-style bar.
A third card shows
today's and tomorrow's daily solar irradiation forecast in Wh/m². Additional cards
can be added without wiring connections.

## Installation on Debian 13 / Apache2

### Full installation on a minimal Debian 13 VM

Run as root, without sudo. Git and Apache do not need to be installed in advance.
Install the HTTPS downloader if necessary, download the bootstrap script, and
execute it locally:

```bash
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl
curl -fsSL https://raw.githubusercontent.com/moferreira/energy-dashboard/main/install.sh -o /root/install.sh
bash /root/install.sh
```

The bootstrap installs the required system packages without a general OS
upgrade, enables Apache, clones or fast-forward updates the repository over
HTTPS, prompts for broker settings (password hidden), and invokes the
unchanged install_dashboard.sh. No GitHub login is needed. It reports whether
MQTT connects after deployment; an offline broker does not prevent installation.
The development dependency script remains available but is not required.

To recover an existing deployment, securely copy both private configuration
files to a directory outside the repository, such as /root/dashboard-backup,
and on the clean VM run:

```bash
bash /root/install.sh --restore-config /root/dashboard-backup
```

The backup directory must contain dashboard.json and mqtt_topics.json.
Restore refuses to overwrite an existing configuration; subsequent runs
without the restore option preserve the current settings. The default
SolarEdge sign remains unconfirmed unless restored or configured locally.
Never commit the backup files. The bootstrap does not install optional
mosquitto-clients or development packages.

### Routine updates and manual installation

For an existing deployment, use:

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
to /var/www/html. It preserves broker credentials and existing MQTT mappings. When upgrading from
v0.3, obsolete mapping options are removed from dashboard.json after a protected
backup is created. Review any previously customized mappings in that backup.

The repository's config/ directory contains versioned templates and service
configuration. The deployed /opt/energy-dashboard/config/ directory contains
dashboard.json (broker and runtime settings) and mqtt_topics.json (measurement
sources), owned by root:energy-dashboard with mode 0640; the directory has mode 0750. If upgrading an earlier installation,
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

## Battery capacities

The private dashboard.json contains:

```json
"battery_capacity_kwh": {
  "solaredge": 9.0,
  "victron": 32.0
}
```

The installer adds missing capacities on upgrade, retains existing values
and broker settings, and creates a protected dashboard.json.pre-v0.9.6 backup.
The backend estimates stored energy as usable capacity multiplied by SoC / 100.
The total is calculated before rounding. The API remains in kWh; the frontend
converts to Wh and rounds to the nearest whole watt-hour.
An unavailable SoC or capacity makes its energy and the combined total
unavailable. The estimate does not deduct a separately configured operating
reserve or account for conversion losses. Stored Energy needs no additional MQTT topics.

The Required Reserve card uses solar_forecast/tomorrow/min_soc (JSON value,
unit %). Its percentage and bar length represent the reserve target, not the
current state of charge. The bar is green when current Victron SoC meets or
exceeds the target, red below it, and grey if the current SoC is unavailable.
If the target is unavailable, the value is a dash and the bar is empty.
The comparison uses unrounded values, while the percentage display rounds
as on the Victron battery card. The calculated reserve in kWh remains in the
SSE API but is no longer displayed. SolarEdge is not included in the comparison.
The regular freshness and missing-data policy applies; export control is unchanged.
The visible status reads Reserve sufficient, Reserve insufficient or Reserve status unavailable.

## MQTT input

All MQTT topic names are defined in config/mqtt_topics.json.example. The installer
copies this template to /opt/energy-dashboard/config/mqtt_topics.json only if
the destination does not exist. On upgrade to v0.5 it replaces only the exact
legacy AC load and Victron AC defaults, adds missing readings, and retains
custom mappings. On upgrade to v0.7 it also adds the missing minimum-reserve
mapping. On upgrade to v0.8 it adds the two forecast mappings and retains a
protected mqtt_topics.json.pre-v0.9.7 backup when changed.
Edit that deployed file, then restart:

```bash
nano /opt/energy-dashboard/config/mqtt_topics.json
systemctl restart energy-dashboard
```

The backend subscribes only to enabled, exact topic names from this file.
Each dashboard field can be null (unavailable), a single source, or a sum
of sources. Use field: null for a scalar JSON number; a dotted path such as
home_importing_power.value selects a nested JSON property. The enclosing scale,
if present, divides the number. The multiplier is applied afterwards: 1000
converts a legacy scalar kW reading to W; -1 reverses a sign. For a structured W payload with scale 10, use multiplier 1 (or -1 for sign reversal), not 0.1. An optional unit checks the enclosing
JSON unit. The state field accepts a single text source. All sources in a sum
must be fresh and their timestamps must be within max_skew_seconds (default 10).
No missing value is replaced by zero. Retained messages are ignored; the
default freshness is 180 seconds. A mapping can override it with
stale_after_seconds; the two solar forecasts use 7200 seconds. Timestamps are UTC; scalar messages use
their reception time. An enabled: false source documents an available topic
without subscribing until its measurement semantics are confirmed.

### Daily production forecast

The Production Forecast card reads the aggregate messages on
`power_data/production_forecast/today` and `power_data/production_forecast/tomorrow`.
Each message supplies `timestamp`, `date`, `value`, `scale`, and `unit: "kWh"`.
The dashboard divides by scale, requires the corresponding UTC date and a
non-negative value, and expires readings after 7200 seconds by default.
The hourly production topics are not required. Existing mappings remain intact;
the installer adds missing production fields and retains a protected
`mqtt_topics.json.pre-v0.9.15` backup when the mapping changes.

### Daily solar forecast

Each forecast message contains a UTC date, midnight start, interval in seconds,
scale, unit W/m² and a complete array of mean irradiance values. The backend
integrates the array as sum(values) / scale * interval / 3600 / 1000.
The result is incident solar energy in kWh/m², not PV electrical production.
Only full UTC days with the expected date, finite nonnegative samples and valid
units are displayed. Values expire after two hours or when the UTC date no
longer matches the Today or Tomorrow label. The API remains in kWh/m²;
the frontend displays whole Wh/m².
No retained MQTT messages or Home Assistant changes are required.

Optional qualitative forecast levels use the private dashboard.json setting
`forecast_thresholds_wh_m2`: null by default, or an object containing
`low_upper` and `high_lower`, in Wh/m², with 0 < low_upper < high_lower.
Below the first threshold is Low, at or above the second is High, and the
middle is Moderate. Select these cutoffs from local historical irradiation;
no classification is shown until they are configured. These labels describe
irradiation, not predicted battery sufficiency.

### Initial mapping

| Dashboard field | Source / calculation |
| --- | --- |
| grid_w | power_data/power/victron/ac_in (W; positive import) |
| grid_lost | power_data/alarms/victron/grid_lost (0 = available, 1 = lost) |
| victron_soc | power_data/energy/battery/victron/soc, field soc |
| victron_min_soc | power_data/settings/battery/min_soc, field value (%) |
| forecast_today_kwh_m2 | power_data/forecast/today, integrate values |
| forecast_tomorrow_kwh_m2 | power_data/forecast/tomorrow, integrate values |
| production_forecast_today_kwh | power_data/production_forecast/today, field value |
| production_forecast_tomorrow_kwh | power_data/production_forecast/tomorrow, field value |
| solaredge_soc | power_data/energy/battery/solaredge/soc, field soc |
| smartsolar_w | power_data/power/victron/smartsolar |
| solaredge_ac_w | power_data/power/solaredge/ac (combined inverter power) |
| loads_w | power_data/home_power, field value (Home Assistant total load) |
| loads_ground_w | power_data/home_power, field ground |
| loads_first_floor_w | power_data/home_power, field first_floor |
| loads_gym_w | power_data/home_power, field gym |
| victron_ac_w | power_data/power/victron/ac_out (signed AC Out) |
| victron_total_w | power_data/power/victron/net (signed AC Out minus AC In) |
| victron_dc_w | Not configured |
| victron_state | Optional legacy field; no longer displayed |
| victron_battery_charge_w | power_data/power/battery/victron; positive charging |
| solaredge_battery_discharge_w | power_data/power/battery/solaredge; multiplier -1; sign confirmation required |

The Home Assistant load payload can include ground, first_floor and gym alongside
value (total), timestamp, scale and unit W. Missing individual readings are shown
as dashes; the existing value field remains the source of the total and its arrow.
All readings are rounded individually only for display.

The current mappings use power_data/ topics without a power_production/ prefix.
The Home Assistant load and forecast topics are published directly to the dashboard broker.
Positive Victron Total means net DC-to-AC conversion; negative means net AC
absorption. AC Out is a separate measurement and determines the AC output arrow. SolarEdge AC output includes any
battery contribution and is not gross PV production. Verify the grid sign
against actual import/export. For Victron DC flow, map a direct measurement
or a sum of verified sources (SmartSolar output minus net battery charge,
if no other significant DC loads exist). Positive DC power means DC bus to
MultiPlus; positive SolarEdge battery power means discharge to the inverter.
The Victron battery branch uses net battery power; its arrow points towards
the battery when charging and away when discharging. Net battery charge
alone does not establish the inverter DC port direction. The installer upgrades
the exact previously disabled default mapping while preserving custom mappings.
Both battery cards show Charging, Discharging, Idle or Unavailable in larger captions while
retaining green state-of-charge bars. The SolarEdge battery topic is enabled
on upgrade from the exact previous default. Zero displays Idle immediately.
A nonzero reading displays Direction unconfirmed and no arrow until the
polarity is verified. For a known charging or discharging measurement,
set the multiplier of solaredge_battery_discharge_w in mqtt_topics.json
to 1 if positive source values mean discharge or -1 if positive
source values mean charge, for the current structured W payload. Then set solaredge_battery_sign_confirmed to true
in private dashboard.json and restart energy-dashboard. These settings
never affect inverter controls. The sign flag defaults to false; missing
or expired data never displays Idle.

## Security and deployment

The source repository is separate from the deployed site. Never commit
credentials, internal network addresses or private config. The deployed configuration is outside the Git repository and readable only
by root and the service group. Local config/dashboard.json and config/mqtt_topics.json are also ignored
by Git.
Backend runs as an unprivileged user under systemd. Apache serves only
frontend files and proxies the read-only local API.

## Language convention

Use English throughout the project: source code, comments, documentation,
file and directory names, identifiers, user interface text, log messages,
error messages and commit messages.
