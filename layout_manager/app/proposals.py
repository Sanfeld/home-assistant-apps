"""Clean-up suggestions: build them from the live layout, preview them, apply the ones you pick."""
from __future__ import annotations

import copy
import logging
import re
from typing import Any

from common import NON_SIDEBAR_PANELS, panel_title
from ha import HAClient, HAError
from resources_scan import analyse
from sidebar import get_layout, suggested_layout
from snapshots import DEFAULT_KEY, dash_key

log = logging.getLogger("layout_manager.proposals")

NETWORK_URL = "dashboard-network"
NETWORK_SOURCES = [
    # (item id, label, dashboard key, view path or None for all views)
    ("fiber", "Fiber tab from Overview", "lovelace", "fiber"),
    ("wifi", "Wi-Fi dashboard", "dashboard-wifi", None),
    ("ucg", "UCG switches dashboard (converted to sections)", "ucg-switches", None),
    ("github", "GitHub dashboard", "dashboard-github", None),
]
OLD_NETWORK_DASHBOARDS = ["dashboard-wifi", "ucg-switches", "dashboard-github"]
ORDER = ["network", "hide_old", "remove_fiber", "theme_admin", "sidebar_groups", "unused_resources", "stale_sidebar"]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "view"


def _overview_key(content: dict) -> str:
    return "lovelace" if "lovelace" in (content.get("configs") or {}) else DEFAULT_KEY


def _dash(content: dict) -> dict[str, dict]:
    return {dash_key(d.get("url_path")): d for d in content.get("dashboards") or []}


def to_sections(view: dict) -> dict:
    """Convert a classic (masonry) view into a sections view, one section per card."""
    if view.get("type") in ("sections", "panel", "sidebar") or "sections" in view:
        return copy.deepcopy(view)
    new = {k: copy.deepcopy(v) for k, v in view.items() if k not in ("cards", "type", "badges")}
    new["type"] = "sections"
    new["max_columns"] = 4
    sections = []
    for card in view.get("cards") or []:
        card = copy.deepcopy(card)
        cards = []
        if card.get("title"):
            cards.append({"type": "heading", "heading": card.pop("title"), "heading_style": "title"})
        cards.append(card)
        sections.append({"type": "grid", "cards": cards})
    new["sections"] = sections
    if view.get("badges"):
        new["badges"] = copy.deepcopy(view["badges"])
    return new


def _network_views(content: dict, picked: set[str]) -> list[dict]:
    configs = content.get("configs") or {}
    dashes = _dash(content)
    views, paths = [], set()
    for item_id, _label, key, view_path in NETWORK_SOURCES:
        if item_id not in picked:
            continue
        if key == "lovelace":
            key = _overview_key(content)
        conf = configs.get(key)
        if not isinstance(conf, dict):
            continue
        src_views = [v for v in conf.get("views") or [] if view_path is None or v.get("path") == view_path]
        single = len(src_views) == 1 and view_path is None
        for v in src_views:
            nv = to_sections(v)
            if single:
                nv["title"] = (dashes.get(key) or {}).get("title") or nv.get("title")
            path = _slug(nv.get("path") or nv.get("title") or item_id) if not single else _slug(nv["title"] or item_id)
            base, n = path, 2
            while path in paths:
                path, n = f"{base}-{n}", n + 1
            paths.add(path)
            nv["path"] = path
            views.append(nv)
    return views


async def build(ha: HAClient, content: dict) -> list[dict]:
    dashes = _dash(content)
    configs = content.get("configs") or {}
    proposals: list[dict] = []
    try:
        panels = await ha.call("get_panels") or {}
    except HAError:
        panels = {}
    titles = {k: panel_title(p) for k, p in panels.items()}
    titles.setdefault(NETWORK_URL, "Network (new)")

    # 1. Network dashboard
    if NETWORK_URL not in dashes:
        items = []
        for item_id, label, key, view_path in NETWORK_SOURCES:
            k = _overview_key(content) if key == "lovelace" else key
            conf = configs.get(k)
            views = [v for v in (conf or {}).get("views") or [] if view_path is None or v.get("path") == view_path] if isinstance(conf, dict) else []
            if views:
                items.append({"id": item_id, "label": label, "default": True,
                              "detail": ", ".join(v.get("title") or v.get("path") or "view" for v in views)})
        if items:
            items.append({"id": "admin_only", "label": "Admin only (hide it from non-admin users)", "default": False})
            proposals.append({
                "id": "network", "title": "Build one Network dashboard",
                "summary": "Copies Fiber, Wi-Fi, UCG switches and GitHub into a new Network dashboard with one tab each. "
                           "The originals are left untouched, so nothing breaks.",
                "items": items,
                "details": ["Creates dashboard “Network” at /dashboard-network (icon mdi:lan)",
                            "UCG switches is converted from the old masonry layout to sections"],
            })

    # 2. Hide the old dashboards
    old = [k for k in OLD_NETWORK_DASHBOARDS if k in dashes and dashes[k].get("show_in_sidebar", True)]
    if old:
        proposals.append({
            "id": "hide_old", "title": "Hide the old network dashboards from the sidebar",
            "summary": "They keep working at their URLs (and in automations or links); they just leave the sidebar.",
            "items": [{"id": k, "label": dashes[k].get("title", k), "default": True} for k in old],
            "warnings": [] if NETWORK_URL in dashes else ["Do this together with “Build one Network dashboard”, or you lose the sidebar links."],
        })

    # 3. Remove the Fiber tab from Overview
    ov = configs.get(_overview_key(content))
    if isinstance(ov, dict) and any(v.get("path") == "fiber" for v in ov.get("views") or []):
        proposals.append({
            "id": "remove_fiber", "title": "Remove the Fiber tab from Overview",
            "summary": "Only runs once Fiber exists in the Network dashboard, so it is never lost.",
            "details": ["Overview keeps: " + ", ".join(v.get("title") or v.get("path") for v in ov["views"] if v.get("path") != "fiber")],
        })

    # 4. Theme adjustments admin-only
    ta = dashes.get("theme-adjustments")
    if ta and not ta.get("require_admin"):
        proposals.append({
            "id": "theme_admin", "title": "Make Theme adjustments admin-only",
            "summary": "Only admins can see or open it. The sidebar groups also file it under Tools.",
        })

    # 5. Sidebar groups (only offered while none are set up; afterwards use Suggest on the Sidebar tab)
    if get_layout() is None:
        sugg, notes = await suggested_layout(ha)
        lines = []
        for g in sugg["layouts"][0]["groups"]:
            shown = [titles.get(p, p) for p in g["items"]]
            lines.append(f"{g['title'] or 'Top'}{' (collapsed)' if g['collapsed'] else ''}: {', '.join(shown) or '—'}")
        proposals.append({
            "id": "sidebar_groups", "title": "Group the sidebar",
            "summary": "Turns on collapsible sidebar groups, sorted by what each item is"
                       + (" and how often it's opened" if any("Ordered by use" in n for n in notes) else "")
                       + ". You can change it afterwards on the Sidebar tab.",
            "details": lines + ["New dashboards are placed automatically when you click Suggest on the Sidebar tab; "
                                "until then they appear under “Other” at the bottom."],
        })

    # 6. Unused resources
    yaml_texts = [f.get("text", "") for f in (content.get("yaml_files") or {}).values()]
    scan = analyse(content.get("resources") or [], configs, yaml_texts)
    unused = [r for r in scan if r["status"] == "unused"]
    if unused:
        proposals.append({
            "id": "unused_resources", "title": "Unregister unused custom cards",
            "summary": "Stops these cards loading on every dashboard. Their files stay installed. To remove them for good, "
                       "uninstall them in Marketplace afterwards (Marketplace may re-register a card it still has installed).",
            "items": [{"id": r["id"], "label": r["url"].split("?")[0].rsplit("/", 1)[-1], "default": True,
                       "detail": r["reason"] + " · provides " + ", ".join(r["names"][:3])} for r in unused],
            "resource_scan": scan,
        })

    # 7. Stale native sidebar entries (needs the signed-in user: applied by the browser)
    users = []
    for uid, us in (content.get("user_sidebars") or {}).items():
        sb = us.get("sidebar") or {}
        stale = sorted({p for p in (sb.get("panelOrder") or []) + (sb.get("hiddenPanels") or []) if p not in panels})
        if stale:
            users.append({"user_id": uid, "name": us.get("name", uid), "stale": stale})
    if users:
        proposals.append({
            "id": "stale_sidebar", "title": "Clean up stale sidebar entries",
            "summary": "Your saved sidebar order still lists panels that no longer exist. Applied for the user signed in to this browser.",
            "details": [f"{u['name']}: {', '.join(u['stale'])}" for u in users],
            "client": True, "users": users,
        })

    proposals.sort(key=lambda p: ORDER.index(p["id"]))
    return proposals


def _picked(sel: dict, pid: str, proposal: dict) -> set[str]:
    chosen = (sel.get(pid) or {}).get("items") or {}
    return {it["id"] for it in proposal.get("items") or [] if chosen.get(it["id"], it.get("default", True))}


async def apply(ha: HAClient, content: dict, selection: dict, publish_layout) -> list[str]:
    """selection: {proposal_id: {"items": {item_id: bool}}} for the proposals to apply."""
    proposals = {p["id"]: p for p in await build(ha, content)}
    out: list[str] = []
    for pid in ORDER:
        if pid not in selection:
            continue
        prop = proposals.get(pid)
        if not prop:
            out.append(f"• {pid}: no longer needed, skipped")
            continue
        if prop.get("client"):
            continue
        try:
            out += await _apply_one(ha, content, prop, _picked(selection, pid, prop), publish_layout)
        except HAError as err:
            out.append(f"✗ {prop['title']}: {err.message}")
        # later steps need to see what earlier steps did
        content = await _refresh(ha, content)
    return out


async def _refresh(ha: HAClient, content: dict) -> dict:
    from snapshots import capture_content  # local import to avoid a cycle
    return await capture_content(ha)


async def _apply_one(ha: HAClient, content: dict, prop: dict, picked: set[str], publish_layout) -> list[str]:
    pid = prop["id"]
    dashes = _dash(content)
    if pid == "network":
        views = _network_views(content, picked)
        if not views:
            return ["• Network dashboard: nothing selected"]
        await ha.call("lovelace/dashboards/create", url_path=NETWORK_URL, title="Network", icon="mdi:lan",
                      show_in_sidebar=True, require_admin="admin_only" in picked, mode="storage")
        await ha.call("lovelace/config/save", url_path=NETWORK_URL, config={"views": views})
        return [f"✓ Created the Network dashboard with tabs: {', '.join(v.get('title') or v['path'] for v in views)}"]
    if pid == "hide_old":
        out = []
        for k in picked:
            d = dashes.get(k)
            if d and d.get("show_in_sidebar", True) and d.get("mode") == "storage":
                await ha.call("lovelace/dashboards/update", dashboard_id=d["id"], show_in_sidebar=False)
                out.append(f"✓ Hid {d.get('title', k)} from the sidebar")
        return out or ["• Nothing to hide"]
    if pid == "remove_fiber":
        net = (content.get("configs") or {}).get(NETWORK_URL)
        if not isinstance(net, dict) or not any(v.get("path") == "fiber" or (v.get("title") or "").lower() == "fiber" for v in net.get("views") or []):
            return ["• Kept the Fiber tab in Overview: it isn't in the Network dashboard yet"]
        key = _overview_key(content)
        conf = copy.deepcopy(content["configs"][key])
        conf["views"] = [v for v in conf.get("views") or [] if v.get("path") != "fiber"]
        await ha.call("lovelace/config/save", url_path=None if key == DEFAULT_KEY else key, config=conf)
        return ["✓ Removed the Fiber tab from Overview"]
    if pid == "theme_admin":
        d = dashes.get("theme-adjustments")
        if d and not d.get("require_admin"):
            await ha.call("lovelace/dashboards/update", dashboard_id=d["id"], require_admin=True)
            return ["✓ Theme adjustments is now admin-only"]
        return ["• Theme adjustments was already admin-only"]
    if pid == "sidebar_groups":
        layout, _notes = await suggested_layout(ha)
        publish_layout(layout)
        return ["✓ Saved the sidebar groups (refresh the page if they don't appear within a minute)"]
    if pid == "unused_resources":
        out = []
        for r in content.get("resources") or []:
            if r.get("id") in picked:
                await ha.call("lovelace/resources/delete", resource_id=r["id"])
                out.append(f"✓ Unregistered {r['url'].split('?')[0]}")
        return out or ["• No resources selected"]
    return [f"• {pid}: nothing to do"]


def summarize(proposals: list[dict]) -> list[dict[str, Any]]:
    return [{k: v for k, v in p.items() if k != "resource_scan"} for p in proposals]


def is_sidebar_panel(url: str) -> bool:
    return url not in NON_SIDEBAR_PANELS
