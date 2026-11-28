"""Sidebar groups: layout file, publishing to /local, and module registration."""
from __future__ import annotations

import json
import logging
import re
import shutil

from common import (
    NON_SIDEBAR_PANELS,
    panel_title,
    APP_DIR,
    APP_VERSION,
    CONFIG_DIR,
    LAYOUT_FILE,
    MODULE_NAME,
    MODULE_URL_PATH,
    WWW_DIR,
    atomic_write,
    read_json,
)
from ha import HAClient, HAError

log = logging.getLogger("layout_manager.sidebar")

_ID_RE = re.compile(r"[^a-z0-9_-]+")


def validate_layout(layout: dict) -> dict:
    """Normalise a layout coming from the UI. Raises ValueError on bad input."""
    if not isinstance(layout, dict) or not isinstance(layout.get("layouts"), list):
        raise ValueError("Layout must have a 'layouts' list")
    clean = {"version": 1, "enabled": bool(layout.get("enabled", True)),
             "track_usage": bool(layout.get("track_usage", True)), "layouts": []}
    for i, lay in enumerate(layout["layouts"]):
        if not isinstance(lay, dict):
            raise ValueError(f"Layout {i + 1} is not an object")
        groups, seen_ids, seen_items = [], set(), set()
        for g in lay.get("groups") or []:
            gid = _ID_RE.sub("-", str(g.get("id") or g.get("title") or "group").lower()).strip("-") or "group"
            while gid in seen_ids:
                gid += "-2"
            seen_ids.add(gid)
            items = []
            for it in g.get("items") or []:
                it = str(it)
                if it and it not in seen_items:
                    items.append(it)
                    seen_items.add(it)
            groups.append({"id": gid, "title": str(g.get("title") or "")[:40],
                           "collapsed": bool(g.get("collapsed")), "items": items})
        clean["layouts"].append({
            "name": str(lay.get("name") or f"Layout {i + 1}")[:40],
            "users": [str(u) for u in lay.get("users") or [] if str(u)] or ["*"],
            "devices": [str(d) for d in lay.get("devices") or [] if str(d)],
            "ungrouped": "top" if lay.get("ungrouped") == "top" else "bottom",
            "ungrouped_title": str(lay.get("ungrouped_title", "Other"))[:40],
            "hidden": list(dict.fromkeys(str(h) for h in lay.get("hidden") or [])),
            "groups": groups,
        })
    if not clean["layouts"]:
        raise ValueError("At least one layout is needed")
    return clean


def get_layout() -> dict | None:
    return read_json(LAYOUT_FILE, None)


def publish_layout(layout: dict | None) -> None:
    """Save the layout (source of truth in /share) and the copy the browser reads from /local."""
    WWW_DIR.mkdir(parents=True, exist_ok=True)
    if layout is None:
        LAYOUT_FILE.unlink(missing_ok=True)
        (WWW_DIR / "sidebar.json").unlink(missing_ok=True)
        return
    text = json.dumps(layout, indent=2, ensure_ascii=False)
    atomic_write(LAYOUT_FILE, text)
    atomic_write(WWW_DIR / "sidebar.json", text)


def module_resource_url() -> str:
    return f"{MODULE_URL_PATH}?v={APP_VERSION}"


def extra_module_url_present() -> bool:
    try:
        return "layout_manager/" + MODULE_NAME in (CONFIG_DIR / "configuration.yaml").read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return False


async def install_module(ha: HAClient) -> list[str]:
    """Copy the module to /config/www/layout_manager and register it as a dashboard resource."""
    out = []
    WWW_DIR.mkdir(parents=True, exist_ok=True)
    src = APP_DIR / "frontend" / MODULE_NAME
    dst = WWW_DIR / MODULE_NAME
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        shutil.copyfile(src, dst)
        out.append(f"Copied {MODULE_NAME} to www/layout_manager")
    layout = get_layout()
    if layout is not None and read_json(WWW_DIR / "sidebar.json", None) != layout:
        publish_layout(layout)
    if extra_module_url_present():
        out.append("Loaded via frontend: extra_module_url, no resource needed")
        await _remove_resource(ha, out)
        return out
    try:
        resources = await ha.call("lovelace/resources") or []
    except HAError as err:
        out.append(f"Could not read dashboard resources: {err.message}")
        return out
    want = module_resource_url()
    mine = [r for r in resources if MODULE_URL_PATH in r.get("url", "")]
    try:
        if not mine:
            await ha.call("lovelace/resources/create", res_type="module", url=want)
            out.append("Registered the sidebar module as a dashboard resource")
        elif mine[0]["url"] != want:
            await ha.call("lovelace/resources/update", resource_id=mine[0]["id"], res_type="module", url=want)
            out.append("Updated the sidebar module resource version")
        for extra in mine[1:]:
            await ha.call("lovelace/resources/delete", resource_id=extra["id"])
    except HAError as err:
        out.append(f"Could not register the resource: {err.message}")
    return out


async def _remove_resource(ha: HAClient, out: list[str]) -> None:
    try:
        for r in await ha.call("lovelace/resources") or []:
            if MODULE_URL_PATH in r.get("url", ""):
                await ha.call("lovelace/resources/delete", resource_id=r["id"])
                out.append("Removed the duplicate dashboard resource")
    except HAError:
        pass


async def module_status(ha: HAClient) -> dict:
    registered = False
    try:
        registered = any(MODULE_URL_PATH in r.get("url", "") for r in await ha.call("lovelace/resources") or [])
    except Exception:  # noqa: BLE001
        pass
    return {
        "file_installed": (WWW_DIR / MODULE_NAME).exists(),
        "resource_registered": registered,
        "extra_module_url": extra_module_url_present(),
        "layout_saved": LAYOUT_FILE.exists(),
        "resource_url": module_resource_url(),
        "extra_module_path": MODULE_URL_PATH,
    }


async def sidebar_panels(ha: HAClient) -> list[dict]:
    """Everything that can appear in the sidebar, with a readable title."""
    panels = await ha.call("get_panels") or {}
    dashboards = {d.get("url_path"): d for d in await ha.call("lovelace/dashboards/list") or []}
    plist = []
    for url, p in panels.items():
        if url in NON_SIDEBAR_PANELS or (not p.get("title") and not p.get("icon")):
            continue
        d = dashboards.get(url) or {}
        plist.append({"url": url, "title": panel_title(p), "icon": p.get("icon") or d.get("icon"),
                      "admin": bool(p.get("require_admin") or d.get("require_admin")),
                      "in_sidebar": d.get("show_in_sidebar", True)})
    for url, d in dashboards.items():  # dashboards hidden from the sidebar may have no panel entry
        if url and url not in panels:
            plist.append({"url": url, "title": d.get("title", url), "icon": d.get("icon"),
                          "admin": bool(d.get("require_admin")), "in_sidebar": False})
    return sorted(plist, key=lambda x: x["title"].lower())


async def suggested_layout(ha: HAClient, use_usage: bool = True) -> tuple[dict, list[str]]:
    """A complete layout file for everyone, worked out from the current sidebar items."""
    from suggest import read_usage, suggest  # local import keeps module load order simple
    res = suggest(await sidebar_panels(ha), None, read_usage(None, None) if use_usage else {}, use_usage=use_usage)
    return {"version": 1, "enabled": True, "track_usage": True, "layouts": [res["layout"]]}, res["notes"]
