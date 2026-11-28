"""Work out which dashboard resources (custom cards) are actually used."""
from __future__ import annotations

import json
import re
from pathlib import Path

from common import CONFIG_DIR, MODULE_URL_PATH

_DEFINE_RE = re.compile(r"customElements\.define\(\s*[\"'`]([a-z][a-z0-9]*-[a-z0-9-]+)[\"'`]")
_CONST_RE = re.compile(r"\b(?:CARD_TYPE|CARD_NAME|ELEMENT_NAME|TAG_NAME|cardType|tagName)\s*=\s*[\"'`]([a-z][a-z0-9]*-[a-z0-9-]+)[\"'`]")
_CUSTOMCARDS_RE = re.compile(r"customCards[\s\S]{0,300}?type\s*:\s*[\"'`](?:custom:)?([a-z][a-z0-9]*-[a-z0-9-]+)[\"'`]")
_CUSTOM_REF_RE = re.compile(r"custom:([a-z0-9][a-z0-9_-]*)")
_MAX_FILE = 4_000_000
_BUILTIN_PREFIXES = ("ha-", "hui-", "mwc-", "paper-", "iron-", "hass-", "state-", "md-")
_MAX_SIBLINGS = 60


def _local_path(url: str) -> Path | None:
    path = url.split("?", 1)[0]
    if path.startswith("/local/"):
        return CONFIG_DIR / "www" / path[len("/local/"):]
    if path.startswith("/hacsfiles/"):
        return CONFIG_DIR / "www" / "community" / path[len("/hacsfiles/"):]
    base = path.rsplit("/", 1)[-1]
    cc = CONFIG_DIR / "custom_components"
    if base and cc.exists():
        for p in cc.glob(f"*/**/{base}"):
            return p
    return None


def _read(p: Path) -> str:
    try:
        if p.stat().st_size > _MAX_FILE:
            return ""
        return p.read_text(encoding="utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return ""


def _stem_names(url: str) -> set[str]:
    path = url.split("?", 1)[0]
    parts = [x for x in path.split("/") if x]
    names = set()
    if parts:
        stem = parts[-1].lower()
        for suf in (".js", ".mjs", ".min", "-bundle", "-loader", "-es5", ".umd"):
            if stem.endswith(suf):
                stem = stem[: -len(suf)]
        names.add(stem)
        if stem.startswith("lovelace-"):
            names.add(stem[len("lovelace-"):])
    if len(parts) >= 2:
        d = parts[-2].lower()
        if d not in ("local", "community", "hacsfiles", "www"):
            names.add(d)
            if d.startswith("lovelace-"):
                names.add(d[len("lovelace-"):])
    return {n for n in names if "-" in n}


def _resource_files(url: str) -> list[Path]:
    p = _local_path(url)
    if not p or not p.exists():
        return []
    files = [p]
    # bundles that are only a loader: look at the .js next to them
    siblings = sorted(x for x in p.parent.glob("*.js") if x != p)[:_MAX_SIBLINGS]
    return files + siblings


def collect_usage(configs: dict, yaml_texts: list[str]) -> tuple[set[str], set[str]]:
    """Return (used custom names, feature flags) from dashboards, themes and integration frontends."""
    blob = json.dumps(configs, ensure_ascii=False) + "\n".join(yaml_texts)
    used = set(_CUSTOM_REF_RE.findall(blob))
    for name in list(used):
        used.add(f"ll-strategy-dashboard-{name}")
        used.add(f"ll-strategy-view-{name}")
    cc = CONFIG_DIR / "custom_components"
    if cc.exists():
        for js in cc.glob("*/**/*.js"):
            used.update(_CUSTOM_REF_RE.findall(_read(js)))
    flags = set()
    themes_blob = ""
    tdir = CONFIG_DIR / "themes"
    if tdir.exists():
        for f in tdir.rglob("*.yaml"):
            themes_blob += _read(f)
    if "card_mod" in blob or "card-mod-" in themes_blob or "card_mod" in themes_blob:
        flags.add("card-mod")
    if "kiosk_mode" in blob:
        flags.add("kiosk-mode")
    return used, flags


def analyse(resources: list[dict], configs: dict, yaml_texts: list[str]) -> list[dict]:
    used, flags = collect_usage(configs, yaml_texts)
    info = []
    for r in resources:
        url = r.get("url", "")
        files = _resource_files(url)
        texts = [_read(f) for f in files]
        stems = set(_stem_names(url))
        names = set()
        for t in texts:
            names.update(_DEFINE_RE.findall(t))
            names.update(_CONST_RE.findall(t))
            names.update(_CUSTOMCARDS_RE.findall(t))
        # drop editors and Home Assistant's own element names that some bundles polyfill
        names = {n for n in names if not n.endswith("-editor") and not n.startswith(_BUILTIN_PREFIXES)} | stems
        entry = {"id": r.get("id"), "url": url, "type": r.get("type"), "names": sorted(names)[:12],
                 "status": "unknown", "reason": "", "_texts": texts}
        if MODULE_URL_PATH in url:
            entry.update(status="used", reason="Layout Manager's own sidebar module")
        elif names & flags:
            hit = sorted(names & flags)[0]
            entry.update(status="used", reason={"card-mod": "card-mod styling is used by a theme or card",
                                                "kiosk-mode": "kiosk_mode is set on a dashboard"}.get(hit, hit))
        elif names & used:
            entry.update(status="used", reason="Used by " + ", ".join(f"custom:{n}" for n in sorted(names & used)[:3]))
        elif not files:
            entry.update(status="unknown", reason="File not found on disk, so it can't be checked")
        elif not names:
            entry.update(status="unknown", reason="Couldn't tell which card it provides")
        else:
            entry.update(status="unused", reason="No dashboard, theme or integration uses it")
        info.append(entry)

    # A resource can be needed by another used resource (for example a camera card loading a webrtc card)
    changed = True
    while changed:
        changed = False
        used_texts = [(e, t) for e in info if e["status"] == "used" for t in e["_texts"]]
        for e in info:
            if e["status"] != "unused":
                continue
            for other, t in used_texts:
                if other is e:
                    continue
                hit = next((n for n in e["names"] if f'"{n}"' in t or f"'{n}'" in t or f"`{n}`" in t or f"custom:{n}" in t), None)
                if hit:
                    e.update(status="used", reason=f"Needed by {other['url'].split('?')[0].rsplit('/', 1)[-1]} ({hit})")
                    changed = True
                    break
    for e in info:
        e.pop("_texts", None)
    return info
