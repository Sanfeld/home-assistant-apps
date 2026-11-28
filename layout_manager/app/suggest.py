"""Suggest a sidebar layout from what each item is and how often it is opened."""
from __future__ import annotations

import re
import time
from datetime import date, timedelta
from typing import Any

from common import CONFIG_DIR, NON_SIDEBAR_PANELS, panel_title, read_json

USAGE_KEY = "layout_manager_usage"
MIN_VISITS = 20          # below this, usage isn't used for ordering
MIN_DAYS = 3             # ... or if it covers fewer days
HIDE_AFTER_DAYS = 21     # only move items to "Rarely used" once this much history exists
WINDOW_DAYS = 30

# id, title, collapsed by default, keywords (title/url), icon prefixes
CATEGORIES: list[tuple[str, str, bool, tuple[str, ...], tuple[str, ...]]] = [
    ("main", "", False,
     ("overview", "home", "light", "lamp", "climate", "heat", "thermostat", "security", "alarm", "lock", "door",
      "camera", "todo", "to-do", "shopping", "calendar", "garden", "garage", "car", "trooper", "kitchen", "room"),
     ("mdi:home", "mdi:lamp", "mdi:lightbulb", "mdi:thermometer", "mdi:home-thermometer", "mdi:security",
      "mdi:shield-home", "mdi:lock", "mdi:cctv", "mdi:clipboard-list", "mdi:calendar", "mdi:car")),
    ("media", "Media", False,
     ("music", "audio", "media", "moode", "sonos", "spotify", "radio", "speaker", "tv", "television", "movie",
      "photo", "foto", "picture", "image", "plex", "jellyfin", "kodi", "player"),
     ("mdi:music", "mdi:speaker", "mdi:play", "mdi:spotify", "mdi:radio", "mdi:television", "mdi:image",
      "mdi:camera-image", "mdi:filmstrip", "mdi:movie", "mdi:album", "mdi:headphones")),
    ("network", "Network & system", False,
     ("network", "wifi", "wi-fi", "unifi", "ucg", "router", "fiber", "fibre", "internet", "wan", "lan", "github",
      "server", "system", "maintenance", "backup", "zigbee", "z-wave", "zwave", "mqtt", "battery", "batteries",
      "health", "update", "printer", "ups", "nas", "proxmox"),
     ("mdi:wifi", "mdi:lan", "mdi:router", "mdi:server", "mdi:network", "mdi:check-network", "mdi:github",
      "mdi:wan", "mdi:ethernet", "mdi:battery", "mdi:wrench", "mdi:zigbee", "mdi:z-wave", "mdi:printer")),
    ("history", "History", False,
     ("history", "logbook", "activity", "energy", "power", "statistics", "map", "log"),
     ("mdi:chart", "mdi:format-list-bulleted-type", "mdi:lightning-bolt", "mdi:map", "mdi:flash")),
    ("tools", "Tools", True,
     ("theme", "editor", "terminal", "ssh", "esphome", "phpmyadmin", "database", "marketplace", "hacs",
      "developer", "debug", "test", "admin", "config", "studio", "code", "node-red", "zigbee2mqtt", "frigate"),
     ("mdi:console", "mdi:database", "mdi:store", "mdi:theme", "mdi:code", "mdi:hammer", "mdi:tools",
      "mdi:esphome", "mdi:file-document-edit")),
]
CATEGORY_IDS = [c[0] for c in CATEGORIES]
# Fixed homes for built-in panels (keyword matching is only for user dashboards and apps)
BUILTIN_HOME = {
    "lovelace": "main", "home": "main", "light": "main", "climate": "main", "security": "main", "todo": "main",
    "calendar": "main", "map": "history", "history": "history", "logbook": "history", "energy": "history",
    "media-browser": "media", "maintenance": "network", "marketplace": "tools", "hacs": "tools",
    "developer-tools": "tools",
}
MAIN_FIRST = ["lovelace", "home", "light", "climate", "security"]


def _days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def _words(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "


def classify(panel: dict) -> tuple[str, str]:
    """Return (category id, reason) for one sidebar item."""
    url = panel["url"]
    if url in BUILTIN_HOME:
        return BUILTIN_HOME[url], "built-in panel"
    if panel.get("admin"):
        return "tools", "admin only"
    hay = _words(f"{panel.get('title', '')} {url.replace('dashboard-', '')}")
    icon = (panel.get("icon") or "").lower()
    best, best_score, why = None, 0, ""
    for cid, _t, _c, words, icons in CATEGORIES:
        score, hit = 0, ""
        for w in words:
            w = re.sub(r"[^a-z0-9]+", " ", w).strip()
            if f" {w} " in hay or (len(w) > 4 and w in hay):
                score += 2
                hit = hit or f"name matches “{w}”"
        if any(icon.startswith(p) for p in icons):
            score += 1
            hit = hit or f"icon {icon}"
        if score > best_score:
            best, best_score, why = cid, score, hit
    if best:
        return best, why
    return "main", "everyday dashboard"


# ----------------------------------------------------------------------- usage
def read_usage(user_ids: list[str] | None, device_names: list[str] | None,
               live: dict[str, dict] | None = None) -> dict[str, dict[str, int]]:
    """Visits per panel per day, from every user's stored usage (or only the given users/devices).
    `live` ({user_id: usage data}) replaces what is on disk for those users, since Home Assistant
    writes user data to disk with a delay."""
    out: dict[str, dict[str, int]] = {}
    want_devices = {d.lower() for d in device_names or [] if d}
    sources: dict[str, dict] = {}
    for f in (CONFIG_DIR / ".storage").glob("frontend.user_data_*"):
        uid = f.name.split("frontend.user_data_", 1)[1]
        sources[uid] = ((read_json(f, {}) or {}).get("data") or {}).get(USAGE_KEY) or {}
    sources.update({k: v or {} for k, v in (live or {}).items()})
    for uid, data in sources.items():
        if user_ids is not None and uid not in user_ids:
            continue
        for dev in (data.get("devices") or {}).values():
            if want_devices and str(dev.get("name") or "").lower() not in want_devices:
                continue
            for panel, info in (dev.get("panels") or {}).items():
                days = out.setdefault(panel, {})
                for day, n in (info.get("days") or {}).items():
                    days[day] = days.get(day, 0) + int(n or 0)
    return out


def _usage_stats(raw: dict[str, dict[str, int]], today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    start = (today - timedelta(days=WINDOW_DAYS - 1)).isoformat()
    week = (today - timedelta(days=6)).isoformat()
    all_days = sorted({d for days in raw.values() for d in days})
    score, visits = {}, {}
    for panel, days in raw.items():
        v30 = sum(n for d, n in days.items() if d >= start)
        v7 = sum(n for d, n in days.items() if d >= week)
        visits[panel] = v30
        score[panel] = v30 + v7  # last week counts double
    span = (date.fromisoformat(all_days[-1]) - date.fromisoformat(all_days[0])).days + 1 if all_days else 0
    total = sum(visits.values())
    return {"score": score, "visits": visits, "total": total, "span_days": span,
            "enough": total >= MIN_VISITS and span >= MIN_DAYS}


# --------------------------------------------------------------------- suggest
def suggest(panels: list[dict], current: dict | None, usage_raw: dict[str, dict[str, int]],
            base_name: str = "Everyone", users: list[str] | None = None, devices: list[str] | None = None,
            use_usage: bool = True, present: list[str] | None = None) -> dict:
    """Build one layout. `panels`: [{url,title,icon,admin,in_sidebar}]. `current`: the layout being replaced.
    `present`: the items the browser's sidebar actually shows, if known; others are never called rarely used."""
    items = [p for p in panels if p.get("in_sidebar", True) and p["url"] not in NON_SIDEBAR_PANELS]
    stats = _usage_stats(usage_raw) if use_usage else {"enough": False, "total": 0, "span_days": 0, "score": {}, "visits": {}}
    usage_on = stats["enough"]
    cur_pos: dict[str, int] = {}
    if current:
        n = 0
        for g in current.get("groups") or []:
            for it in g.get("items") or []:
                cur_pos.setdefault(it, n)
                n += 1

    notes: list[str] = []
    buckets: dict[str, list[str]] = {cid: [] for cid in CATEGORY_IDS}
    reasons: dict[str, str] = {}
    for p in items:
        cid, why = classify(p)
        buckets[cid].append(p["url"])
        reasons[p["url"]] = why

    title_of = {p["url"]: p["title"] for p in items}

    def order_key(url: str):
        main_rank = MAIN_FIRST.index(url) if url in MAIN_FIRST else len(MAIN_FIRST)
        use = -stats["score"].get(url, 0) if usage_on else 0
        return (main_rank if url in MAIN_FIRST else len(MAIN_FIRST), use, cur_pos.get(url, 10_000), title_of[url].lower())

    hidden: list[str] = []
    rare: list[str] = []
    if usage_on and stats["span_days"] >= HIDE_AFTER_DAYS:
        for cid in CATEGORY_IDS:
            if cid == "tools":  # admin tools are already tucked away
                continue
            for url in list(buckets[cid]):
                if (url in BUILTIN_HOME or stats["visits"].get(url, 0) > 0
                        or (present is not None and url not in present)):
                    continue
                buckets[cid].remove(url)
                rare.append(url)
        if rare:
            notes.append(f"Moved to “Rarely used” (not opened in {WINDOW_DAYS} days): " + ", ".join(title_of[u] for u in rare))

    groups = []
    for cid, title, collapsed, _w, _i in CATEGORIES:
        urls = sorted(buckets[cid], key=order_key)
        if not urls:
            continue
        group_visits = sum(stats["visits"].get(u, 0) for u in urls)
        if usage_on and cid != "main":
            share = group_visits / stats["total"] if stats["total"] else 0
            was = collapsed
            collapsed = share < 0.03
            if collapsed != was:
                notes.append(f"{title}: {'collapsed, rarely opened' if collapsed else 'left open, you use it'} "
                             f"({group_visits} visits in {WINDOW_DAYS} days)")
        groups.append({"id": cid, "title": title, "collapsed": collapsed, "items": urls, "_score": group_visits})

    if usage_on:
        head, tail = [g for g in groups if g["id"] == "main"], [g for g in groups if g["id"] != "main"]
        tools = [g for g in tail if g["id"] == "tools"]
        rest = sorted([g for g in tail if g["id"] != "tools"], key=lambda g: -g["_score"])
        rare_group = [{"id": "rare", "title": "Rarely used", "collapsed": True,
                       "items": sorted(rare, key=lambda u: title_of[u].lower()), "_score": 0}] if rare else []
        groups = head + rest + rare_group + tools
        top = sorted(stats["visits"].items(), key=lambda kv: -kv[1])[:3]
        notes.insert(0, f"Ordered by use: {stats['total']} visits over {_days(stats['span_days'])}. Most opened: "
                     + ", ".join(f"{title_of.get(u, u)} ({n})" for u, n in top if u in title_of))
    elif use_usage:
        notes.insert(0, f"Sorted by type only: not enough usage counted yet ({stats['total']} visits over "
                     f"{_days(stats['span_days'])}; needs {MIN_VISITS} over {MIN_DAYS}+ days). Suggest again later to order by use.")
    for g in groups:
        g.pop("_score", None)

    placed = [f"{title_of[u]} → {next(g['title'] or 'Top' for g in groups if u in g['items'])} ({reasons[u]})"
              for u in title_of if u not in rare and reasons[u] not in ("built-in panel",)]
    layout = {
        "name": base_name, "users": users or ["*"], "devices": devices or [],
        "ungrouped": (current or {}).get("ungrouped", "bottom"),
        "ungrouped_title": (current or {}).get("ungrouped_title", "Other"),
        "hidden": hidden, "groups": groups,
    }
    return {"layout": layout, "notes": notes, "placed": placed,
            "usage": {"visits": stats["total"], "days": stats["span_days"], "used": usage_on,
                      "per_item": {title_of.get(u, u): n for u, n in sorted(stats["visits"].items(), key=lambda kv: -kv[1]) if u in title_of}}}


def now_ms() -> int:
    return int(time.time() * 1000)
