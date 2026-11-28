"""Shared paths, constants and small helpers."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

APP_VERSION = "1.1.1"


def load_container_env() -> None:
    """s6-overlay keeps the container's environment (SUPERVISOR_TOKEN, TZ, ...) in files and doesn't
    always pass it to the main process. Copy anything missing into os.environ and apply the time zone."""
    for base in ("/run/s6/container_environment", "/var/run/s6/container_environment"):
        try:
            names = os.listdir(base)
        except OSError:
            continue
        for name in names:
            if name in os.environ:
                continue
            try:
                with open(os.path.join(base, name), encoding="utf-8") as f:
                    os.environ[name] = f.read().strip()
            except OSError:
                continue
        break
    if not os.environ.get("SUPERVISOR_TOKEN") and os.environ.get("HASSIO_TOKEN"):
        os.environ["SUPERVISOR_TOKEN"] = os.environ["HASSIO_TOKEN"]
    try:
        import time
        time.tzset()
    except AttributeError:
        pass


load_container_env()


def _config_dir() -> Path:
    env = os.environ.get("LM_CONFIG_DIR")
    if env:
        return Path(env)
    for cand in ("/homeassistant", "/config"):
        if Path(cand, ".storage").exists():
            return Path(cand)
    return Path("/homeassistant")


CONFIG_DIR = _config_dir()
SHARE_DIR = Path(os.environ.get("LM_SHARE_DIR", "/share/layout_manager"))
SNAP_DIR = SHARE_DIR / "snapshots"
LAYOUT_FILE = SHARE_DIR / "sidebar.json"
WWW_DIR = CONFIG_DIR / "www" / "layout_manager"
MODULE_NAME = "layout-manager-sidebar.js"
MODULE_URL_PATH = "/local/layout_manager/" + MODULE_NAME
OPTIONS_FILE = Path(os.environ.get("LM_OPTIONS", "/data/options.json"))
APP_DIR = Path(__file__).resolve().parent

DEFAULT_OPTIONS = {
    "schedule_time": "03:30",
    "snapshot_on_change": True,
    "change_delay_minutes": 10,
    "retention": 30,
    "sidebar_module": True,
    "log_level": "info",
}

# Built-in panels whose get_panels title is a translation key
BUILTIN_TITLES = {
    "lovelace": "Overview",
    "history": "History",
    "logbook": "Logbook",
    "energy": "Energy",
    "map": "Map",
    "todo": "To-do lists",
    "media-browser": "Media",
    "light": "Lights",
    "security": "Security",
    "climate": "Climate",
    "home": "Home",
    "maintenance": "Maintenance",
    "marketplace": "Marketplace",
    "hacs": "HACS",
    "calendar": "Calendar",
    "config": "Settings",
    "developer-tools": "Developer tools",
}
# Panels that are never shown as normal sidebar items
NON_SIDEBAR_PANELS = {"config", "profile", "notfound", "app", "_my_redirect", "developer-tools"}


def load_options() -> dict:
    opts = dict(DEFAULT_OPTIONS)
    try:
        opts.update(json.loads(OPTIONS_FILE.read_text()))
    except FileNotFoundError:
        pass
    except Exception:  # noqa: BLE001
        pass
    return opts


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def pretty(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except Exception:  # noqa: BLE001
        return default


def panel_title(panel: dict) -> str:
    url = panel.get("url_path") or ""
    title = panel.get("title")
    if url in BUILTIN_TITLES and (not title or title == url or title.replace("_", "-") == url):
        return BUILTIN_TITLES[url]
    if title in ("media_browser",):
        return "Media"
    return title or url
