"""Capture, store, compare and restore layout snapshots."""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from common import (
    APP_VERSION,
    CONFIG_DIR,
    LAYOUT_FILE,
    SNAP_DIR,
    atomic_write,
    digest,
    pretty,
    read_json,
)
from ha import HAClient, HAError

log = logging.getLogger("layout_manager.snapshots")

DEFAULT_KEY = "__default__"
# Reasons that the retention setting prunes. Everything else is kept until deleted by hand.
PRUNABLE = {"scheduled", "change", "startup", "before-edit"}
_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[a-z0-9-]+$")


def dash_key(url_path: str | None) -> str:
    return url_path or DEFAULT_KEY


def _strip_query(url: str) -> str:
    return url.split("?", 1)[0]


# --------------------------------------------------------------------- capture
async def capture_content(ha: HAClient) -> dict:
    """Read the current layout from Home Assistant. Returns snapshot content (no meta)."""
    dashboards = await ha.call("lovelace/dashboards/list") or []
    url_paths: list[str | None] = [d.get("url_path") for d in dashboards]
    if "lovelace" not in url_paths:
        url_paths.insert(0, None)

    configs: dict[str, Any] = {}
    yaml_files: dict[str, dict] = {}
    by_path = {d.get("url_path"): d for d in dashboards}
    for up in url_paths:
        key = dash_key(up)
        try:
            configs[key] = await ha.call("lovelace/config", url_path=up)
        except HAError as err:
            if err.code == "config_not_found":
                configs[key] = None
            else:
                configs[key] = {"__error__": f"{err.code}: {err.message}"}
        meta = by_path.get(up) or {}
        if meta.get("mode") == "yaml" and meta.get("filename"):
            fpath = CONFIG_DIR / meta["filename"]
            try:
                yaml_files[key] = {"filename": meta["filename"], "text": fpath.read_text(encoding="utf-8")}
            except Exception as err:  # noqa: BLE001
                yaml_files[key] = {"filename": meta["filename"], "error": str(err)}

    try:
        resources = await ha.call("lovelace/resources") or []
    except HAError:
        resources = []

    users: dict[str, str] = {}
    try:
        for u in await ha.call("config/auth/list") or []:
            if not u.get("system_generated"):
                users[u["id"]] = u.get("name") or u["id"]
    except HAError:
        pass

    user_sidebars: dict[str, Any] = {}
    for uid, name in users.items():
        data = read_json(CONFIG_DIR / ".storage" / f"frontend.user_data_{uid}", {}) or {}
        sb = (data.get("data") or {}).get("sidebar")
        if sb is not None:
            user_sidebars[uid] = {"name": name, "sidebar": sb}

    return {
        "dashboards": dashboards,
        "configs": configs,
        "yaml_files": yaml_files,
        "resources": resources,
        "sidebar_layout": read_json(LAYOUT_FILE, None),
        "user_sidebars": user_sidebars,
    }


def content_hash(content: dict) -> str:
    return digest({k: content.get(k) for k in ("dashboards", "configs", "yaml_files", "resources", "sidebar_layout", "user_sidebars")})


# ----------------------------------------------------------------------- store
class SnapshotStore:
    def __init__(self) -> None:
        SNAP_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._meta_cache: dict[str, tuple[float, dict]] = {}

    def _path(self, snap_id: str) -> Path:
        if not _ID_RE.match(snap_id):
            raise ValueError("Bad snapshot id")
        return SNAP_DIR / f"{snap_id}.json"

    def list(self) -> list[dict]:
        out = []
        for p in SNAP_DIR.glob("*.json"):
            try:
                mtime = p.stat().st_mtime
                cached = self._meta_cache.get(p.stem)
                if cached and cached[0] == mtime:
                    out.append(cached[1])
                    continue
                meta = (json.loads(p.read_text(encoding="utf-8")).get("meta") or {})
                meta["id"] = p.stem
                meta["bytes"] = p.stat().st_size
                self._meta_cache[p.stem] = (mtime, meta)
                out.append(meta)
            except Exception as err:  # noqa: BLE001
                log.warning("Skipping unreadable snapshot %s: %s", p.name, err)
        out.sort(key=lambda m: m.get("created", ""), reverse=True)
        return out

    def latest(self) -> dict | None:
        items = self.list()
        return items[0] if items else None

    def get(self, snap_id: str) -> dict:
        return json.loads(self._path(snap_id).read_text(encoding="utf-8"))

    def delete(self, snap_id: str) -> None:
        self._path(snap_id).unlink(missing_ok=True)
        self._meta_cache.pop(snap_id, None)

    def set_pinned(self, snap_id: str, pinned: bool, label: str | None = None) -> dict:
        snap = self.get(snap_id)
        snap["meta"]["pinned"] = bool(pinned)
        if label is not None:
            snap["meta"]["label"] = label
        atomic_write(self._path(snap_id), json.dumps(snap, ensure_ascii=False))
        return snap["meta"]

    def save(self, content: dict, reason: str, label: str = "", pinned: bool = False,
             ha_version: str | None = None, created: datetime | None = None) -> dict:
        created = created or datetime.now().astimezone()
        reason = re.sub(r"[^a-z0-9-]", "", reason.lower()) or "manual"
        base = f"{created:%Y%m%d-%H%M%S}-{reason}"
        snap_id, n = base, 1
        while (SNAP_DIR / f"{snap_id}.json").exists():
            n += 1
            snap_id = f"{base}{n}"
        meta = {
            "id": snap_id,
            "created": created.isoformat(timespec="seconds"),
            "reason": reason,
            "label": label,
            "pinned": pinned,
            "hash": content_hash(content),
            "ha_version": ha_version,
            "app_version": APP_VERSION,
            "counts": {
                "dashboards": len(content.get("dashboards") or []),
                "views": sum(len((c or {}).get("views") or []) for c in (content.get("configs") or {}).values() if isinstance(c, dict)),
                "resources": len(content.get("resources") or []),
                "sidebar_groups": sum(len(l.get("groups") or []) for l in ((content.get("sidebar_layout") or {}).get("layouts") or [])),
            },
        }
        atomic_write(SNAP_DIR / f"{snap_id}.json", json.dumps({"meta": meta, **content}, ensure_ascii=False))
        return meta

    async def take(self, ha: HAClient, reason: str, label: str = "", pinned: bool = False,
                   dedupe: bool = True) -> tuple[dict, bool]:
        """Take a snapshot. Returns (meta, created_new). With dedupe, an identical latest snapshot is reused."""
        async with self._lock:
            content = await capture_content(ha)
            h = content_hash(content)
            latest = self.latest()
            if dedupe and not pinned and not label and latest and latest.get("hash") == h:
                return latest, False
            return self.save(content, reason, label, pinned, ha.ha_version), True

    def prune(self, retention: int) -> list[str]:
        removed = []
        auto = [m for m in self.list() if m.get("reason") in PRUNABLE and not m.get("pinned")]
        for meta in auto[retention:]:
            self.delete(meta["id"])
            removed.append(meta["id"])
        return removed

    def import_snapshot(self, data: dict) -> dict:
        if not isinstance(data, dict) or "configs" not in data or "dashboards" not in data:
            raise ValueError("That file is not a Layout Manager snapshot")
        content = {k: data.get(k) for k in ("dashboards", "configs", "yaml_files", "resources", "sidebar_layout", "user_sidebars")}
        old = data.get("meta") or {}
        label = old.get("label") or f"Imported ({old.get('created', 'unknown date')})"
        return self.save(content, "imported", label, True, old.get("ha_version"))


# ------------------------------------------------------------------------ diff
def _udiff(a: str, b: str, a_name: str, b_name: str, limit: int = 400) -> list[str]:
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), a_name, b_name, n=2, lineterm=""))
    if len(lines) > limit:
        lines = lines[:limit] + [f"… {len(lines) - limit} more lines"]
    return lines


META_FIELDS = ("title", "icon", "show_in_sidebar", "require_admin", "mode", "filename")


def diff(old: dict, new: dict, old_name: str = "snapshot", new_name: str = "current") -> dict:
    """What changes going from `old` to `new`."""
    od = {dash_key(d.get("url_path")): d for d in old.get("dashboards") or []}
    nd = {dash_key(d.get("url_path")): d for d in new.get("dashboards") or []}
    oc, nc = old.get("configs") or {}, new.get("configs") or {}
    keys = list(dict.fromkeys([*od, *oc, *nd, *nc]))
    dashboards = []
    for k in keys:
        a_meta, b_meta = od.get(k), nd.get(k)
        title = (b_meta or a_meta or {}).get("title") or ("Overview" if k in (DEFAULT_KEY, "lovelace") else k)
        entry: dict[str, Any] = {"key": k, "url_path": None if k == DEFAULT_KEY else k, "title": title}
        in_old = k in od or k in oc
        in_new = k in nd or k in nc
        if in_old and not in_new:
            entry["status"] = "removed"
        elif in_new and not in_old:
            entry["status"] = "added"
        else:
            changes = [f for f in META_FIELDS if (a_meta or {}).get(f) != (b_meta or {}).get(f)] if a_meta and b_meta else []
            a_txt = (old.get("yaml_files") or {}).get(k, {}).get("text") or pretty(oc.get(k))
            b_txt = (new.get("yaml_files") or {}).get(k, {}).get("text") or pretty(nc.get(k))
            lines = _udiff(a_txt, b_txt, old_name, new_name) if a_txt != b_txt else []
            entry["meta_changes"] = changes
            entry["diff"] = lines
            entry["status"] = "changed" if (changes or lines) else "unchanged"
            if lines:
                entry["changed_lines"] = sum(1 for l in lines if l[:1] in "+-" and not l.startswith(("+++", "---")))
        dashboards.append(entry)

    orr = {_strip_query(r["url"]): r for r in old.get("resources") or []}
    nrr = {_strip_query(r["url"]): r for r in new.get("resources") or []}
    resources = {
        "added": [nrr[p]["url"] for p in nrr if p not in orr],
        "removed": [orr[p]["url"] for p in orr if p not in nrr],
        "changed": [f"{orr[p]['url']} → {nrr[p]['url']}" for p in orr if p in nrr and (orr[p]["url"] != nrr[p]["url"] or orr[p].get("type") != nrr[p].get("type"))],
    }
    ol, nl = old.get("sidebar_layout"), new.get("sidebar_layout")
    sidebar = {"changed": ol != nl, "diff": _udiff(pretty(ol), pretty(nl), old_name, new_name) if ol != nl else []}
    ous, nus = old.get("user_sidebars") or {}, new.get("user_sidebars") or {}
    users = []
    for uid in dict.fromkeys([*ous, *nus]):
        a, b = (ous.get(uid) or {}).get("sidebar"), (nus.get(uid) or {}).get("sidebar")
        users.append({"user_id": uid, "name": (nus.get(uid) or ous.get(uid) or {}).get("name", uid), "changed": a != b,
                      "diff": _udiff(pretty(a), pretty(b), old_name, new_name) if a != b else []})
    return {"dashboards": dashboards, "resources": resources, "sidebar_layout": sidebar, "user_sidebars": users}


# --------------------------------------------------------------------- restore
async def restore(ha: HAClient, snap: dict, opts: dict, publish_layout) -> list[str]:
    """Bring Home Assistant back to `snap`. opts:
    dashboards: list of keys to restore contents for (or True for all)
    dashboard_meta: bool, resources: bool, sidebar_layout: bool,
    remove_extra_dashboards: bool, remove_extra_resources: bool
    """
    out: list[str] = []
    current = await ha.call("lovelace/dashboards/list") or []
    cur_by = {dash_key(d.get("url_path")): d for d in current}
    snap_dash = {dash_key(d.get("url_path")): d for d in snap.get("dashboards") or []}
    sel = opts.get("dashboards", True)
    keys = list((snap.get("configs") or {}).keys()) if sel is True else list(sel or [])

    # 1. dashboard entries (title/icon/sidebar/admin) and missing dashboards
    if opts.get("dashboard_meta", True):
        for key, meta in snap_dash.items():
            if meta.get("mode") == "yaml":
                if key not in cur_by:
                    out.append(f"⚠ {meta.get('title', key)} is a YAML dashboard defined in configuration.yaml; add it back there.")
                continue
            cur = cur_by.get(key)
            fields = {f: meta[f] for f in ("title", "icon", "show_in_sidebar", "require_admin") if f in meta}
            if cur is None:
                if key in (DEFAULT_KEY,):
                    continue
                try:
                    created = await ha.call("lovelace/dashboards/create", url_path=meta["url_path"], mode="storage", **fields)
                    cur_by[key] = created
                    out.append(f"✓ Re-created dashboard {meta.get('title', key)}")
                except HAError as err:
                    out.append(f"✗ Could not re-create {meta.get('title', key)}: {err.message}")
            elif any(cur.get(f) != v for f, v in fields.items()):
                try:
                    await ha.call("lovelace/dashboards/update", dashboard_id=cur["id"], **fields)
                    out.append(f"✓ Restored settings of {meta.get('title', key)}")
                except HAError as err:
                    out.append(f"✗ Could not update {meta.get('title', key)}: {err.message}")
        if opts.get("remove_extra_dashboards"):
            for key, cur in cur_by.items():
                if key not in snap_dash and cur.get("mode") == "storage" and cur.get("id") not in ("lovelace", "map"):
                    try:
                        await ha.call("lovelace/dashboards/delete", dashboard_id=cur["id"])
                        out.append(f"✓ Removed dashboard {cur.get('title', key)} (not in snapshot)")
                    except HAError as err:
                        out.append(f"✗ Could not remove {cur.get('title', key)}: {err.message}")

    # 2. dashboard contents
    for key in keys:
        if key not in (snap.get("configs") or {}):
            continue
        conf = snap["configs"][key]
        title = (snap_dash.get(key) or {}).get("title", key)
        yf = (snap.get("yaml_files") or {}).get(key)
        if yf and "text" in yf:
            path = CONFIG_DIR / yf["filename"]
            try:
                now = path.read_text(encoding="utf-8") if path.exists() else None
                if now != yf["text"]:
                    if now is not None:
                        path.with_name(path.name + f".{datetime.now():%Y%m%d-%H%M%S}.bak").write_text(now, encoding="utf-8")
                    atomic_write(path, yf["text"])
                    await ha.call("lovelace/config", url_path=key, force=True)
                    out.append(f"✓ Restored {yf['filename']} (old file kept as .bak)")
                else:
                    out.append(f"• {title}: unchanged")
            except Exception as err:  # noqa: BLE001
                out.append(f"✗ Could not write {yf['filename']}: {err}")
            continue
        if isinstance(conf, dict) and "__error__" in conf:
            out.append(f"• {title}: not captured in this snapshot ({conf['__error__']})")
            continue
        url_path = None if key == DEFAULT_KEY else key
        try:
            if conf is None:
                await ha.call("lovelace/config/delete", url_path=url_path)
                out.append(f"✓ {title}: reset to auto-generated")
            else:
                try:
                    now = await ha.call("lovelace/config", url_path=url_path)
                except HAError:
                    now = None
                if digest(now) == digest(conf):
                    out.append(f"• {title}: unchanged")
                else:
                    await ha.call("lovelace/config/save", url_path=url_path, config=conf)
                    out.append(f"✓ Restored contents of {title}")
        except HAError as err:
            out.append(f"✗ {title}: {err.message}")

    # 3. resources
    if opts.get("resources", True):
        cur_res = await ha.call("lovelace/resources") or []
        cur_by_path = {_strip_query(r["url"]): r for r in cur_res}
        snap_paths = set()
        for r in snap.get("resources") or []:
            p = _strip_query(r["url"])
            snap_paths.add(p)
            cur = cur_by_path.get(p)
            try:
                if cur is None:
                    await ha.call("lovelace/resources/create", res_type=r.get("type", "module"), url=r["url"])
                    out.append(f"✓ Re-added resource {r['url']}")
                elif cur["url"] != r["url"] or cur.get("type") != r.get("type"):
                    await ha.call("lovelace/resources/update", resource_id=cur["id"], res_type=r.get("type", "module"), url=r["url"])
                    out.append(f"✓ Restored resource {r['url']}")
            except HAError as err:
                out.append(f"✗ Resource {r['url']}: {err.message}")
        if opts.get("remove_extra_resources"):
            for p, cur in cur_by_path.items():
                if p not in snap_paths and "layout_manager" not in p:
                    try:
                        await ha.call("lovelace/resources/delete", resource_id=cur["id"])
                        out.append(f"✓ Removed resource {cur['url']} (not in snapshot)")
                    except HAError as err:
                        out.append(f"✗ Resource {cur['url']}: {err.message}")

    # 4. our sidebar groups
    if opts.get("sidebar_layout", True) and "sidebar_layout" in snap:
        if read_json(LAYOUT_FILE, None) != snap["sidebar_layout"]:
            publish_layout(snap["sidebar_layout"])
            out.append("✓ Restored sidebar groups" if snap["sidebar_layout"] else "✓ Turned sidebar groups off (none in this snapshot)")
    if not out:
        out.append("Nothing to restore: everything already matches.")
    return out
