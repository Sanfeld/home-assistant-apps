"""Home Assistant websocket + REST client (through the Supervisor proxy)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Awaitable, Callable

import aiohttp

log = logging.getLogger("layout_manager.ha")

EventCallback = Callable[[dict], Awaitable[None] | None]


class HAError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class HAClient:
    def __init__(self) -> None:
        self.ws_url = os.environ.get("LM_HA_WS", "ws://supervisor/core/websocket")
        self.rest_url = os.environ.get("LM_HA_REST", "http://supervisor/core/api")
        self.token = os.environ.get("SUPERVISOR_TOKEN", "")
        self.ha_version: str | None = None
        self.connected = asyncio.Event()
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._handlers: list[tuple[str, EventCallback]] = []
        self._sub_ids: dict[int, str] = {}
        self._send_lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._session = aiohttp.ClientSession()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        if self._session:
            await self._session.close()

    # ------------------------------------------------------------------ ws loop
    async def _run(self) -> None:
        backoff = 2
        while True:
            try:
                assert self._session
                async with self._session.ws_connect(self.ws_url, heartbeat=30, max_msg_size=0) as ws:
                    first = await ws.receive_json()
                    if first.get("type") == "auth_required":
                        await ws.send_json({"type": "auth", "access_token": self.token})
                        res = await ws.receive_json()
                        if res.get("type") != "auth_ok":
                            hint = "" if self.token else " (no SUPERVISOR_TOKEN found; is homeassistant_api enabled?)"
                            raise RuntimeError(f"Authentication failed: {res.get('message', res)}{hint}")
                        self.ha_version = res.get("ha_version")
                    self._ws = ws
                    self._id = 0
                    self._sub_ids.clear()
                    self.connected.set()
                    backoff = 2
                    log.info("Connected to Home Assistant %s", self.ha_version or "")
                    asyncio.create_task(self._resubscribe())
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            for item in data if isinstance(data, list) else [data]:
                                self._dispatch(item)
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                log.warning("Home Assistant connection problem: %s", err)
            finally:
                self.connected.clear()
                self._ws = None
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(ConnectionError("Connection to Home Assistant lost"))
                self._pending.clear()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    def _dispatch(self, msg: dict) -> None:
        mtype = msg.get("type")
        mid = msg.get("id")
        if mtype == "result":
            fut = self._pending.pop(mid, None)
            if fut and not fut.done():
                if msg.get("success"):
                    fut.set_result(msg.get("result"))
                else:
                    err = msg.get("error") or {}
                    fut.set_exception(HAError(err.get("code", "unknown"), err.get("message", "")))
        elif mtype == "event":
            event_type = self._sub_ids.get(mid)
            event = msg.get("event") or {}
            for et, cb in self._handlers:
                if et == event_type:
                    try:
                        res = cb(event)
                        if asyncio.iscoroutine(res):
                            asyncio.create_task(res)
                    except Exception:  # noqa: BLE001
                        log.exception("Event handler failed")

    async def _resubscribe(self) -> None:
        for et in sorted({et for et, _ in self._handlers}):
            try:
                await self._subscribe(et)
            except Exception as err:  # noqa: BLE001
                log.warning("Could not subscribe to %s: %s", et, err)

    async def _subscribe(self, event_type: str) -> None:
        mid = await self._send({"type": "subscribe_events", "event_type": event_type}, register_sub=event_type)
        log.debug("Subscribed to %s (id %s)", event_type, mid)

    async def _send(self, payload: dict, register_sub: str | None = None, timeout: float = 30) -> Any:
        await asyncio.wait_for(self.connected.wait(), timeout=timeout)
        async with self._send_lock:
            self._id += 1
            mid = self._id
            fut = asyncio.get_running_loop().create_future()
            self._pending[mid] = fut
            if register_sub:
                self._sub_ids[mid] = register_sub
            assert self._ws
            await self._ws.send_json({**payload, "id": mid})
        result = await asyncio.wait_for(fut, timeout=timeout)
        return mid if register_sub else result

    # --------------------------------------------------------------- public api
    async def call(self, msg_type: str, timeout: float = 30, **data: Any) -> Any:
        return await self._send({"type": msg_type, **data}, timeout=timeout)

    async def subscribe(self, event_type: str, cb: EventCallback) -> None:
        self._handlers.append((event_type, cb))
        if self.connected.is_set():
            await self._subscribe(event_type)

    async def set_state(self, entity_id: str, state: str, attributes: dict) -> None:
        if not self._session:
            return
        try:
            async with self._session.post(
                f"{self.rest_url}/states/{entity_id}",
                headers={"Authorization": f"Bearer {self.token}"},
                json={"state": state, "attributes": attributes},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status >= 400:
                    log.debug("Setting %s failed: HTTP %s", entity_id, resp.status)
        except Exception as err:  # noqa: BLE001
            log.debug("Setting %s failed: %s", entity_id, err)
