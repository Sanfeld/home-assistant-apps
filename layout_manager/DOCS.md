# Layout Manager

Backs up, tidies, groups and restores everything about how Home Assistant *looks*:
dashboards (settings and contents), the sidebar, and custom-card resources.

Open it from the **Layout Manager** item in the sidebar (admins only).

## Tabs

### Snapshots
A snapshot holds:

- every dashboard's settings (title, icon, in sidebar, admin only) and contents, including the raw file of YAML dashboards
- the custom-card resources list
- the Layout Manager sidebar groups
- each user's built-in sidebar order and hidden items (read-only copy)

Snapshots are saved as JSON in `/share/layout_manager/snapshots`, so normal Home Assistant backups include them.
They are taken:

| When | Type | Deleted automatically? |
|---|---|---|
| Daily at *Daily snapshot time* (skipped if nothing changed) | Daily | yes, after *retention* |
| A few minutes after you edit a dashboard or the dashboard list | After change | yes |
| When the app starts | App start | yes |
| Before every save on the Sidebar and Dashboards tabs | Before edit | yes |
| Before a restore, a clean-up or a dashboard delete | Before restore / Before clean-up | no |
| **Take snapshot** button | Manual (pinned) | no |
| Imported from a file | Imported (pinned) | no |

Each snapshot can be **compared** with the current layout (line-by-line diff per dashboard),
**restored** (choose which dashboards and which parts), **pinned**, **downloaded** or deleted.
**Import…** brings back a downloaded file, for example from another Home Assistant.

Restoring a user's *built-in* sidebar order only works for the user signed in to the browser,
because Home Assistant stores it per user.

### Clean-up
Suggestions worked out from your current layout. Tick what you want and click **Apply selected**.
A safety snapshot is always taken first, so any of it can be undone from the Snapshots tab.

- **Build one Network dashboard**: copies the Fiber tab and the Wi-Fi, UCG switches and GitHub dashboards into
  `/dashboard-network`, one tab each. UCG switches is converted to the sections layout. The originals are not touched.
- **Hide the old network dashboards from the sidebar**: they keep working at their URLs.
- **Remove the Fiber tab from Overview**: only runs once Fiber is in the Network dashboard.
- **Make Theme adjustments admin-only.**
- **Group the sidebar**: turns on groups using Suggest (offered until groups are set up).
- **Unregister unused custom cards**: resources that no dashboard, theme or integration uses. The files stay installed.
  Uninstall them in Marketplace to remove them for good, or Marketplace may register them again.
- **Clean up stale sidebar entries**: removes panels that no longer exist from your saved sidebar order.

### Sidebar
Collapsible groups for the sidebar, drawn by a small module the app installs (no other plugin needed).

- Groups have a title (leave it empty for the top group, which has no header) and can start collapsed.
  Click a header to collapse or expand it. Each device remembers which groups are open.
- Items can be moved between groups, reordered, or hidden.
- Items you haven't placed (new dashboards, for example) appear under **Other** at the bottom, or at the top with no header.
- **Layouts per user or device**: *Add a layout for…* copies the current layout for one user (for example a child's account),
  or for *this device only* (for example the kitchen tablet). Device layouts win over user layouts, which win over *Everyone*.
- Admin-only items stay hidden from non-admin users regardless of the layout.
- The page you are on is never hidden, even in a collapsed group.

#### Suggest
**Suggest** works out groups for the layout you're editing and shows them as an unsaved preview,
with a note on why each item went where it did. Adjust it, then click **Save**, or **Undo suggestion**.

- **By type**: built-in panels have fixed homes (Overview, Home, Lights, Climate and Security at the top; History,
  Logbook, Energy and Map under History; Media under Media). Admin-only apps and dashboards go to a collapsed
  **Tools** group. Other dashboards are placed by name and icon: music, audio, photos and TV under **Media**;
  network, Wi-Fi, UniFi, GitHub, batteries and system under **Network & system**; anything else at the top.
- **By use**: the sidebar module counts how often each item is opened on each device (last 60 days, saved in your
  Home Assistant user settings, nothing leaves your Home Assistant). Once there are at least 20 visits over 3 days,
  Suggest also puts the most-used items first in each group, orders groups by use, collapses groups you rarely open
  and leaves Tools open if you use it. After 21 days of counts, items not opened in 30 days move to a collapsed
  **Rarely used** group. Nothing is ever hidden by Suggest.
- A layout for one user uses that user's counts; a device layout uses only that device's counts; *Everyone* uses all.
- **By type only** ignores the counts.
- Untick *Count which items are opened* to stop counting, or *Clear this device's counts* to start over.

#### Loading the module on every page
By default the module is registered as a dashboard resource, so it starts as soon as any dashboard has loaded
(usually straight away, as Home Assistant opens on a dashboard). To have it load on every page, including
when you open Settings directly, add `extra_module_url` to the `frontend:` block of `configuration.yaml`:

```yaml
frontend:
  themes: !include_dir_merge_named themes
  extra_module_url:
    - /local/layout_manager/layout-manager-sidebar.js
```

Restart Home Assistant, then click **Install / repair** on the Sidebar tab (it removes the now-duplicate resource).

### Dashboards
Edit each dashboard's title, icon, *in sidebar* and *admin only*, or delete it. Every change takes a safety snapshot first.
YAML dashboards are shown read-only; change them in `configuration.yaml`.

## Options

| Option | Default | |
|---|---|---|
| `schedule_time` | `03:30` | Daily snapshot time (local) |
| `snapshot_on_change` | `true` | Snapshot after dashboard edits |
| `change_delay_minutes` | `10` | Wait this long after the last edit |
| `retention` | `30` | Automatic snapshots to keep |
| `sidebar_module` | `true` | Install and register the sidebar module on start |
| `log_level` | `info` | |

## Sensor
`sensor.layout_manager_last_snapshot` (timestamp) with attributes `snapshots`, `last_reason`, `last_id`
and `next_scheduled`, for an automation that alerts you if snapshots stop. It is recreated when the app starts
and after every snapshot, and doesn't survive a Home Assistant restart until the next one.

## Files
- `/share/layout_manager/snapshots/*.json`: snapshots
- `/share/layout_manager/sidebar.json`: the sidebar layout
- `/config/www/layout_manager/`: the sidebar module and the copy of the layout the browser reads

## Removing the app
Turn the groups off on the Sidebar tab (or delete the *Layout Manager* resource under Settings → Dashboards → Resources),
then uninstall the app. Delete `/config/www/layout_manager` and `/share/layout_manager` if you don't want the files.
