/*
 * Layout Manager sidebar groups (installed by the Layout Manager app).
 * Reads /local/layout_manager/sidebar.json and, without rebuilding Home Assistant's own sidebar,
 * orders items with CSS, hides items, and adds collapsible group headers.
 * It also counts which sidebar items are opened (per device, saved to your Home Assistant user data)
 * so Layout Manager can suggest an order. Turn that off on the Sidebar tab.
 */
(() => {
  if (window.__layoutManagerSidebar) return;
  const VERSION = "1.1.0";
  const BASE = new URL(".", import.meta.url).pathname;
  const CFG_URL = BASE + "sidebar.json";
  const LS_COLLAPSED = "layout-manager:collapsed";
  const LS_DEVICE = "layout-manager:device";
  const PREFIX = "sidebar-panel-";
  const LS_USAGE = "layout-manager:usage";
  const LS_DEVICE_ID = "layout-manager:device-id";
  const USAGE_KEY = "layout_manager_usage";
  const KEEP_DAYS = 60;
  const SKIP_PANELS = new Set(["", "config", "profile", "auth", "onboarding", "_my_redirect", "notfound"]);

  const readLS = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } };
  const writeLS = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode */ } };

  let cfg = null;
  let lastFetch = 0;
  let collapsed = readLS(LS_COLLAPSED, {});
  let observed = null;
  let observer = null;
  let resizeObs = null;
  let queued = false;
  let lastCss = null;
  const sheet = new CSSStyleSheet();

  const BASE_CSS = `
.lm-header{display:flex;align-items:center;gap:6px;box-sizing:border-box;min-height:30px;margin:6px 8px 0;
  padding:8px 8px 2px 10px;cursor:pointer;user-select:none;border-top:1px solid var(--divider-color,rgba(255,255,255,.12));
  font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;
  color:var(--sidebar-text-color,var(--primary-text-color));opacity:.6;outline:none}
.lm-header:hover,.lm-header:focus-visible{opacity:1}
.lm-header .lm-chev{--mdc-icon-size:16px;flex:none;transition:transform .15s ease}
.lm-header.collapsed .lm-chev{transform:rotate(-90deg)}
.lm-header .lm-title{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lm-header .lm-count{margin-left:auto;font-weight:400;opacity:.8;display:none}
.lm-header.collapsed .lm-count{display:inline}
.lm-header.narrow{justify-content:center;padding:6px 0 0;min-height:14px;margin:6px 12px 0}
.lm-header.narrow .lm-title,.lm-header.narrow .lm-count{display:none}
.lm-header.narrow .lm-chev{--mdc-icon-size:14px}
`;

  async function loadCfg(force = false) {
    if (!force && Date.now() - lastFetch < 60000) return;
    lastFetch = Date.now();
    try {
      const r = await fetch(`${CFG_URL}?t=${Date.now()}`, { cache: "no-store", credentials: "same-origin" });
      if (r.ok) cfg = await r.json();
      else if (r.status === 404) cfg = null;
    } catch { /* keep the last config */ }
    queue();
  }

  const haEl = () => document.querySelector("home-assistant");
  const sidebarRoot = () =>
    haEl()?.shadowRoot?.querySelector("home-assistant-main")?.shadowRoot?.querySelector("ha-sidebar")?.shadowRoot || null;

  function pickLayout() {
    if (!cfg || cfg.enabled === false || !Array.isArray(cfg.layouts)) return null;
    const user = haEl()?.hass?.user || {};
    const name = String(user.name || "").toLowerCase();
    const id = String(user.id || "").toLowerCase();
    const device = String(readLS(LS_DEVICE, "") || "").toLowerCase();
    const has = (list, v) => v && Array.isArray(list) && list.some((x) => String(x).toLowerCase() === v);
    return (
      cfg.layouts.find((l) => has(l.devices, device)) ||
      cfg.layouts.find((l) => has(l.users, name) || has(l.users, id)) ||
      cfg.layouts.find((l) => has(l.users, "*")) ||
      null
    );
  }

  function setCss(css) {
    if (css === lastCss) return;
    lastCss = css;
    sheet.replaceSync(css);
  }

  function isCollapsed(group) {
    return group.id in collapsed ? !!collapsed[group.id] : !!group.collapsed;
  }

  function toggle(id, group) {
    collapsed = { ...collapsed, [id]: !isCollapsed(group) };
    writeLS(LS_COLLAPSED, collapsed);
    queue();
  }

  function apply() {
    queued = false;
    const sr = sidebarRoot();
    if (!sr) return;
    if (!sr.adoptedStyleSheets.includes(sheet)) sr.adoptedStyleSheets = [...sr.adoptedStyleSheets, sheet];
    const nav = sr.querySelector("ha-list-nav.before-spacer") || sr.querySelector("ha-list-nav");
    attach(sr, nav);
    const host = nav?.querySelector("slot") || nav;
    const layout = pickLayout();
    if (!nav || !host || !layout) {
      host?.querySelectorAll(":scope > .lm-header").forEach((e) => e.remove());
      setCss("");
      return;
    }
    // Let CSS `order` work: the element that lays out the items lives in ha-list-nav's shadow root.
    const inner = nav.shadowRoot?.querySelector("slot")?.parentElement;
    if (inner && inner.dataset.lmFlex !== "1") {
      inner.style.display = "flex";
      inner.style.flexDirection = "column";
      inner.dataset.lmFlex = "1";
    }

    const present = [];
    for (const el of nav.querySelectorAll(`ha-list-item-button[id^="${PREFIX}"]`)) present.push(el.id.slice(PREFIX.length));
    const presentSet = new Set(present);
    const hidden = new Set(layout.hidden || []);
    const current = decodeURIComponent(location.pathname.split("/")[1] || "");
    const groups = (layout.groups || []).map((g) => ({ ...g, items: (g.items || []).filter((p) => presentSet.has(p) && !hidden.has(p)) }));
    const placed = new Set(groups.flatMap((g) => g.items));
    const rest = present.filter((p) => !placed.has(p) && !hidden.has(p));
    if (rest.length) {
      const other = { id: "__other", title: layout.ungrouped_title ?? "Other", collapsed: false, items: rest };
      if (layout.ungrouped === "top") groups.unshift({ ...other, title: "" });
      else groups.push(other);
    }

    const narrow = sr.host.getBoundingClientRect().width < 140;
    const rules = [];
    const headers = [];
    let order = 0;
    for (const g of groups) {
      if (!g.items.length) continue;
      const closed = !!g.title && isCollapsed(g);
      if (g.title) headers.push({ g, order: order++, closed });
      for (const p of g.items) {
        const hide = closed && p !== current;
        rules.push(`#${CSS.escape(PREFIX + p)}{order:${order++}${hide ? ";display:none !important" : ""}}`);
      }
    }
    for (const p of hidden) if (presentSet.has(p) && p !== current) rules.push(`#${CSS.escape(PREFIX + p)}{display:none !important}`);

    const existing = new Map([...host.querySelectorAll(":scope > .lm-header")].map((e) => [e.dataset.group, e]));
    for (const [id, el] of existing) if (!headers.some((h) => h.g.id === id)) el.remove();
    for (const h of headers) {
      let el = existing.get(h.g.id);
      if (!el) {
        el = document.createElement("div");
        el.className = "lm-header";
        el.dataset.group = h.g.id;
        el.setAttribute("role", "button");
        el.tabIndex = 0;
        el.innerHTML = '<ha-icon class="lm-chev" icon="mdi:chevron-down"></ha-icon><span class="lm-title"></span><span class="lm-count"></span>';
        host.appendChild(el);
      }
      const g = h.g;
      el.onclick = (e) => { e.preventDefault(); e.stopPropagation(); toggle(g.id, g); };
      el.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(g.id, g); } };
      el.querySelector(".lm-title").textContent = g.title;
      el.querySelector(".lm-count").textContent = String(g.items.length);
      el.title = `${g.title}${h.closed ? " (click to expand)" : ""}`;
      el.setAttribute("aria-expanded", String(!h.closed));
      el.style.order = String(h.order);
      el.classList.toggle("collapsed", h.closed);
      el.classList.toggle("narrow", narrow);
    }
    setCss(BASE_CSS + rules.join("\n"));
  }

  function queue() {
    if (queued) return;
    queued = true;
    // animation frames pause in background tabs; fall back to a timer there
    if (document.hidden) setTimeout(apply, 100);
    else requestAnimationFrame(apply);
  }

  function attach(sr, nav) {
    if (observed === nav) return;
    observer?.disconnect();
    resizeObs?.disconnect();
    observed = nav;
    if (!nav) return;
    observer = new MutationObserver((muts) => {
      const ours = muts.every((m) => [...m.addedNodes, ...m.removedNodes].every((n) => n.classList?.contains("lm-header")));
      if (!ours) queue();
    });
    observer.observe(nav, { childList: true, subtree: true });
    observer.observe(sr, { childList: true });
    resizeObs = new ResizeObserver(() => queue());
    resizeObs.observe(sr.host);
  }

  // ------------------------------------------------------------ usage counting
  let usage = readLS(LS_USAGE, { panels: {} });
  let lastPanel = null;
  let usageDirty = false;
  let lastFlush = 0;
  const trackingOn = () => !(cfg && cfg.track_usage === false);
  const deviceId = () => {
    let id = readLS(LS_DEVICE_ID, "");
    if (!id) { id = Math.random().toString(36).slice(2, 10) + Date.now().toString(36); writeLS(LS_DEVICE_ID, id); }
    return id;
  };
  const localDay = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

  function track() {
    const panel = decodeURIComponent(location.pathname.split("/")[1] || "");
    if (panel === lastPanel) return;
    lastPanel = panel;
    const hass = haEl()?.hass;
    if (!trackingOn() || SKIP_PANELS.has(panel) || (hass?.panels && !(panel in hass.panels))) return;
    const day = localDay();
    const cutoff = localDay(new Date(Date.now() - KEEP_DAYS * 86400000));
    const entry = (usage.panels[panel] ||= { days: {} });
    entry.days[day] = (entry.days[day] || 0) + 1;
    entry.last = Date.now();
    for (const e of Object.values(usage.panels)) for (const d of Object.keys(e.days || {})) if (d < cutoff) delete e.days[d];
    writeLS(LS_USAGE, usage);
    usageDirty = true;
    flush(false);
  }

  async function flush(force) {
    if (!usageDirty || !trackingOn()) return;
    if (!force && Date.now() - lastFlush < 5 * 60000) return;
    const hass = haEl()?.hass;
    if (!hass?.callWS) return;
    lastFlush = Date.now();
    try {
      const cur = (await hass.callWS({ type: "frontend/get_user_data", key: USAGE_KEY }))?.value || {};
      const devices = { ...(cur.devices || {}) };
      const old = Date.now() - 90 * 86400000;
      for (const [k, v] of Object.entries(devices)) if ((v.updated || 0) < old) delete devices[k];
      devices[deviceId()] = { name: readLS(LS_DEVICE, "") || "", updated: Date.now(), panels: usage.panels };
      await hass.callWS({ type: "frontend/set_user_data", key: USAGE_KEY, value: { version: 1, devices } });
      usageDirty = false;
    } catch { /* try again later */ }
  }

  async function clearUsage() {
    usage = { panels: {} };
    writeLS(LS_USAGE, usage);
    const hass = haEl()?.hass;
    try {
      const cur = (await hass?.callWS({ type: "frontend/get_user_data", key: USAGE_KEY }))?.value || {};
      const devices = { ...(cur.devices || {}) };
      delete devices[deviceId()];
      await hass?.callWS({ type: "frontend/set_user_data", key: USAGE_KEY, value: { version: 1, devices } });
    } catch { /* ignore */ }
  }

  window.addEventListener("location-changed", queue);
  window.addEventListener("location-changed", () => setTimeout(track, 0));
  window.addEventListener("popstate", queue);
  window.addEventListener("popstate", () => setTimeout(track, 0));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) loadCfg(); else flush(true); });
  window.addEventListener("pagehide", () => flush(true));
  setInterval(() => {
    const sr = sidebarRoot();
    const nav = sr?.querySelector("ha-list-nav.before-spacer") || sr?.querySelector("ha-list-nav");
    if (nav !== observed || (sr && !sr.adoptedStyleSheets.includes(sheet))) queue();
    loadCfg();
    track();
    flush(false);
  }, 2000);

  window.__layoutManagerSidebar = {
    version: VERSION,
    reload: () => loadCfg(true),
    setDevice: (name) => { writeLS(LS_DEVICE, name || ""); usageDirty = true; flush(true); queue(); },
    device: () => readLS(LS_DEVICE, ""),
    expandAll: () => { collapsed = {}; writeLS(LS_COLLAPSED, collapsed); queue(); },
    usage: () => usage,
    flushUsage: () => { usageDirty = true; return flush(true); },
    clearUsage,
  };
  loadCfg(true);
  console.info(`%c LAYOUT-MANAGER %c sidebar groups ${VERSION} `, "background:#3b82f6;color:#fff;border-radius:3px 0 0 3px", "background:#1f2937;color:#fff;border-radius:0 3px 3px 0");
})();
