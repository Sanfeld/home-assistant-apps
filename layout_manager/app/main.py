"""Layout Manager: web UI (ingress), scheduler and change watcher."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta

from aiohttp import web

import proposals as props
import sidebar as sb
import suggest
from common import APP_DIR, APP_VERSION, load_options
from ha import HAClient, HAError
from snapshots import SnapshotStore, capture_content, diff, restore

log = logging.getLogger("layout_manager")
INGRESS_IPS = {"172.30.32.2", "127.0.0.1", "::1"}


class App:
    def __init__(self) -> None:
        self.opts = load_options()
        self.ha = HAClient()
        self.store = SnapshotStore()
        self.next_run: datetime | None = None
        self.change_task: asyncio.Task | None = None
        self.last_event: str | None = None
        self.busy = asyncio.Lock()

    # ------------------------------------------------------------ background
    async def start(self, _app=None) -> None:
        await self.ha.start()
        asyncio.create_task(self._startup())
        asyncio.create_task(self._scheduler())

    async def _startup(self) -> None:
        try:
            await asyncio.wait_for(self.ha.connected.wait(), timeout=300)
        except asyncio.TimeoutError:
            log.error("Could not reach Home Assistant after 5 minutes; still retrying in the background")
            await self.ha.connected.wait()
        if self.opts.get("sidebar_module"):
            for line in await sb.install_module(self.ha):
                log.info(line)
        if self.opts.get("snapshot_on_change"):
            for et in ("lovelace_updated", "panels_updated"):
                await self.ha.subscribe(et, self._on_change)
        await self._snapshot("startup")

    async def _scheduler(self) -> None:
        while True:
            hh, mm = (int(x) for x in str(self.opts.get("schedule_time", "03:30")).split(":"))
            now = datetime.now().astimezone()
            nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
            self.next_run = nxt
            await asyncio.sleep(max(1, (nxt - datetime.now().astimezone()).total_seconds()))
            await self._snapshot("scheduled")

    def _on_change(self, event: dict) -> None:
        self.last_event = f"{event.get('event_type')} {((event.get('data') or {}).get('url_path') or '')}".strip()
        if self.change_task and not self.change_task.done():
            self.change_task.cancel()
        self.change_task = asyncio.create_task(self._delayed_change())

    async def _delayed_change(self) -> None:
        try:
            await asyncio.sleep(60 * int(self.opts.get("change_delay_minutes", 10)))
        except asyncio.CancelledError:
            return
        await self._snapshot("change")

    async def _snapshot(self, reason: str, label: str = "", pinned: bool = False, dedupe: bool = True) -> dict | None:
        try:
            meta, new = await self.store.take(self.ha, reason, label, pinned, dedupe)
        except asyncio.TimeoutError:
            log.error("Snapshot (%s) failed: Home Assistant did not answer in time (is the app connected? see the warnings above)", reason)
            return None
        except Exception as err:  # noqa: BLE001
            log.error("Snapshot (%s) failed: %s: %s", reason, type(err).__name__, err)
            return None
        if new:
            log.info("Snapshot %s taken (%s)", meta["id"], reason)
            removed = self.store.prune(int(self.opts.get("retention", 30)))
            if removed:
                log.info("Pruned %d old snapshot(s)", len(removed))
        else:
            log.info("No layout changes since %s; %s snapshot skipped", meta["id"], reason)
        await self._publish_sensor()
        return meta

    async def _publish_sensor(self) -> None:
        items = self.store.list()
        latest = items[0] if items else None
        await self.ha.set_state(
            "sensor.layout_manager_last_snapshot",
            latest["created"] if latest else "unknown",
            {
                "friendly_name": "Layout Manager last snapshot",
                "device_class": "timestamp",
                "icon": "mdi:view-dashboard-edit",
                "snapshots": len(items),
                "last_reason": latest.get("reason") if latest else None,
                "last_id": latest.get("id") if latest else None,
                "next_scheduled": self.next_run.isoformat(timespec="minutes") if self.next_run else None,
            },
        )

    # ------------------------------------------------------------------- api
    async def status(self, _req: web.Request) -> web.Response:
        items = self.store.list()
        module = await sb.module_status(self.ha) if self.ha.connected.is_set() else {}
        return web.json_response({
            "version": APP_VERSION,
            "connected": self.ha.connected.is_set(),
            "ha_version": self.ha.ha_version,
            "options": self.opts,
            "snapshots": len(items),
            "latest": items[0] if items else None,
            "next_run": self.next_run.isoformat(timespec="minutes") if self.next_run else None,
            "pending_change": bool(self.change_task and not self.change_task.done()),
            "last_event": self.last_event,
            "module": module,
        })

    async def list_snapshots(self, _req):
        return web.json_response(self.store.list())

    async def create_snapshot(self, req):
        body = await _body(req)
        meta = await self._snapshot("manual", str(body.get("label") or "")[:80], bool(body.get("pinned", True)), dedupe=False)
        if not meta:
            msg = ("Snapshot failed: not connected to Home Assistant, see the app log" if not self.ha.connected.is_set()
                   else "Snapshot failed, see the app log")
            raise web.HTTPInternalServerError(text=msg)
        return web.json_response(meta)

    async def get_snapshot(self, req):
        snap = self._get(req)
        headers = {}
        if req.query.get("download"):
            headers["Content-Disposition"] = f'attachment; filename="layout-{snap["meta"]["id"]}.json"'
        return web.json_response(snap, headers=headers, dumps=lambda o: json.dumps(o, ensure_ascii=False, indent=1))

    async def delete_snapshot(self, req):
        self.store.delete(req.match_info["sid"])
        await self._publish_sensor()
        return web.json_response({"ok": True})

    async def pin_snapshot(self, req):
        body = await _body(req)
        return web.json_response(self.store.set_pinned(req.match_info["sid"], bool(body.get("pinned")), body.get("label")))

    async def import_snapshot(self, req):
        try:
            meta = self.store.import_snapshot(await req.json())
        except ValueError as err:
            raise web.HTTPBadRequest(text=str(err))
        return web.json_response(meta)

    async def diff_snapshot(self, req):
        snap = self._get(req)
        against = req.query.get("against", "current")
        if against == "current":
            other, name = await capture_content(self.ha), "now"
        else:
            other, name = self.store.get(against), against
        return web.json_response(diff(snap, other, snap["meta"]["id"], name))

    async def restore_snapshot(self, req):
        snap = self._get(req)
        opts = await _body(req)
        async with self.busy:
            pre = await self._snapshot("before-restore", f"Before restoring {snap['meta']['id']}", dedupe=True)
            log_lines = await restore(self.ha, snap, opts, sb.publish_layout)
        return web.json_response({"log": log_lines, "safety_snapshot": pre and pre["id"],
                                  "user_sidebars": snap.get("user_sidebars") if opts.get("my_native_sidebar") else None})

    async def get_proposals(self, _req):
        content = await capture_content(self.ha)
        return web.json_response(props.summarize(await props.build(self.ha, content)))

    async def apply_proposals(self, req):
        body = await _body(req)
        selection = body.get("selection") or {}
        async with self.busy:
            pre = await self._snapshot("before-apply", "Before clean-up", dedupe=True)
            content = await capture_content(self.ha)
            lines = await props.apply(self.ha, content, selection, sb.publish_layout)
        return web.json_response({"log": lines, "safety_snapshot": pre and pre["id"]})

    async def get_sidebar(self, _req):
        users = []
        try:
            users = [{"id": u["id"], "name": u.get("name")} for u in await self.ha.call("config/auth/list") or []
                     if not u.get("system_generated")]
        except HAError:
            pass
        suggested, _notes = await sb.suggested_layout(self.ha, use_usage=False)
        return web.json_response({"layout": sb.get_layout(), "default": suggested,
                                  "panels": await sb.sidebar_panels(self.ha), "users": users})

    async def suggest_sidebar(self, req):
        """Suggest groups for one layout. Body: {layout: <one layout>, use_usage: bool}."""
        body = await _body(req)
        target = body.get("layout") or {}
        users = await self.ha.call("config/auth/list") or []
        names = [str(u).lower() for u in target.get("users") or ["*"]]
        devices = [d for d in target.get("devices") or [] if d]
        if devices:
            user_ids = None
        elif "*" in names:
            user_ids = None
        else:
            user_ids = [u["id"] for u in users if (u.get("name") or "").lower() in names or u["id"].lower() in names]
        live = body.get("live") or {}
        live = {live["user_id"]: live.get("data") or {}} if isinstance(live, dict) and live.get("user_id") else None
        usage = suggest.read_usage(user_ids, devices or None, live)
        res = suggest.suggest(await sb.sidebar_panels(self.ha), target, usage,
                              base_name=target.get("name") or "Everyone", users=target.get("users") or ["*"],
                              devices=devices, use_usage=bool(body.get("use_usage", True)),
                              present=body.get("present") if isinstance(body.get("present"), list) else None)
        return web.json_response(res)

    async def put_sidebar(self, req):
        body = await _body(req)
        try:
            layout = sb.validate_layout(body.get("layout")) if body.get("layout") is not None else None
        except ValueError as err:
            raise web.HTTPBadRequest(text=str(err))
        await self._snapshot("before-edit", dedupe=True)
        sb.publish_layout(layout)
        return web.json_response({"ok": True, "layout": layout})

    async def get_dashboards(self, _req):
        return web.json_response(await self.ha.call("lovelace/dashboards/list") or [])

    async def patch_dashboard(self, req):
        body = await _body(req)
        fields = {k: body[k] for k in ("title", "icon", "show_in_sidebar", "require_admin") if k in body}
        if "icon" in fields and not fields["icon"]:
            fields["icon"] = None
        await self._snapshot("before-edit", dedupe=True)
        try:
            res = await self.ha.call("lovelace/dashboards/update", dashboard_id=req.match_info["did"], **fields)
        except HAError as err:
            raise web.HTTPBadRequest(text=err.message)
        return web.json_response(res)

    async def delete_dashboard(self, req):
        meta = await self._snapshot("before-restore", f"Before deleting dashboard {req.match_info['did']}", dedupe=True)
        try:
            await self.ha.call("lovelace/dashboards/delete", dashboard_id=req.match_info["did"])
        except HAError as err:
            raise web.HTTPBadRequest(text=err.message)
        return web.json_response({"ok": True, "safety_snapshot": meta and meta["id"]})

    async def install_module(self, _req):
        return web.json_response({"log": await sb.install_module(self.ha)})

    def _get(self, req) -> dict:
        try:
            return self.store.get(req.match_info["sid"])
        except (FileNotFoundError, ValueError):
            raise web.HTTPNotFound(text="Snapshot not found")


async def _body(req: web.Request) -> dict:
    if not req.can_read_body:
        return {}
    try:
        data = await req.json()
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        raise web.HTTPBadRequest(text="Invalid JSON")


@web.middleware
async def guard(request: web.Request, handler):
    if os.environ.get("LM_ALLOW_ALL") != "1" and request.remote not in INGRESS_IPS:
        raise web.HTTPForbidden(text="Open Layout Manager from the Home Assistant sidebar")
    try:
        return await handler(request)
    except HAError as err:
        return web.json_response({"error": err.message, "code": err.code}, status=502)
    except (ConnectionError, asyncio.TimeoutError):
        return web.json_response({"error": "Home Assistant is not reachable right now"}, status=503)


def build_app() -> web.Application:
    core = App()
    app = web.Application(middlewares=[guard], client_max_size=64 * 1024 * 1024)
    app["core"] = core
    app.on_startup.append(core.start)
    www = APP_DIR / "www"

    async def index(_req):
        return web.FileResponse(www / "index.html", headers={"Cache-Control": "no-store"})

    r = app.router
    r.add_get("/", index)
    r.add_get("/api/status", core.status)
    r.add_get("/api/snapshots", core.list_snapshots)
    r.add_post("/api/snapshots", core.create_snapshot)
    r.add_post("/api/snapshots/import", core.import_snapshot)
    r.add_get("/api/snapshots/{sid}", core.get_snapshot)
    r.add_delete("/api/snapshots/{sid}", core.delete_snapshot)
    r.add_post("/api/snapshots/{sid}/pin", core.pin_snapshot)
    r.add_get("/api/snapshots/{sid}/diff", core.diff_snapshot)
    r.add_post("/api/snapshots/{sid}/restore", core.restore_snapshot)
    r.add_get("/api/proposals", core.get_proposals)
    r.add_post("/api/proposals/apply", core.apply_proposals)
    r.add_get("/api/sidebar", core.get_sidebar)
    r.add_put("/api/sidebar", core.put_sidebar)
    r.add_post("/api/sidebar/suggest", core.suggest_sidebar)
    r.add_get("/api/dashboards", core.get_dashboards)
    r.add_patch("/api/dashboards/{did}", core.patch_dashboard)
    r.add_delete("/api/dashboards/{did}", core.delete_dashboard)
    r.add_post("/api/module/install", core.install_module)
    r.add_static("/static", www, append_version=False)
    return app


def main() -> None:
    opts = load_options()
    logging.basicConfig(level=getattr(logging, str(opts.get("log_level", "info")).upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    log.info("Layout Manager %s starting", APP_VERSION)
    web.run_app(build_app(), host="0.0.0.0", port=int(os.environ.get("LM_PORT", "8099")), print=None, access_log=None)


if __name__ == "__main__":
    main()
