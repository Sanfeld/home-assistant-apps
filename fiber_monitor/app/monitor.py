#!/usr/bin/env python3
"""Fiber Line Monitor - a Home Assistant app.

Runs continuous latency/packet-loss checks against a few internet hosts,
detects and logs outages, runs scheduled Ookla speed tests, watches the
public IP address for changes, and publishes everything to Home Assistant
(MQTT discovery when a broker is available, otherwise the REST API).
"""

from __future__ import annotations

import csv
import ipaddress
import json
import logging
import os
import re
import signal
import statistics
import subprocess
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

VERSION = "1.2.0"
OPTIONS_PATH = "/data/options.json"
STATE_PATH = "/data/state.json"
SHARE_DIR = "/share/fiber_monitor"
SHARE_STATE_PATH = os.path.join(SHARE_DIR, "state.json")  # copy that survives a reinstall
SUPERVISOR_URL = "http://supervisor"


def _find_token() -> tuple[str, str]:
    """The Supervisor API token and where it came from."""
    for name in ("SUPERVISOR_TOKEN", "HASSIO_TOKEN"):
        if os.environ.get(name, "").strip():
            return os.environ[name].strip(), f"env {name}"
    for path in ("/run/s6/container_environment/SUPERVISOR_TOKEN",
                 "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
        try:
            with open(path, encoding="utf-8") as fh:
                value = fh.read().strip()
        except OSError:
            continue
        if value:
            return value, path
    return "", "missing"


TOKEN, TOKEN_SOURCE = _find_token()

BASE_TOPIC = "fiber_monitor"
DISCOVERY_PREFIX = "homeassistant"
AVAILABILITY_TOPIC = f"{BASE_TOPIC}/status"
SPEEDTEST_COMMAND_TOPIC = f"{BASE_TOPIC}/speedtest/run"
ENTITY_PREFIX = "fiber_line_monitor"
MAX_OUTAGE_HISTORY = 500
MAX_IP_HISTORY = 500
IP_CHANGED_EVENT = "fiber_monitor_ip_changed"

# Plain-text "what is my IP" services, tried in order until one answers.
PUBLIC_IP_SERVICES = [
    "https://api.ipify.org",
    "https://ipv4.icanhazip.com",
    "https://checkip.amazonaws.com",
]

# Settings that can be changed live from Home Assistant (number entities).
# entity key -> (option name, min, max)
TUNABLES = {
    "ping_interval": ("ping_interval_seconds", 10, 600),
    "speedtest_interval": ("speedtest_interval_minutes", 0, 1440),
    "ip_check_interval": ("public_ip_check_minutes", 0, 1440),
}
TUNABLE_DEFAULTS = {
    "ping_interval_seconds": 30,
    "speedtest_interval_minutes": 120,
    "public_ip_check_minutes": 5,
}

log = logging.getLogger("fiber_monitor")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def parse_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


# --------------------------------------------------------------------------
# Entities
# --------------------------------------------------------------------------

ENTITIES = [
    # key, component, name, unit, device_class, state_class, icon, category
    ("download", "sensor", "Download", "Mbit/s", "data_rate", "measurement", "mdi:download", None),
    ("upload", "sensor", "Upload", "Mbit/s", "data_rate", "measurement", "mdi:upload", None),
    ("speedtest_ping", "sensor", "Speed test ping", "ms", "duration", "measurement", "mdi:timer-outline", None),
    ("speedtest_jitter", "sensor", "Speed test jitter", "ms", "duration", "measurement", "mdi:sine-wave", None),
    ("last_speedtest", "sensor", "Last speed test", None, "timestamp", None, "mdi:speedometer", "diagnostic"),
    ("latency", "sensor", "Latency", "ms", "duration", "measurement", "mdi:timer-sand", None),
    ("jitter", "sensor", "Jitter", "ms", "duration", "measurement", "mdi:sine-wave", None),
    ("packet_loss", "sensor", "Packet loss", "%", None, "measurement", "mdi:lan-disconnect", None),
    ("router_latency", "sensor", "Router latency", "ms", "duration", "measurement", "mdi:router-network", "diagnostic"),
    ("online", "binary_sensor", "Internet", None, "connectivity", None, None, None),
    ("outages_24h", "sensor", "Outages last 24 h", "outages", None, "measurement", "mdi:alert-circle-outline", None),
    ("outages_7d", "sensor", "Outages last 7 days", "outages", None, "measurement", "mdi:alert-circle-outline", None),
    ("downtime_7d", "sensor", "Downtime last 7 days", "min", "duration", "measurement", "mdi:timer-alert-outline", None),
    ("last_outage", "sensor", "Last outage", None, "timestamp", None, "mdi:web-off", None),
    ("run_speedtest", "button", "Run speed test", None, None, None, "mdi:play-speed", None),
    ("public_ip", "sensor", "Public IP", None, None, None, "mdi:ip-network", None),
    ("last_ip_change", "sensor", "Last IP change", None, "timestamp", None, "mdi:ip-network-outline", None),
    ("ip_changes_30d", "sensor", "IP changes last 30 days", "changes", None, "measurement", "mdi:swap-horizontal", None),
    ("ping_interval", "number", "Ping interval", "s", None, None, "mdi:timer-cog-outline", "config"),
    ("speedtest_interval", "number", "Speed test interval", "min", None, None, "mdi:timer-cog-outline", "config"),
    ("ip_check_interval", "number", "Public IP check interval", "min", None, None, "mdi:timer-cog-outline", "config"),
]


# --------------------------------------------------------------------------
# Ping
# --------------------------------------------------------------------------

_PING_COUNTS = re.compile(r"(\d+) packets transmitted, (\d+) (?:packets )?received")
_PING_RTT = re.compile(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms")


def parse_ping(output: str, count: int) -> dict:
    sent, received = count, 0
    match = _PING_COUNTS.search(output)
    if match:
        sent, received = int(match[1]), int(match[2])
    avg = mdev = None
    match = _PING_RTT.search(output)
    if match and received:
        avg, mdev = float(match[2]), float(match[4])
    return {"sent": sent, "received": received, "avg": avg, "mdev": mdev}


def ping(host: str, count: int = 5) -> dict:
    cmd = ["ping", "-n", "-q", "-c", str(count), "-i", "0.2", "-W", "1", host]
    try:
        output = subprocess.run(
            cmd, capture_output=True, text=True, timeout=count + 10
        ).stdout
    except (subprocess.TimeoutExpired, OSError) as err:
        log.debug("ping %s failed: %s", host, err)
        output = ""
    result = parse_ping(output, count)
    result["host"] = host
    return result


def summarize_round(results: list[dict]) -> dict:
    sent = sum(r["sent"] for r in results)
    received = sum(r["received"] for r in results)
    avgs = [r["avg"] for r in results if r["avg"] is not None]
    mdevs = [r["mdev"] for r in results if r["mdev"] is not None]
    return {
        "online": any(r["received"] > 0 for r in results),
        "packet_loss": round(100.0 * (sent - received) / sent, 1) if sent else 100.0,
        "latency": round(statistics.median(avgs), 2) if avgs else None,
        "jitter": round(statistics.mean(mdevs), 2) if mdevs else None,
        "per_target": {
            r["host"]: {"avg_ms": r["avg"], "received": r["received"], "sent": r["sent"]}
            for r in results
        },
    }


# --------------------------------------------------------------------------
# Outage tracking
# --------------------------------------------------------------------------


class OutageTracker:
    """Turns a stream of ping rounds into logged outages."""

    def __init__(self, threshold: int, history: list[dict] | None = None):
        self.threshold = threshold
        self.history: list[dict] = history or []
        self.active: dict | None = None
        self._fail_streak = 0
        self._first_fail: datetime | None = None
        self._gateway_down = 0
        self._gateway_checked = 0

    def update(self, ts: datetime, online: bool, gateway_ok: bool | None):
        """Feed one round. Returns None, ("started", outage) or ("ended", outage)."""
        if not online:
            if self._fail_streak == 0:
                self._first_fail = ts
                self._gateway_down = self._gateway_checked = 0
            self._fail_streak += 1
            if gateway_ok is not None:
                self._gateway_checked += 1
                if not gateway_ok:
                    self._gateway_down += 1
            if self.active is None and self._fail_streak >= self.threshold:
                self.active = {"start": iso(self._first_fail)}
                return ("started", dict(self.active))
            return None

        event = None
        if self.active is not None:
            outage = self._close(ts)
            event = ("ended", outage)
        self._fail_streak = 0
        self._first_fail = None
        return event

    def _cause(self) -> str:
        if self._gateway_checked == 0:
            return "unknown"
        if self._gateway_down * 2 > self._gateway_checked:
            return "local network"
        return "isp"

    def _close(self, end: datetime, cause: str | None = None) -> dict:
        start = parse_iso(self.active["start"])
        outage = {
            "start": iso(start),
            "end": iso(end),
            "duration_s": max(0, round((end - start).total_seconds())),
            "cause": cause or self._cause(),
        }
        self.history.append(outage)
        del self.history[:-MAX_OUTAGE_HISTORY]
        self.active = None
        return outage

    def close_stale(self, last_seen: datetime | None) -> dict | None:
        """Close an outage left open when the app stopped (e.g. power cut)."""
        if self.active is None:
            return None
        start = parse_iso(self.active["start"])
        end = last_seen if last_seen and last_seen > start else start
        return self._close(end, cause="unknown (monitor stopped during outage)")

    def stats(self, now: datetime) -> dict:
        day, week = now - timedelta(days=1), now - timedelta(days=7)
        recent = [o for o in self.history if parse_iso(o["end"]) >= week]
        downtime = 0.0
        for o in recent:
            start = max(parse_iso(o["start"]), week)
            downtime += (parse_iso(o["end"]) - start).total_seconds()
        if self.active is not None:
            downtime += (now - max(parse_iso(self.active["start"]), week)).total_seconds()
        last = self.history[-1] if self.history else None
        return {
            "outages_24h": sum(1 for o in self.history if parse_iso(o["end"]) >= day)
            + (1 if self.active else 0),
            "outages_7d": len(recent) + (1 if self.active else 0),
            "downtime_7d": round(downtime / 60, 1),
            "last_outage": self.active["start"] if self.active else (last["start"] if last else None),
            "last_outage_attrs": (
                {"ongoing": True}
                if self.active
                else ({"ongoing": False, **last} if last else {})
            ),
        }


# --------------------------------------------------------------------------
# Speed test
# --------------------------------------------------------------------------


def parse_speedtest(output: str) -> dict:
    result = None
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") == "result":
            result = obj
    if result is None:
        raise RuntimeError(f"no result in speedtest output: {output[-300:]!r}")
    server = result.get("server", {})
    return {
        "timestamp": result.get("timestamp") or iso(utcnow()),
        "download": round(result["download"]["bandwidth"] * 8 / 1e6, 2),
        "upload": round(result["upload"]["bandwidth"] * 8 / 1e6, 2),
        "ping": round(result["ping"]["latency"], 2),
        "jitter": round(result["ping"].get("jitter", 0.0), 2),
        "packet_loss": result.get("packetLoss"),
        "server": f"{server.get('name', '')} ({server.get('location', '')})".strip(),
        "server_id": server.get("id"),
        "isp": result.get("isp"),
        "result_url": result.get("result", {}).get("url"),
    }


def run_speedtest(server_id: str) -> dict:
    cmd = ["speedtest", "--accept-license", "--accept-gdpr", "--format=json", "--progress=no"]
    if server_id:
        cmd.append(f"--server-id={server_id}")
    # The Ookla CLI crashes without HOME (it keeps its config there), and the
    # s6 init in the base image starts us with an empty environment.
    env = {**os.environ, "HOME": os.environ.get("HOME") or "/data"}
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env)
    try:
        return parse_speedtest(proc.stdout)
    except (RuntimeError, KeyError) as err:
        raise RuntimeError(f"{err}; stderr: {proc.stderr.strip()[-300:]}") from err


# --------------------------------------------------------------------------
# Public IP
# --------------------------------------------------------------------------


def parse_public_ip(text: str) -> str | None:
    """Return the IPv4 address in a service's reply, or None if it isn't one."""
    try:
        addr = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    return str(addr) if addr.version == 4 and addr.is_global else None


def fetch_public_ip() -> tuple[str | None, str | None]:
    """Ask the IP services in turn. Returns (ip, service) or (None, None)."""
    for url in PUBLIC_IP_SERVICES:
        req = urllib.request.Request(url, headers={"User-Agent": f"fiber-line-monitor/{VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                text = resp.read(100).decode("ascii", "replace")
        except (urllib.error.URLError, OSError) as err:
            log.debug("public IP lookup via %s failed: %s", url, err)
            continue
        ip = parse_public_ip(text)
        if ip:
            return ip, url
        log.debug("public IP lookup via %s returned %r", url, text[:60])
    return None, None


# --------------------------------------------------------------------------
# Publishing to Home Assistant
# --------------------------------------------------------------------------


def supervisor_request(path: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{SUPERVISOR_URL}{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else None


class MqttPublisher:
    def __init__(self, creds: dict, on_command):
        import paho.mqtt.client as mqtt  # imported here so tests run without it

        self._cache: dict[str, tuple[str, dict | None]] = {}
        self._on_command = on_command  # called as on_command(key, payload)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fiber_monitor")
        if creds.get("username"):
            self.client.username_pw_set(creds["username"], creds.get("password"))
        if creds.get("ssl"):
            self.client.tls_set()
        self.client.will_set(AVAILABILITY_TOPIC, "offline", retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=2, max_delay=60)
        self.client.connect_async(creds["host"], int(creds.get("port", 1883)))
        self.client.loop_start()

    def _discovery(self, entity) -> tuple[str, dict]:
        key, component, name, unit, device_class, state_class, icon, category = entity
        payload = {
            "name": name,
            "unique_id": f"{ENTITY_PREFIX}_{key}",
            "availability_topic": AVAILABILITY_TOPIC,
            "device": {
                "identifiers": ["fiber_line_monitor"],
                "name": "Fiber Line Monitor",
                "manufacturer": "Home Assistant app",
                "model": "Fiber Line Monitor",
                "sw_version": VERSION,
            },
        }
        if component == "button":
            payload.update(command_topic=SPEEDTEST_COMMAND_TOPIC, payload_press="PRESS")
        elif component == "number":
            _, low, high = TUNABLES[key]
            payload.update(
                state_topic=f"{BASE_TOPIC}/{key}/state",
                command_topic=f"{BASE_TOPIC}/{key}/set",
                min=low,
                max=high,
                step=1,
                mode="box",
            )
        else:
            payload["state_topic"] = f"{BASE_TOPIC}/{key}/state"
            payload["json_attributes_topic"] = f"{BASE_TOPIC}/{key}/attributes"
        if component == "binary_sensor":
            payload.update(payload_on="ON", payload_off="OFF")
        for field, value in (
            ("unit_of_measurement", unit),
            ("device_class", device_class),
            ("state_class", state_class),
            ("icon", icon),
            ("entity_category", category),
        ):
            if value:
                payload[field] = value
        return f"{DISCOVERY_PREFIX}/{component}/fiber_line_monitor/{key}/config", payload

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            log.error("MQTT connection refused: %s", reason_code)
            return
        log.info("Connected to MQTT broker")
        client.subscribe(SPEEDTEST_COMMAND_TOPIC)
        client.subscribe(f"{BASE_TOPIC}/+/set")
        client.subscribe(f"{DISCOVERY_PREFIX}/status")
        self._announce()

    def _announce(self):
        """Send discovery, availability and the latest states."""
        for entity in ENTITIES:
            topic, payload = self._discovery(entity)
            self.client.publish(topic, json.dumps(payload), retain=True)
        self.client.publish(AVAILABILITY_TOPIC, "online", retain=True)
        for key, (state, attrs) in list(self._cache.items()):
            self._send(key, state, attrs)

    def _on_message(self, client, userdata, msg):
        parts = msg.topic.split("/")
        if msg.topic == SPEEDTEST_COMMAND_TOPIC:
            self._on_command("run_speedtest", msg.payload.decode("utf-8", "replace"))
        elif len(parts) == 3 and parts[0] == BASE_TOPIC and parts[2] == "set":
            self._on_command(parts[1], msg.payload.decode("utf-8", "replace"))
        elif msg.topic == f"{DISCOVERY_PREFIX}/status" and msg.payload == b"online":
            log.info("Home Assistant restarted, re-announcing entities")
            self._announce()

    def _send(self, key, state, attrs):
        self.client.publish(f"{BASE_TOPIC}/{key}/state", state, retain=True)
        if attrs is not None:
            self.client.publish(f"{BASE_TOPIC}/{key}/attributes", json.dumps(attrs), retain=True)

    def publish(self, key: str, value, attrs: dict | None = None):
        component = next(e[1] for e in ENTITIES if e[0] == key)
        if component == "binary_sensor":
            state = "ON" if value else "OFF"
        else:
            state = "None" if value is None else str(value)
        self._cache[key] = (state, attrs)
        self._send(key, state, attrs)

    def close(self):
        try:
            self.client.publish(AVAILABILITY_TOPIC, "offline", retain=True).wait_for_publish(2)
        except (RuntimeError, ValueError):
            pass
        self.client.loop_stop()
        self.client.disconnect()


class RestPublisher:
    """Fallback when no MQTT broker exists: writes states via the HA REST API."""

    def publish(self, key: str, value, attrs: dict | None = None):
        entity = next(e for e in ENTITIES if e[0] == key)
        _, component, name, unit, device_class, state_class, icon, _ = entity
        if component in ("button", "number"):  # controls need MQTT
            return
        if component == "binary_sensor":
            state = "on" if value else "off"
        else:
            state = "unknown" if value is None else str(value)
        attributes = {"friendly_name": f"Fiber Line Monitor {name}", **(attrs or {})}
        for field, val in (
            ("unit_of_measurement", unit),
            ("device_class", device_class),
            ("state_class", state_class),
            ("icon", icon),
        ):
            if val:
                attributes[field] = val
        # Same entity IDs Home Assistant would generate in MQTT mode
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        entity_id = f"{component}.{ENTITY_PREFIX}_{slug}"
        try:
            supervisor_request(
                f"/core/api/states/{entity_id}", "POST", {"state": state, "attributes": attributes}
            )
        except (urllib.error.URLError, OSError) as err:
            log.warning("Could not update %s: %s", entity_id, err)

    def close(self):
        pass


# --------------------------------------------------------------------------
# CSV logs in /share (readable via Samba, File editor, etc.)
# --------------------------------------------------------------------------


def append_csv(name: str, fields: list[str], row: dict):
    try:
        os.makedirs(SHARE_DIR, exist_ok=True)
        path = os.path.join(SHARE_DIR, name)
        new = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            if new:
                writer.writeheader()
            writer.writerow(row)
    except OSError as err:
        log.warning("Could not write %s: %s", name, err)


def read_csv(name: str) -> list[dict]:
    try:
        with open(os.path.join(SHARE_DIR, name), newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


def state_from_csv_logs() -> dict:
    """Rebuild the saved state from the CSV logs, e.g. after reinstalling the app from another source."""
    state: dict = {}
    outages = []
    for row in read_csv("outages.csv"):
        if not (row.get("start") and row.get("end")):
            continue
        try:
            duration = int(float(row.get("duration_s") or 0))
        except ValueError:
            duration = 0
        outages.append({"start": row["start"], "end": row["end"], "duration_s": duration,
                        "cause": row.get("cause") or "unknown"})
    if outages:
        state["outages"] = outages[-MAX_OUTAGE_HISTORY:]
    changes = [{"time": r["time"], "old_ip": r.get("old_ip"), "new_ip": r.get("new_ip")}
               for r in read_csv("ip_changes.csv") if r.get("time")]
    if changes:
        state["ip_changes"] = changes[-MAX_IP_HISTORY:]
    tests = [r for r in read_csv("speedtests.csv") if r.get("timestamp")]
    if tests:
        last = dict(tests[-1])
        for key in ("download", "upload", "ping", "jitter", "packet_loss"):
            try:
                last[key] = float(last[key]) if last.get(key) not in (None, "") else None
            except ValueError:
                last[key] = None
        state["last_speedtest"] = last
    return state


# --------------------------------------------------------------------------
# Main service
# --------------------------------------------------------------------------


class Monitor:
    def __init__(self, options: dict):
        self.opts = options
        self.stop = threading.Event()
        self.ping_wake = threading.Event()
        self.speedtest_wake = threading.Event()
        self.ip_wake = threading.Event()
        self.speedtest_requested = False
        self.speedtest_running = threading.Event()
        self.lock = threading.Lock()
        self.state = self._load_state()
        self.settings = self._init_settings()
        self.tracker = OutageTracker(
            options["outage_after_failed_rounds"], self.state.get("outages", [])
        )
        self.tracker.active = self.state.get("active_outage")
        stale = self.tracker.close_stale(parse_iso(self.state.get("last_round")))
        if stale:
            log.warning("Closed outage left open at last shutdown: %s", stale)
            append_csv("outages.csv", list(stale), stale)
        self.publisher = self._make_publisher()
        self._last_save = utcnow()

    # -- state -------------------------------------------------------------

    def _load_state(self) -> dict:
        for path in (STATE_PATH, SHARE_STATE_PATH):
            try:
                with open(path, encoding="utf-8") as fh:
                    state = json.load(fh)
            except (OSError, json.JSONDecodeError):
                continue
            if path != STATE_PATH:
                log.info("No saved state in /data: restored it from %s", path)
            return state
        state = state_from_csv_logs()
        if state:
            log.info(
                "No saved state found: rebuilt it from the CSV logs in %s (%d outages, %d IP changes%s)",
                SHARE_DIR, len(state.get("outages", [])), len(state.get("ip_changes", [])),
                ", last speed test" if state.get("last_speedtest") else "",
            )
        return state

    def _save_state(self):
        with self.lock:
            self.state["outages"] = self.tracker.history
            self.state["active_outage"] = self.tracker.active
            tmp = STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.state, fh)
            os.replace(tmp, STATE_PATH)
            self._last_save = utcnow()
            try:
                os.makedirs(SHARE_DIR, exist_ok=True)
                tmp = SHARE_STATE_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self.state, fh)
                os.replace(tmp, SHARE_STATE_PATH)
            except OSError as err:
                log.debug("Could not write %s: %s", SHARE_STATE_PATH, err)

    # -- live settings -------------------------------------------------------

    def _init_settings(self) -> dict:
        """Current values of the tunable intervals.

        A value set from Home Assistant overrides the Configuration tab, but
        only until the Configuration tab value itself is changed: each override
        remembers the option value it was set against.
        """
        overrides = self.state.get("overrides", {})
        settings = {}
        for option, low, high in TUNABLES.values():
            configured = self.opts.get(option, TUNABLE_DEFAULTS[option])
            override = overrides.get(option)
            if override and override.get("option") == configured:
                settings[option] = override["value"]
                log.info("%s = %s (set from Home Assistant)", option, override["value"])
            else:
                if override:
                    log.info("%s changed on the Configuration tab, dropping the value set from Home Assistant", option)
                    overrides.pop(option, None)
                settings[option] = max(low, min(high, int(configured)))
        self.state["overrides"] = overrides
        return settings

    def set_setting(self, key: str, raw: str):
        option, low, high = TUNABLES[key]
        try:
            value = max(low, min(high, int(round(float(raw)))))
        except ValueError:
            log.warning("Ignoring invalid value %r for %s", raw, option)
            return
        with self.lock:
            self.settings[option] = value
            self.state["overrides"][option] = {
                "value": value,
                "option": self.opts.get(option, TUNABLE_DEFAULTS[option]),
            }
        log.info("%s set to %s from Home Assistant", option, value)
        self._save_state()
        if getattr(self, "publisher", None):  # a command can arrive while starting up
            self.publisher.publish(key, value)
        # Let the affected loop recalculate its schedule right away
        {"ping_interval": self.ping_wake,
         "speedtest_interval": self.speedtest_wake,
         "ip_check_interval": self.ip_wake}[key].set()

    def handle_command(self, key: str, payload: str):
        if key == "run_speedtest":
            if self.speedtest_running.is_set():
                log.info("Speed test already running, ignoring the button press")
                return
            log.info("Speed test requested from Home Assistant")
            self.speedtest_requested = True
            self.speedtest_wake.set()
        elif key in TUNABLES:
            self.set_setting(key, payload)
        else:
            log.debug("Ignoring command for unknown key %s", key)

    def _publish_settings(self):
        for key, (option, _, _) in TUNABLES.items():
            self.publisher.publish(key, self.settings[option])

    # -- publisher ---------------------------------------------------------

    def _make_publisher(self):
        try:
            creds = supervisor_request("/services/mqtt")["data"]
            log.info("MQTT broker found at %s:%s, using MQTT discovery", creds["host"], creds["port"])
            return MqttPublisher(creds, self.handle_command)
        except Exception as err:  # noqa: BLE001 - any failure means fall back
            log.warning(
                "No MQTT broker available (%s). Falling back to the REST API; "
                "the 'Run speed test' button and the interval controls need MQTT.", err
            )
            return RestPublisher()

    # -- ping loop ---------------------------------------------------------

    def ping_loop(self):
        targets = self.opts["ping_targets"]
        gateway = (self.opts.get("gateway_ip") or "").strip()
        with ThreadPoolExecutor(max_workers=len(targets) + 1) as pool:
            while not self.stop.is_set():
                started = utcnow()
                futures = [pool.submit(ping, t) for t in targets]
                gw_future = pool.submit(ping, gateway, 3) if gateway else None
                summary = summarize_round([f.result() for f in futures])
                gw = gw_future.result() if gw_future else None
                gateway_ok = (gw["received"] > 0) if gw else None
                self._handle_round(started, summary, gw, gateway_ok)
                # Re-read the interval each round; a change from HA wakes us early
                while not self.stop.is_set():
                    interval = self.settings["ping_interval_seconds"]
                    remaining = interval - (utcnow() - started).total_seconds()
                    if remaining <= 0:
                        break
                    if self.ping_wake.wait(max(1.0, remaining)):
                        self.ping_wake.clear()
                    else:
                        break

    def _handle_round(self, ts, summary, gw, gateway_ok):
        log.debug("round: %s", summary)
        event = self.tracker.update(ts, summary["online"], gateway_ok)
        if event:
            kind, outage = event
            if kind == "started":
                log.warning("Internet outage started at %s", outage["start"])
            else:
                log.warning(
                    "Internet back after %ss (cause: %s)", outage["duration_s"], outage["cause"]
                )
                append_csv("outages.csv", ["start", "end", "duration_s", "cause"], outage)

        pub = self.publisher.publish
        pub("online", summary["online"])
        pub("packet_loss", summary["packet_loss"])
        if not self.speedtest_running.is_set():  # a running test skews latency
            pub("latency", summary["latency"], {"targets": summary["per_target"]})
            pub("jitter", summary["jitter"])
        if gw is not None:
            pub("router_latency", gw["avg"])
        self._publish_outage_stats(ts)

        self.state["last_round"] = iso(ts)
        if event or (ts - self._last_save) > timedelta(minutes=10):
            self._save_state()

    def _publish_outage_stats(self, now):
        stats = self.tracker.stats(now)
        self.publisher.publish("outages_24h", stats["outages_24h"])
        self.publisher.publish("outages_7d", stats["outages_7d"])
        self.publisher.publish("downtime_7d", stats["downtime_7d"])
        self.publisher.publish("last_outage", stats["last_outage"], stats["last_outage_attrs"])

    # -- speed test loop ---------------------------------------------------

    @staticmethod
    def _seconds_until(last: datetime | None, interval_s: float, earliest: datetime) -> float | None:
        """Seconds until the next scheduled run, or None if scheduling is off."""
        if not interval_s:
            return None
        due = last + timedelta(seconds=interval_s) if last else earliest
        return (max(due, earliest) - utcnow()).total_seconds()

    def speedtest_loop(self):
        last = self.state.get("last_speedtest")
        if last:
            self._publish_speedtest(last)
        last_run = parse_iso(last["timestamp"]) if last else None
        earliest = utcnow() + timedelta(seconds=60)  # give the network a minute after startup
        while not self.stop.is_set():
            wait = self._seconds_until(
                last_run, self.settings["speedtest_interval_minutes"] * 60, earliest
            )
            if self.speedtest_requested or (wait is not None and wait <= 0):
                self.speedtest_requested = False
                last_run = utcnow()
                self._do_speedtest()
                continue
            # Woken by the button, an interval change, or shutdown
            self.speedtest_wake.wait(timeout=wait)
            self.speedtest_wake.clear()

    def _do_speedtest(self):
        if not self.tracker_online():
            log.info("Skipping speed test: line is down")
            return
        log.info("Running speed test")
        self.speedtest_running.set()
        try:
            result = run_speedtest((self.opts.get("speedtest_server_id") or "").strip())
        except Exception as err:  # noqa: BLE001
            log.error("Speed test failed: %s", err)
            return
        finally:
            self.speedtest_running.clear()
        log.info(
            "Speed test: %.1f down / %.1f up Mbit/s, %.1f ms (%s)",
            result["download"], result["upload"], result["ping"], result["server"],
        )
        with self.lock:
            self.state["last_speedtest"] = result
        self._save_state()
        self._publish_speedtest(result)
        append_csv(
            "speedtests.csv",
            ["timestamp", "download", "upload", "ping", "jitter", "packet_loss",
             "server", "server_id", "isp", "result_url"],
            result,
        )

    def tracker_online(self) -> bool:
        return self.tracker.active is None

    def _publish_speedtest(self, r):
        pub = self.publisher.publish
        pub("download", r["download"])
        pub("upload", r["upload"])
        pub("speedtest_ping", r["ping"])
        pub("speedtest_jitter", r["jitter"])
        pub(
            "last_speedtest",
            r["timestamp"],
            {k: r.get(k) for k in ("server", "server_id", "isp", "packet_loss", "result_url")},
        )

    # -- public IP loop ---------------------------------------------------

    def ip_loop(self):
        self._publish_ip()
        last_check = None
        earliest = utcnow() + timedelta(seconds=15)
        while not self.stop.is_set():
            wait = self._seconds_until(
                last_check, self.settings["public_ip_check_minutes"] * 60, earliest
            )
            if wait is not None and wait <= 0:
                last_check = utcnow()
                self._check_public_ip()
                continue
            self.ip_wake.wait(timeout=wait)
            self.ip_wake.clear()

    def _check_public_ip(self):
        if not self.tracker_online():
            log.debug("Skipping public IP check: line is down")
            return
        ip, source = fetch_public_ip()
        now = utcnow()
        if ip is None:
            log.warning("Could not determine the public IP address (all lookup services failed)")
            return
        change = None
        with self.lock:
            info = self.state.setdefault("public_ip", {})
            previous = info.get("ip")
            info["last_checked"] = iso(now)
            info["source"] = source
            if previous != ip:
                info.update(ip=ip, first_seen=iso(now), previous_ip=previous)
                if previous is not None:
                    change = {"time": iso(now), "old_ip": previous, "new_ip": ip}
                    history = self.state.setdefault("ip_changes", [])
                    history.append(change)
                    del history[:-MAX_IP_HISTORY]
        if change:
            log.warning("Public IP changed: %s -> %s", change["old_ip"], change["new_ip"])
            append_csv("ip_changes.csv", ["time", "old_ip", "new_ip"], change)
            try:
                supervisor_request(f"/core/api/events/{IP_CHANGED_EVENT}", "POST", change)
            except (urllib.error.URLError, OSError) as err:
                log.warning("Could not fire %s event: %s", IP_CHANGED_EVENT, err)
        elif previous is None:
            log.info("Public IP is %s", ip)
        else:
            log.debug("Public IP unchanged: %s", ip)
        if change or previous is None:
            self._save_state()
        self._publish_ip()

    def _publish_ip(self):
        info = self.state.get("public_ip") or {}
        changes = self.state.get("ip_changes", [])
        cutoff = utcnow() - timedelta(days=30)
        last = changes[-1] if changes else None
        pub = self.publisher.publish
        pub(
            "public_ip",
            info.get("ip"),
            {k: info.get(k) for k in ("first_seen", "previous_ip", "last_checked", "source")},
        )
        pub("last_ip_change", last["time"] if last else None, dict(last) if last else {})
        pub("ip_changes_30d", sum(1 for c in changes if parse_iso(c["time"]) >= cutoff))

    # -- lifecycle -----------------------------------------------------------

    def run(self):
        self._publish_settings()
        threads = [
            threading.Thread(target=self.ping_loop, name="ping", daemon=True),
            threading.Thread(target=self.speedtest_loop, name="speedtest", daemon=True),
            threading.Thread(target=self.ip_loop, name="public_ip", daemon=True),
        ]
        for t in threads:
            t.start()
        self.stop.wait()
        log.info("Stopping")
        for event in (self.ping_wake, self.speedtest_wake, self.ip_wake):
            event.set()
        self._save_state()
        self.publisher.close()


def main():
    with open(OPTIONS_PATH, encoding="utf-8") as fh:
        options = json.load(fh)
    level = getattr(logging, options.get("log_level", "info").upper(), logging.INFO)
    fmt = "%(asctime)s %(levelname)s %(message)s"
    logging.basicConfig(level=level, format=fmt)
    # Also keep a small log file in /share so it can be read over Samba
    try:
        from logging.handlers import RotatingFileHandler

        os.makedirs(SHARE_DIR, exist_ok=True)
        handler = RotatingFileHandler(
            os.path.join(SHARE_DIR, "monitor.log"), maxBytes=1_000_000, backupCount=1, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter(fmt))
        logging.getLogger().addHandler(handler)
    except OSError as err:
        log.warning("Could not open log file in %s: %s", SHARE_DIR, err)
    log.info("Fiber Line Monitor %s starting", VERSION)
    log.info("Supervisor API token: %s (%s)", "present" if TOKEN else "MISSING", TOKEN_SOURCE)
    monitor = Monitor(options)
    signal.signal(signal.SIGTERM, lambda *_: monitor.stop.set())
    signal.signal(signal.SIGINT, lambda *_: monitor.stop.set())
    monitor.run()


if __name__ == "__main__":
    main()
