# Changelog

## 1.2.0

- Now published in the Sanfeld/home-assistant-apps repository with pre-built images for amd64 and aarch64,
  instead of being a local app that Home Assistant builds itself.
- The saved state (outage history, last speed test, public IP history, values set from Home Assistant) is
  also kept in `/share/fiber_monitor/state.json`, so it survives reinstalling the app.
- When there's no saved state at all, the outage history, IP changes and last speed test are rebuilt from the
  CSV logs in `/share/fiber_monitor`, so moving from the local app keeps your history.

## 1.1.2

- Fix speed tests crashing (`basic_string::_M_construct null not valid`): the Ookla CLI now gets a HOME directory.
- 1.1.1 fixed the app not finding its Supervisor token, which made Home Assistant reject all its updates.

## 1.1.1

- The log is also written to `/share/fiber_monitor/monitor.log` (rotated at 1 MB).
- Logs at startup whether the Supervisor API token was found, and looks for it in more places.

## 1.1.0

- Ping interval, speed test interval and public IP check interval can now be changed live from Home Assistant
  (number entities on the device page, MQTT mode). No restart needed.
- New public IP tracking: Public IP, Last IP change and IP changes last 30 days sensors, a
  `fiber_monitor_ip_changed` event, and `/share/fiber_monitor/ip_changes.csv`.
- New option `public_ip_check_minutes` (default 5).
- Pressing "Run speed test" while a test is already running is now ignored.

## 1.0.0

- First release: ping monitoring, outage detection and log, Ookla speed tests, MQTT discovery with REST fallback, CSV export.
