# energy-dashboard

Real-time solar energy monitoring dashboard (currently a static visual prototype).

## v0.1.1 — responsive visual prototype

A read-only, responsive HTML/CSS dashboard with SVG icons with seven components: Grid, Victron,
AC Loads, SolarEdge, SmartSolar and two separate batteries. The battery cards
show state of charge only. All displayed values are simulated, and the page
is explicitly marked DEMO DATA. No MQTT, backend, animation or user controls
are present in this version. All frontend resources are local.
The desktop layout uses three columns; narrow or zoomed windows use two.
Text uses rem units, and browser zoom and scrolling are not restricted.

## Debian 13 / Apache2

Run commands as root; sudo is not required.

Prepare a fresh VM with the tested system dependency installer:

```bash
./install-dependencies.sh
```

Reboot if required. Clone the repository into /root/energy-dashboard (if not
already cloned), and deploy the frontend:

```bash
cd /root/energy-dashboard
git pull --ff-only
./install_dashboard.sh
```

The installer copies only frontend/index.html and frontend/dashboard.css to
/var/www/html, replacing the default Apache index page, and checks both files
over local HTTP. No Apache configuration or restart is required with the
standard Debian default site. It does not remove other files in the document root.

Open the VM's HTTP address in a browser to view the dashboard.

## Project layout

- install-dependencies.sh: system dependency installation.
- install_dashboard.sh: deploy the static frontend.
- frontend/: public HTML and CSS.

The future Python backend and private configuration will be deployed outside
the Apache document root, under /opt/energy-dashboard. Never commit secrets,
private configuration or site-specific network details.
