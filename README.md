# Sanfeld's Home Assistant apps

[![Open your Home Assistant instance and show the add app repository dialog with this repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FSanfeld%2Fhome-assistant-apps)

## Installation

Click the button above, or in Home Assistant go to **Settings → Apps → App store → ⋮ →
Repositories** and add:

```
https://github.com/Sanfeld/home-assistant-apps
```

## Apps

### [Wi-Fi Signal Monitor](./wifi_monitor)

![Supports aarch64 Architecture][aarch64-shield]
![Supports amd64 Architecture][amd64-shield]

Watches the signal strength of every Wi-Fi client on your UniFi network and warns about bad
connections. It comes with a ready-made [dashboard](./dashboards/wifi_monitor.yaml) and a
[phone alerts blueprint](./blueprints/automation/wifi_monitor_phone_alerts.yaml).

[![Import the phone alerts blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FSanfeld%2Fhome-assistant-apps%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwifi_monitor_phone_alerts.yaml)

![Wi-Fi dashboard](./images/dashboard.jpg)

### [Layout Manager](./layout_manager)

![Supports aarch64 Architecture][aarch64-shield]
![Supports amd64 Architecture][amd64-shield]

Backs up, tidies, groups and restores your dashboards, sidebar and custom-card resources. Daily and
after-change snapshots with diff and selective restore, clean-up suggestions you preview before applying,
and collapsible sidebar groups per user or device, with a **Suggest** button that sorts them by what each
item is and how often you open it. Opens from the sidebar; no other plugins needed.

### [Fiber Line Monitor](./fiber_monitor)

![Supports aarch64 Architecture][aarch64-shield]
![Supports amd64 Architecture][amd64-shield]

Keeps an eye on your internet line: latency, jitter and packet loss every 30 seconds, an outage log that
tells ISP outages from local ones, scheduled Ookla speed tests, and public IP change tracking. Everything
shows up as one device in Home Assistant, with CSV logs in `/share/fiber_monitor`.

## Also by me

### [moOde Audio for Home Assistant](https://github.com/Sanfeld/ha-moode)

A custom integration (installed from the Marketplace, not the App store) for
[moOde audio](https://moodeaudio.org) players: multiroom zones with per-room Zone / Solo / Off
control, a station manager with logos, backups and the radio-browser.info directory, amplifier
control, and a dashboard that builds itself.

## About

Built and tested on a home UniFi network (UCG Max with U7 Pro and AC Pro access points).
Developed with help from Claude (Anthropic's AI assistant); all code was reviewed and is
run daily by the maintainer. Issues and pull requests are welcome.

[aarch64-shield]: https://img.shields.io/badge/aarch64-yes-green.svg
[amd64-shield]: https://img.shields.io/badge/amd64-yes-green.svg
