# Changelog

## 1.1.1
- Fix: couldn't connect to Home Assistant ("Authentication failed: Invalid access") because the
  Supervisor token and time zone weren't passed to the app. They are now read from s6's container
  environment, like the Wi-Fi Signal Monitor does.
- Clearer error when a snapshot fails because Home Assistant isn't reachable.

## 1.1.0
- **Suggest** on the Sidebar tab: groups and orders the sidebar by what each item is, and, once enough has been
  counted, by how often each item is opened on each device (rarely used items move to a collapsed group).
- The sidebar module counts which items are opened (per device, last 60 days, stored in your HA user settings).
  Can be turned off and cleared on the Sidebar tab.
- "Group the sidebar" on the Clean-up tab now uses Suggest instead of a fixed layout.

## 1.0.0
- First release: snapshots (daily, after change, manual, import/export) with diff and selective restore,
  clean-up suggestions, sidebar groups module with per-user and per-device layouts, dashboard settings editor,
  `sensor.layout_manager_last_snapshot`.
