# Fiber Line Monitor

Keeps an eye on your internet connection and gives you the evidence you need when it misbehaves:

- **Continuous checks** – pings a few internet hosts every 30 s and tracks latency, jitter and packet loss.
- **Outage log** – the line counts as down when *all* targets fail for a number of rounds in a row. Every outage is logged with its start, end, duration and (if you set your router IP) whether it was your ISP or your own network.
- **Scheduled speed tests** – runs the official Ookla Speedtest CLI on a schedule, or on demand from a button in Home Assistant.
- **Public IP tracking** – checks your public IPv4 address every few minutes and logs every change, so you can see when your ISP gives you a new address.
- **Live controls** – change the ping, speed-test and IP-check intervals from Home Assistant without restarting the app.
- **CSV history** – everything is also written to `/share/fiber_monitor/`, so you can open it in a spreadsheet or send it to your ISP.

## Installation

1. Add the repository `https://github.com/Sanfeld/home-assistant-apps` under **Settings → Apps → App store → ⋮ → Repositories**.
2. Open **Fiber Line Monitor** and click **Install**.
3. Set your options on the **Configuration** tab, then **Start**.

### Moving from the local version

1. Note your settings on the local app's **Configuration** tab and **stop** it.
2. Install this version, enter the same settings and start it. Your outage history, IP changes and last speed
   test are rebuilt from the CSV logs in `/share/fiber_monitor`, and the entities keep their IDs and history.
3. When it's running, uninstall the local app.

**MQTT is recommended.** If the Mosquitto broker app is installed, the monitor creates a proper *Fiber Line Monitor* device with all entities
(they can be renamed, added to areas, and keep their history). Without MQTT it falls back to plain REST states; those work, but they
can't be edited in the UI and the speed-test button isn't available.

## Options

| Option | Default | What it does |
|---|---|---|
| `speedtest_interval_minutes` | 120 | Minutes between speed tests. `0` = only when you press the button. |
| `speedtest_server_id` | empty | Pin an Ookla server for consistent results. Empty = closest server. |
| `ping_targets` | 1.1.1.1, 8.8.8.8, 9.9.9.9 | Hosts pinged each round. Use a few independent ones. |
| `ping_interval_seconds` | 30 | Time between rounds. Also the precision of outage start/end times. |
| `gateway_ip` | empty | Your router's LAN IP (your UCG Max). Lets the monitor tell ISP outages from local ones and adds a router-latency sensor. |
| `outage_after_failed_rounds` | 2 | Consecutive failed rounds before an outage is logged. |
| `public_ip_check_minutes` | 5 | Minutes between public IP lookups. `0` = off. |
| `log_level` | info | `debug` shows every round. |

A gigabit speed test moves roughly a couple of gigabytes, so very short intervals add real traffic to your line.

### Changing intervals without a restart

In MQTT mode the device page has three controls under **Configuration**: *Ping interval* (seconds),
*Speed test interval* (minutes, `0` = button only) and *Public IP check interval* (minutes, `0` = off).
Changes take effect immediately, survive restarts, and can be set from automations with `number.set_value`
(for example, test more often at night).

A value set this way overrides the Configuration tab only until you change that same option on the
Configuration tab; then the tab's value wins again.

### Public IP lookups

The app asks `api.ipify.org` for your public IPv4 address, falling back to `ipv4.icanhazip.com` and
`checkip.amazonaws.com`. Lookups are skipped during an outage, and a failed lookup never counts as a change.
If your ISP uses CGNAT, this is the shared address the internet sees, not the WAN address on your router.

## Entities

| Entity | Notes |
|---|---|
| Download / Upload (Mbit/s) | From the last speed test |
| Speed test ping / jitter (ms) | From the last speed test |
| Last speed test | Timestamp; attributes include server, ISP and the speedtest.net result link |
| Latency / Jitter (ms) | Median across targets, every round (paused while a speed test runs) |
| Packet loss (%) | Across all targets, every round |
| Router latency (ms) | Only when `gateway_ip` is set |
| Internet | Connectivity binary sensor |
| Outages last 24 h / last 7 days | Counts, including an ongoing outage |
| Downtime last 7 days (min) | Total time down |
| Last outage | Start time; attributes have end, duration and cause |
| Run speed test | Button (MQTT only) |
| Public IP | Current public IPv4; attributes `previous_ip`, `first_seen`, `last_checked` |
| Last IP change | Timestamp; attributes `old_ip`, `new_ip` |
| IP changes last 30 days | Count |
| Ping interval / Speed test interval / Public IP check interval | Number controls (MQTT only) |

Every IP change also fires a Home Assistant event, `fiber_monitor_ip_changed`, with `time`, `old_ip` and `new_ip`.
The first address the app sees is recorded but doesn't count as a change.

## Files

- `/share/fiber_monitor/speedtests.csv` – every speed test
- `/share/fiber_monitor/outages.csv` – every outage (start, end, duration in seconds, cause)
- `/share/fiber_monitor/ip_changes.csv` – every public IP change (time, old IP, new IP)

Outage cause is `isp` when the router answered but the internet didn't, `local network` when the router didn't answer either,
and `unknown` when no router IP is set.

## Example automation

Get a phone notification when the line comes back, with how long it was down:

```yaml
alias: Internet back
triggers:
  - trigger: state
    entity_id: binary_sensor.fiber_line_monitor_internet
    from: "off"
    to: "on"
actions:
  - delay: "00:00:05"
  - action: notify.notify
    data:
      title: Internet is back
      message: >
        Down for {{ (state_attr('sensor.fiber_line_monitor_last_outage', 'duration_s') | int(0) / 60) | round(1) }} min
        (cause: {{ state_attr('sensor.fiber_line_monitor_last_outage', 'cause') }}).
```

Get notified when your public IP changes:

```yaml
alias: Public IP changed
triggers:
  - trigger: event
    event_type: fiber_monitor_ip_changed
actions:
  - action: notify.notify
    data:
      title: Public IP changed
      message: "{{ trigger.event.data.old_ip }} → {{ trigger.event.data.new_ip }}"
```

Entity IDs above assume MQTT mode with the default names. Check yours under **Settings → Devices & services → MQTT → Fiber Line Monitor**.
