"use strict";
/* Layout Manager UI. Plain JS, relative URLs so it works behind ingress. */

// ------------------------------------------------------------------ helpers
const $ = (sel, root = document) => root.querySelector(sel);
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "checked" || k === "disabled" || k === "value") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid.nodeType ? kid : String(kid));
  return el;
}
async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
  const r = await fetch("api/" + path, init);
  const text = await r.text();
  let data; try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!r.ok) throw new Error((data && data.error) || (typeof data === "string" && data) || `HTTP ${r.status}`);
  return data;
}
function toast(msg, bad = false) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (bad ? " bad" : "");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), bad ? 7000 : 3500);
}
function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
function ago(iso) {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}
function modal(content, wide = false) {
  const m = $("#modal"); const body = $("#modal-body");
  body.replaceChildren(content); m.classList.remove("hidden");
  $(".modal-box", m).style.maxWidth = wide ? "960px" : "720px";
}
function fill(root, ...nodes) { root.replaceChildren(...nodes.flat().filter((n) => n !== null && n !== undefined && n !== false)); }
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
function confirmBox(title, text, okLabel = "Continue") {
  return new Promise((resolve) => {
    modal(h("div", {}, h("h2", {}, title), h("p", {}, text),
      h("div", { class: "row", style: "justify-content:flex-end;margin-top:12px" },
        h("button", { onclick: () => { closeModal(); resolve(false); } }, "Cancel"),
        h("button", { class: "primary", onclick: () => { closeModal(); resolve(true); } }, okLabel))));
  });
}
function showLog(title, lines, extra) {
  modal(h("div", {}, h("h2", {}, title), extra ? h("p", { class: "muted" }, extra) : null,
    h("div", { class: "log" }, (lines || []).join("\n")),
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:12px" }, h("button", { class: "primary", onclick: closeModal }, "Close"))));
}
function diffBlock(lines) {
  const pre = h("div", { class: "diff" });
  for (const l of lines) {
    const cls = l.startsWith("@@") ? "hunk" : l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : null;
    pre.append(h("span", { class: cls }, l), "\n");
  }
  return pre;
}
const REASONS = { manual: "Manual", scheduled: "Daily", change: "After change", startup: "App start", "before-edit": "Before edit",
  "before-restore": "Before restore", "before-apply": "Before clean-up", imported: "Imported" };

// The signed-in user's frontend connection (same origin as the ingress page)
function parentHass() {
  try { return window.parent !== window ? window.parent.document.querySelector("home-assistant")?.hass || null : null; } catch { return null; }
}
function parentSidebar() {
  try { return window.parent.__layoutManagerSidebar || null; } catch { return null; }
}

// ------------------------------------------------------------------- status
let STATUS = null;
async function loadStatus() {
  try {
    STATUS = await api("status");
    const parts = [];
    parts.push(STATUS.connected ? `HA ${STATUS.ha_version || ""}` : "Not connected to Home Assistant");
    parts.push(`Last snapshot ${ago(STATUS.latest && STATUS.latest.created)}`);
    if (STATUS.next_run) parts.push(`next daily ${fmtDate(STATUS.next_run)}`);
    if (STATUS.pending_change) parts.push("change snapshot pending");
    $("#status-line").textContent = parts.join(" · ");
  } catch (e) { $("#status-line").textContent = "App not reachable: " + e.message; }
}

// ---------------------------------------------------------------- snapshots
async function renderSnapshots() {
  const root = $("#tab-snapshots");
  root.replaceChildren(h("div", { class: "empty" }, "Loading…"));
  let list;
  try { list = await api("snapshots"); } catch (e) { root.replaceChildren(h("div", { class: "card bad" }, e.message)); return; }
  const fileInput = h("input", { type: "file", accept: ".json,application/json", style: "display:none", onchange: async (e) => {
    const f = e.target.files[0]; if (!f) return;
    try { await api("snapshots/import", { method: "POST", body: JSON.parse(await f.text()) }); toast("Snapshot imported"); renderSnapshots(); }
    catch (err) { toast("Import failed: " + err.message, true); }
  } });
  const opts = STATUS?.options || {};
  const info = h("div", { class: "card" },
    h("div", { class: "row spread" },
      h("div", {}, h("h2", {}, "Snapshots"),
        h("div", { class: "muted" }, `Saved in /share/layout_manager (included in Home Assistant backups). Daily at ${opts.schedule_time || "03:30"}`,
          opts.snapshot_on_change ? `, and ${opts.change_delay_minutes || 10} min after you edit a dashboard` : "",
          `. Keeps ${opts.retention || 30} automatic snapshots; manual, pinned and safety snapshots stay until you delete them.`)),
      h("div", { class: "row" }, h("button", { onclick: () => fileInput.click() }, "Import…"), fileInput)));
  if (!list.length) { root.replaceChildren(info, h("div", { class: "card empty" }, "No snapshots yet.")); return; }
  const tbody = h("tbody");
  for (const s of list) {
    const c = s.counts || {};
    tbody.append(h("tr", {},
      h("td", {}, h("div", {}, fmtDate(s.created)), h("div", { class: "muted" }, s.id)),
      h("td", {}, h("span", { class: "chip" + (s.pinned ? " ok" : "") }, (s.pinned ? "★ " : "") + (REASONS[s.reason] || s.reason)),
        s.label ? h("div", { class: "muted" }, s.label) : null),
      h("td", { class: "muted" }, `${c.dashboards ?? "?"} dashboards · ${c.views ?? "?"} views · ${c.resources ?? "?"} cards`, c.sidebar_groups ? ` · ${c.sidebar_groups} groups` : ""),
      h("td", { class: "actions" },
        h("button", { class: "small", onclick: () => compare(s) }, "Compare"), " ",
        h("button", { class: "small", onclick: () => restoreDialog(s) }, "Restore"), " ",
        h("button", { class: "small", title: s.pinned ? "Unpin" : "Pin (never deleted automatically)", onclick: async () => {
          await api(`snapshots/${s.id}/pin`, { method: "POST", body: { pinned: !s.pinned } }); renderSnapshots(); } }, s.pinned ? "Unpin" : "Pin"), " ",
        h("a", { href: `api/snapshots/${s.id}?download=1`, download: `layout-${s.id}.json` }, h("button", { class: "small" }, "Download")), " ",
        h("button", { class: "small danger", onclick: async () => {
          if (!(await confirmBox("Delete snapshot?", `${fmtDate(s.created)} (${s.id}) will be deleted for good.`, "Delete"))) return;
          await api(`snapshots/${s.id}`, { method: "DELETE" }); renderSnapshots(); loadStatus(); } }, "Delete"))));
  }
  root.replaceChildren(info, h("div", { class: "card" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Taken"), h("th", {}, "Type"), h("th", {}, "Contents"), h("th", {}))), tbody)));
}

async function takeSnapshot() {
  const label = h("input", { type: "text", placeholder: "Label (optional), e.g. before reorganising", style: "width:100%" });
  modal(h("div", {}, h("h2", {}, "Take a snapshot"), h("p", { class: "muted" }, "Manual snapshots are pinned and never deleted automatically."), label,
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:12px" },
      h("button", { onclick: closeModal }, "Cancel"),
      h("button", { class: "primary", onclick: async (e) => {
        e.target.disabled = true;
        try { await api("snapshots", { method: "POST", body: { label: label.value, pinned: true } }); closeModal(); toast("Snapshot saved"); }
        catch (err) { toast(err.message, true); e.target.disabled = false; return; }
        loadStatus(); renderSnapshots(); } }, "Save snapshot"))));
  label.focus();
}

function renderDiff(d) {
  const wrap = h("div");
  const changed = d.dashboards.filter((x) => x.status !== "unchanged");
  wrap.append(h("h3", {}, "Dashboards"));
  if (!changed.length) wrap.append(h("p", { class: "muted" }, "No dashboard differences."));
  for (const x of changed) {
    const label = { added: "only now", removed: "only in snapshot", changed: "changed" }[x.status];
    const bits = [];
    if (x.meta_changes?.length) bits.push("settings: " + x.meta_changes.join(", "));
    if (x.changed_lines) bits.push(`${x.changed_lines} lines`);
    const det = h("details", {}, h("summary", {}, h("b", {}, x.title), " ", h("span", { class: "chip" }, label), " ", h("span", { class: "muted" }, bits.join(" · "))));
    if (x.diff?.length) det.append(diffBlock(x.diff));
    wrap.append(det);
  }
  const r = d.resources;
  wrap.append(h("h3", { style: "margin-top:12px" }, "Custom card resources"));
  if (!r.added.length && !r.removed.length && !r.changed.length) wrap.append(h("p", { class: "muted" }, "No differences."));
  for (const u of r.removed) wrap.append(h("div", { class: "del" }, "− only in snapshot: ", h("code", {}, u)));
  for (const u of r.added) wrap.append(h("div", {}, "+ only now: ", h("code", {}, u)));
  for (const u of r.changed) wrap.append(h("div", {}, "~ ", h("code", {}, u)));
  wrap.append(h("h3", { style: "margin-top:12px" }, "Sidebar groups"));
  if (d.sidebar_layout.changed) wrap.append(h("details", {}, h("summary", {}, "Different"), diffBlock(d.sidebar_layout.diff)));
  else wrap.append(h("p", { class: "muted" }, "Same."));
  const us = d.user_sidebars.filter((u) => u.changed);
  if (us.length) {
    wrap.append(h("h3", { style: "margin-top:12px" }, "Built-in sidebar order per user"));
    for (const u of us) wrap.append(h("details", {}, h("summary", {}, u.name), diffBlock(u.diff)));
  }
  return wrap;
}

async function compare(s) {
  modal(h("div", { class: "empty" }, "Comparing…"), true);
  try {
    const d = await api(`snapshots/${s.id}/diff?against=current`);
    modal(h("div", {}, h("div", { class: "row spread" }, h("h2", {}, `${fmtDate(s.created)} → now`), h("button", { onclick: closeModal }, "Close")),
      h("p", { class: "muted" }, "Lines marked − are what the snapshot has; + is what you have now."), renderDiff(d)), true);
  } catch (e) { closeModal(); toast(e.message, true); }
}

async function restoreDialog(s) {
  modal(h("div", { class: "empty" }, "Working out what would change…"), true);
  let d;
  try { d = await api(`snapshots/${s.id}/diff?against=current`); } catch (e) { closeModal(); toast(e.message, true); return; }
  const changed = d.dashboards.filter((x) => x.status === "removed" || (x.status === "changed" && x.changed_lines));
  const dashBoxes = changed.map((x) => ({ key: x.key, box: h("input", { type: "checkbox", checked: true }), x }));
  const cMeta = h("input", { type: "checkbox", checked: true });
  const cRes = h("input", { type: "checkbox", checked: !!(d.resources.removed.length || d.resources.changed.length) });
  const cResExtra = h("input", { type: "checkbox" });
  const cSide = h("input", { type: "checkbox", checked: d.sidebar_layout.changed });
  const cDashExtra = h("input", { type: "checkbox" });
  const hass = parentHass();
  const mine = hass && d.user_sidebars.find((u) => u.user_id === hass.user?.id && u.changed);
  const cNative = h("input", { type: "checkbox", checked: !!mine });
  const added = d.dashboards.filter((x) => x.status === "added");
  const body = h("div", {},
    h("h2", {}, `Restore ${fmtDate(s.created)}`),
    h("p", { class: "muted" }, "A safety snapshot of the current layout is taken first, so you can undo this."),
    h("h3", {}, "Dashboard contents"),
    dashBoxes.length ? h("div", { class: "items" }, dashBoxes.map(({ box, x }) => h("label", {}, box,
      h("span", {}, h("b", {}, x.title), " ", h("span", { class: "muted" }, x.status === "removed" ? "(deleted since; will be re-created)" : `(${x.changed_lines} changed lines)`)))))
      : h("p", { class: "muted" }, "No dashboard contents differ."),
    h("h3", { style: "margin-top:12px" }, "Other parts"),
    h("div", { class: "items" },
      h("label", {}, cMeta, "Dashboard settings (title, icon, in sidebar, admin only) and re-create deleted dashboards",
        (() => { const m = d.dashboards.filter((x) => x.meta_changes?.length); return m.length ? h("div", { class: "muted" }, m.map((x) => `${x.title}: ${x.meta_changes.join(", ")}`).join(" · ")) : null; })()),
      added.length ? h("label", {}, cDashExtra, `Delete dashboards added since (${added.map((x) => x.title).join(", ")})`) : null,
      h("label", {}, cRes, `Custom card resources (${d.resources.removed.length} to re-add, ${d.resources.changed.length} to change)`),
      d.resources.added.length ? h("label", {}, cResExtra, `Unregister cards added since (${d.resources.added.length})`) : null,
      h("label", {}, cSide, d.sidebar_layout.changed ? "Sidebar groups" : "Sidebar groups (same as now)"),
      hass ? h("label", {}, cNative, `Built-in sidebar order and hidden items for ${hass.user?.name || "you"}${mine ? "" : " (same as now)"}`) : null),
    h("div", { class: "row", style: "justify-content:flex-end;margin-top:16px" },
      h("button", { onclick: closeModal }, "Cancel"),
      h("button", { class: "primary", onclick: async (e) => {
        e.target.disabled = true;
        const opts = {
          dashboards: dashBoxes.filter((b) => b.box.checked).map((b) => b.key),
          dashboard_meta: cMeta.checked, remove_extra_dashboards: cDashExtra.checked,
          resources: cRes.checked, remove_extra_resources: cResExtra.checked,
          sidebar_layout: cSide.checked, my_native_sidebar: cNative.checked,
        };
        try {
          const res = await api(`snapshots/${s.id}/restore`, { method: "POST", body: opts });
          const lines = res.log || [];
          if (opts.my_native_sidebar && hass) {
            const entry = (res.user_sidebars || {})[hass.user.id];
            if (entry) {
              try { await hass.callWS({ type: "frontend/set_user_data", key: "sidebar", value: entry.sidebar }); lines.push("✓ Restored your built-in sidebar order"); }
              catch (err) { lines.push("✗ Built-in sidebar order: " + err.message); }
            }
          }
          parentSidebar()?.reload();
          showLog("Restore finished", lines, res.safety_snapshot ? `Safety snapshot: ${res.safety_snapshot}` : null);
          loadStatus(); renderSnapshots();
        } catch (err) { toast(err.message, true); e.target.disabled = false; }
      } }, "Restore")));
  modal(body, true);
}

// ------------------------------------------------------------------ clean-up
async function renderCleanup() {
  const root = $("#tab-cleanup");
  root.replaceChildren(h("div", { class: "empty" }, "Looking at your layout…"));
  let list;
  try { list = await api("proposals"); } catch (e) { root.replaceChildren(h("div", { class: "card" }, e.message)); return; }
  if (!list.length) { root.replaceChildren(h("div", { class: "card empty" }, "Nothing to tidy up: everything suggested has been done.")); return; }
  const state = {};
  const cards = list.map((p) => {
    const main = h("input", { type: "checkbox", checked: true });
    const items = (p.items || []).map((it) => ({ it, box: h("input", { type: "checkbox", checked: it.default !== false }) }));
    state[p.id] = { p, main, items };
    return h("div", { class: "card prop" }, main,
      h("div", { class: "body" },
        h("h3", {}, p.title, p.client ? h("span", { class: "chip", style: "margin-left:6px" }, "this browser's user") : null),
        h("div", { class: "muted" }, p.summary),
        items.length ? h("div", { class: "items" }, items.map(({ it, box }) => h("label", {}, box, h("span", {}, it.label, it.detail ? h("div", { class: "muted" }, it.detail) : null)))) : null,
        p.details?.length ? h("ul", {}, p.details.map((d) => h("li", { class: "muted" }, d))) : null,
        (p.warnings || []).map((w) => h("div", { class: "warn-text" }, "⚠ " + w))));
  });
  const go = h("button", { class: "primary", onclick: async () => {
    const picked = Object.values(state).filter((s) => s.main.checked);
    if (!picked.length) { toast("Tick at least one suggestion"); return; }
    if (!(await confirmBox("Apply clean-up?", `${picked.length} change(s) will be made. A safety snapshot is taken first.`, "Apply"))) return;
    go.disabled = true;
    const selection = {};
    for (const s of picked) selection[s.p.id] = { items: Object.fromEntries(s.items.map(({ it, box }) => [it.id, box.checked])) };
    try {
      const res = await api("proposals/apply", { method: "POST", body: { selection } });
      const lines = res.log || [];
      if (selection.stale_sidebar) lines.push(...(await cleanStaleSidebar()));
      parentSidebar()?.reload();
      showLog("Clean-up finished", lines, res.safety_snapshot ? `Safety snapshot: ${res.safety_snapshot} (Snapshots tab → Restore to undo)` : null);
    } catch (e) { toast(e.message, true); }
    go.disabled = false; loadStatus(); renderCleanup();
  } }, "Apply selected");
  root.replaceChildren(h("div", { class: "card row spread" },
    h("div", {}, h("h2", {}, "Suggested clean-up"), h("div", { class: "muted" }, "Untick anything you don't want. Nothing changes until you click Apply.")), go), ...cards);
}

async function cleanStaleSidebar() {
  const hass = parentHass();
  if (!hass) return ["✗ Stale sidebar entries: open Layout Manager from the Home Assistant sidebar (not a separate tab) to fix these"];
  try {
    const cur = (await hass.callWS({ type: "frontend/get_user_data", key: "sidebar" }))?.value || {};
    const ok = (p) => p in hass.panels;
    const value = { ...cur, panelOrder: (cur.panelOrder || []).filter(ok), hiddenPanels: (cur.hiddenPanels || []).filter(ok) };
    const removed = [...(cur.panelOrder || []), ...(cur.hiddenPanels || [])].filter((p) => !ok(p));
    await hass.callWS({ type: "frontend/set_user_data", key: "sidebar", value });
    return [removed.length ? `✓ Removed stale sidebar entries for ${hass.user.name}: ${removed.join(", ")}` : "• No stale sidebar entries for you"];
  } catch (e) { return ["✗ Stale sidebar entries: " + e.message]; }
}

// ------------------------------------------------------------------- sidebar
let SB = null; // {layout, default, panels, users, idx, dirty, suggestion}

async function runSuggest(useUsage) {
  const L = SB.layout;
  const lay = L.layouts[SB.idx] || L.layouts[0];
  const body = { layout: lay, use_usage: useUsage };
  try { // what this browser's sidebar really shows
    const sr = window.parent.document.querySelector("home-assistant")?.shadowRoot?.querySelector("home-assistant-main")?.shadowRoot?.querySelector("ha-sidebar")?.shadowRoot;
    const ids = [...(sr?.querySelectorAll('ha-list-item-button[id^="sidebar-panel-"]') || [])].map((e) => e.id.slice("sidebar-panel-".length));
    if (ids.length) body.present = ids;
  } catch { /* not inside Home Assistant */ }
  const hass = parentHass();
  if (useUsage && hass) {
    try {
      await parentSidebar()?.flushUsage();
      const data = (await hass.callWS({ type: "frontend/get_user_data", key: "layout_manager_usage" }))?.value;
      if (data) body.live = { user_id: hass.user.id, data };
    } catch { /* fall back to what is saved on disk */ }
  }
  try {
    const res = await api("sidebar/suggest", { method: "POST", body });
    const before = structuredClone(lay);
    Object.assign(lay, { groups: res.layout.groups, hidden: res.layout.hidden, ungrouped: res.layout.ungrouped, ungrouped_title: res.layout.ungrouped_title });
    SB.suggestion = { ...res, before, idx: SB.idx };
    SB.dirty = true;
    renderSidebar(false);
  } catch (e) { toast(e.message, true); }
}

function suggestionCard() {
  const s = SB.suggestion;
  if (!s || s.idx !== SB.idx) return null;
  const u = s.usage || {};
  const top = Object.entries(u.per_item || {}).slice(0, 10);
  return h("div", { class: "card", style: "border-color:var(--accent)" },
    h("div", { class: "row spread" },
      h("h3", {}, "Suggested layout (not saved yet)"),
      h("div", { class: "row" },
        h("button", { class: "small", onclick: () => { const L = SB.layout; L.layouts[s.idx] = s.before; SB.suggestion = null; renderSidebar(false); } }, "Undo suggestion"),
        h("button", { class: "small", onclick: () => { SB.suggestion = null; renderSidebar(false); } }, "Hide notes"))),
    h("ul", {}, s.notes.map((n) => h("li", {}, n))),
    s.placed?.length ? h("details", {}, h("summary", { class: "muted" }, "Why each item went where it did"), h("ul", {}, s.placed.map((n) => h("li", { class: "muted" }, n)))) : null,
    top.length ? h("details", {}, h("summary", { class: "muted" }, `Visits in the last 30 days (${u.used ? "used for ordering" : "not enough yet"})`),
      h("table", {}, h("tbody", {}, top.map(([t, n]) => h("tr", {}, h("td", {}, t), h("td", { class: "muted" }, String(n))))))) : null,
    h("div", { class: "muted", style: "margin-top:6px" }, "Adjust anything below, then click Save."));
}
async function renderSidebar(reload = true) {
  const root = $("#tab-sidebar");
  if (reload || !SB) {
    root.replaceChildren(h("div", { class: "empty" }, "Loading…"));
    try {
      const d = await api("sidebar");
      SB = { ...d, active: !!d.layout, layout: structuredClone(d.layout || d.default), idx: 0, dirty: !d.layout };
    } catch (e) { root.replaceChildren(h("div", { class: "card" }, e.message)); return; }
  }
  const L = SB.layout;
  const lay = L.layouts[SB.idx] || L.layouts[0];
  const byUrl = Object.fromEntries(SB.panels.map((p) => [p.url, p]));
  const label = (url) => byUrl[url]?.title || url;
  const mark = () => { SB.dirty = true; renderSidebar(false); };

  // layout picker
  const picker = h("select", { onchange: (e) => { SB.idx = +e.target.value; SB.suggestion = null; renderSidebar(false); } },
    L.layouts.map((l, i) => h("option", { value: i, selected: i === SB.idx ? "selected" : null },
      `${l.name} — ${l.devices?.length ? "device " + l.devices.join(", ") : (l.users || []).includes("*") ? "everyone" : (l.users || []).join(", ")}`)));
  const addFor = h("select", {}, h("option", { value: "" }, "Add a layout for…"),
    SB.users.map((u) => h("option", { value: "user:" + u.name }, "User: " + u.name)), h("option", { value: "device" }, "This device only…"));
  addFor.onchange = () => {
    const v = addFor.value; if (!v) return;
    const copy = structuredClone(lay);
    if (v === "device") {
      const name = prompt("Name for this device (for example Kitchen tablet):", parentSidebar()?.device() || "");
      if (!name) { addFor.value = ""; return; }
      parentSidebar()?.setDevice(name);
      try { localStorage.setItem("layout-manager:device", JSON.stringify(name)); } catch { /* ignore */ }
      Object.assign(copy, { name: name, users: ["*"], devices: [name] });
    } else Object.assign(copy, { name: v.slice(5), users: [v.slice(5)], devices: [] });
    L.layouts.unshift(copy); SB.idx = 0; mark();
  };

  // groups
  const placed = new Set(lay.groups.flatMap((g) => g.items));
  const hidden = new Set(lay.hidden || []);
  const groupOpts = (sel) => lay.groups.map((g, i) => h("option", { value: i, selected: i === sel ? "selected" : null }, g.title || "Top (no header)"));
  const groupsEl = lay.groups.map((g, gi) => {
    const items = g.items.map((url, ii) => {
      const missing = !byUrl[url];
      return h("div", { class: "item" },
        h("span", { class: "name" }, label(url), " ", h("span", { class: "url" }, url), missing ? h("span", { class: "chip warn", title: "Not in this Home Assistant (yet); skipped" }, "absent") : null,
          byUrl[url]?.admin ? h("span", { class: "chip", style: "margin-left:4px" }, "admin") : null),
        h("button", { class: "small", disabled: ii === 0, title: "Up", onclick: () => { g.items.splice(ii - 1, 0, g.items.splice(ii, 1)[0]); mark(); } }, "↑"),
        h("button", { class: "small", disabled: ii === g.items.length - 1, title: "Down", onclick: () => { g.items.splice(ii + 1, 0, g.items.splice(ii, 1)[0]); mark(); } }, "↓"),
        h("select", { title: "Move to group", onchange: (e) => { g.items.splice(ii, 1); lay.groups[+e.target.value].items.push(url); mark(); } }, groupOpts(gi)),
        h("button", { class: "small", title: "Hide from the sidebar", onclick: () => { g.items.splice(ii, 1); lay.hidden = [...(lay.hidden || []), url]; mark(); } }, "Hide"),
        h("button", { class: "small", title: "Remove from group", onclick: () => { g.items.splice(ii, 1); mark(); } }, "✕"));
    });
    return h("div", { class: "group" },
      h("div", { class: "group-head" },
        h("input", { type: "text", value: g.title, placeholder: "No header (top group)", oninput: (e) => { g.title = e.target.value; SB.dirty = true; saveBtn.disabled = false; } }),
        h("label", {}, h("input", { type: "checkbox", checked: g.collapsed, onchange: (e) => { g.collapsed = e.target.checked; mark(); } }), " collapsed by default"),
        h("button", { class: "small", disabled: gi === 0, onclick: () => { lay.groups.splice(gi - 1, 0, lay.groups.splice(gi, 1)[0]); mark(); } }, "↑"),
        h("button", { class: "small", disabled: gi === lay.groups.length - 1, onclick: () => { lay.groups.splice(gi + 1, 0, lay.groups.splice(gi, 1)[0]); mark(); } }, "↓"),
        h("button", { class: "small danger", onclick: () => { lay.groups.splice(gi, 1); mark(); } }, "Delete group")),
      items.length ? items : h("div", { class: "muted" }, "Empty group (not shown)."));
  });

  // unplaced + hidden panels
  const free = SB.panels.filter((p) => !placed.has(p.url) && !hidden.has(p.url) && p.in_sidebar);
  const freeEl = free.map((p) => h("div", { class: "item" }, h("span", { class: "name" }, p.title, " ", h("span", { class: "url" }, p.url)),
    h("select", { onchange: (e) => { if (e.target.value === "") return; lay.groups[+e.target.value].items.push(p.url); mark(); } },
      h("option", { value: "" }, "Add to…"), groupOpts(-1)),
    h("button", { class: "small", onclick: () => { lay.hidden = [...(lay.hidden || []), p.url]; mark(); } }, "Hide")));
  const hiddenEl = [...hidden].map((url) => h("div", { class: "item" }, h("span", { class: "name" }, label(url), " ", h("span", { class: "url" }, url)),
    h("button", { class: "small", onclick: () => { lay.hidden = lay.hidden.filter((x) => x !== url); mark(); } }, "Show")));

  const saveBtn = h("button", { class: "primary", disabled: !SB.dirty, onclick: async () => {
    try {
      const res = await api("sidebar", { method: "PUT", body: { layout: L } });
      SB.layout = res.layout; SB.active = true; SB.dirty = false; SB.suggestion = null;
      parentSidebar()?.reload(); toast("Sidebar saved"); renderSidebar(false); loadStatus();
    } catch (e) { toast(e.message, true); }
  } }, SB.active ? "Save" : "Save and turn on");

  const m = STATUS?.module || {};
  const loaded = !!parentSidebar();
  const moduleCard = h("div", { class: "card" },
    h("h2", {}, "Sidebar module"),
    h("div", { class: "row" },
      h("span", { class: "chip " + (loaded ? "ok" : "warn") }, loaded ? "running in this browser" : "not loaded in this browser yet"),
      h("span", { class: "chip " + (m.extra_module_url ? "ok" : m.resource_registered ? "ok" : "bad") }, m.extra_module_url ? "loads on every page" : m.resource_registered ? "loads with dashboards" : "not registered"),
      h("button", { class: "small", onclick: async () => { const r = await api("module/install", { method: "POST" }); showLog("Sidebar module", r.log.length ? r.log : ["Already installed and up to date."]); loadStatus(); } }, "Install / repair")),
    !m.extra_module_url ? h("details", {}, h("summary", { class: "muted" }, "Make the groups load on every page, not only after a dashboard has opened"),
      h("p", { class: "muted" }, "Add this under the existing frontend: block in configuration.yaml, restart Home Assistant, then click Install / repair (it removes the duplicate resource):"),
      h("pre", { class: "snippet" }, `frontend:\n  themes: !include_dir_merge_named themes\n  extra_module_url:\n    - ${m.extra_module_path || "/local/layout_manager/layout-manager-sidebar.js"}`)) : null,
    loaded ? h("div", { class: "row", style: "margin-top:8px" }, h("span", { class: "muted" }, "This device is called: "),
      h("b", {}, parentSidebar().device() || "(not named)"),
      h("button", { class: "small", onclick: () => { const n = prompt("Name this device (used by device layouts; empty to clear):", parentSidebar().device() || ""); if (n !== null) { parentSidebar().setDevice(n.trim()); renderSidebar(false); } } }, "Rename"),
      h("button", { class: "small", onclick: () => { parentSidebar().expandAll(); toast("All groups expanded on this device"); } }, "Expand all groups here")) : null,
    h("div", { class: "row", style: "margin-top:8px" },
      h("label", {}, h("input", { type: "checkbox", checked: L.track_usage !== false, onchange: (e) => { L.track_usage = e.target.checked; mark(); } }),
        " Count which items are opened (for Suggest)"),
      loaded ? h("button", { class: "small", onclick: async () => {
        if (!(await confirmBox("Clear this device's counts?", "Suggest will forget which items were opened on this device.", "Clear"))) return;
        await parentSidebar().clearUsage(); toast("Cleared"); } }, "Clear this device's counts") : null),
    h("div", { class: "muted", style: "font-size:12px;margin-top:4px" }, "Counts stay in your Home Assistant (your user's settings), one set per device, last 60 days."));

  fill(root,
    !SB.active ? h("div", { class: "card warn-text" }, "Sidebar groups are not turned on yet. This is the suggested layout. Adjust it and click “Save and turn on”.") : null,
    h("div", { class: "card row spread" },
      h("div", { class: "row" }, picker, addFor,
        SB.idx > 0 || L.layouts.length > 1 ? h("button", { class: "small danger", disabled: L.layouts.length < 2, onclick: () => { L.layouts.splice(SB.idx, 1); SB.idx = 0; mark(); } }, "Delete this layout") : null),
      h("div", { class: "row" },
        h("label", {}, h("input", { type: "checkbox", checked: L.enabled !== false, onchange: (e) => { L.enabled = e.target.checked; mark(); } }), " Groups on"),
        h("button", { title: "Sort by what each item is and how often it's opened", onclick: () => runSuggest(true) }, "Suggest"),
        h("button", { class: "small", title: "Sort by what each item is only", onclick: () => runSuggest(false) }, "By type only"),
        saveBtn)),
    suggestionCard(),
    h("div", { class: "grid2" },
      h("div", {}, ...groupsEl,
        h("button", { onclick: () => { lay.groups.push({ id: "g" + Date.now().toString(36), title: "New group", collapsed: false, items: [] }); mark(); } }, "+ Add group")),
      h("div", {},
        h("div", { class: "card" }, h("h3", {}, "Not in a group"),
          h("div", { class: "muted", style: "margin:4px 0 8px" }, "These show under “",
            h("input", { type: "text", value: lay.ungrouped_title ?? "Other", style: "width:90px", oninput: (e) => { lay.ungrouped_title = e.target.value; SB.dirty = true; saveBtn.disabled = false; } }), "” ",
            h("select", { onchange: (e) => { lay.ungrouped = e.target.value; mark(); } },
              h("option", { value: "bottom", selected: lay.ungrouped !== "top" ? "selected" : null }, "at the bottom"),
              h("option", { value: "top", selected: lay.ungrouped === "top" ? "selected" : null }, "at the top, no header"))),
          freeEl.length ? freeEl : h("div", { class: "muted" }, "Everything is placed.")),
        h("div", { class: "card" }, h("h3", {}, "Hidden"), hiddenEl.length ? hiddenEl : h("div", { class: "muted" }, "Nothing hidden by Layout Manager.")),
        moduleCard)));
}

// ---------------------------------------------------------------- dashboards
async function renderDashboards() {
  const root = $("#tab-dashboards");
  root.replaceChildren(h("div", { class: "empty" }, "Loading…"));
  let list;
  try { list = await api("dashboards"); } catch (e) { root.replaceChildren(h("div", { class: "card" }, e.message)); return; }
  const tbody = h("tbody");
  for (const d of list) {
    const yaml = d.mode === "yaml";
    const title = h("input", { type: "text", value: d.title || "", disabled: yaml });
    const icon = h("input", { type: "text", value: d.icon || "", placeholder: "mdi:…", disabled: yaml, style: "width:170px" });
    const side = h("input", { type: "checkbox", checked: d.show_in_sidebar !== false, disabled: yaml });
    const admin = h("input", { type: "checkbox", checked: !!d.require_admin, disabled: yaml });
    tbody.append(h("tr", {},
      h("td", {}, title, h("div", { class: "muted" }, "/" + d.url_path, yaml ? ` · YAML (${d.filename}), edit in configuration.yaml` : "")),
      h("td", {}, icon), h("td", {}, side), h("td", {}, admin),
      h("td", { class: "actions" }, yaml ? null : [
        h("button", { class: "small primary", onclick: async () => {
          try { await api(`dashboards/${d.id}`, { method: "PATCH", body: { title: title.value, icon: icon.value, show_in_sidebar: side.checked, require_admin: admin.checked } }); toast(`${title.value} saved`); renderDashboards(); }
          catch (e) { toast(e.message, true); } } }, "Save"), " ",
        d.id === "lovelace" ? null : h("button", { class: "small danger", onclick: async () => {
          if (!(await confirmBox(`Delete ${d.title}?`, "The dashboard and its contents are deleted. A safety snapshot is taken first, so you can restore it from the Snapshots tab.", "Delete"))) return;
          try { const r = await api(`dashboards/${d.id}`, { method: "DELETE" }); toast(`Deleted. Safety snapshot ${r.safety_snapshot}`); renderDashboards(); }
          catch (e) { toast(e.message, true); } } }, "Delete")])));
  }
  root.replaceChildren(h("div", { class: "card" }, h("h2", {}, "Dashboards"),
    h("p", { class: "muted" }, "Every save takes a quick safety snapshot first. Dashboard contents are edited in Home Assistant as usual."),
    h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Title"), h("th", {}, "Icon"), h("th", {}, "In sidebar"), h("th", {}, "Admin only"), h("th", {}))), tbody)));
}

// ---------------------------------------------------------------------- tabs
const RENDER = { snapshots: renderSnapshots, cleanup: renderCleanup, sidebar: () => renderSidebar(true), dashboards: renderDashboards };
for (const b of document.querySelectorAll(".tabs button")) {
  b.addEventListener("click", () => {
    if (SB?.dirty && b.dataset.tab !== "sidebar" && $(".tabs .active").dataset.tab === "sidebar" && !confirm("You have unsaved sidebar changes. Leave anyway?")) return;
    document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + b.dataset.tab));
    RENDER[b.dataset.tab]();
  });
}
$("#btn-snap").addEventListener("click", takeSnapshot);
loadStatus().then(renderSnapshots);
setInterval(loadStatus, 30000);
