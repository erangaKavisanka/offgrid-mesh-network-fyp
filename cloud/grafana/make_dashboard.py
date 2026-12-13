"""Generates dashboards/ecolink-overview.json. Edit the queries here, then re-run:
    python grafana/make_dashboard.py
"""

import json
from pathlib import Path

DS = {"type": "mysql", "uid": "ecolink-mysql"}
OUT = Path(__file__).parent / "dashboards" / "ecolink-overview.json"
panels: list[dict] = []


def panel(title, kind, sql, x, y, w, h, fmt="table", **extra):
    panels.append({"id": len(panels) + 1, "title": title, "type": kind, "datasource": DS,
                   "gridPos": {"x": x, "y": y, "w": w, "h": h},
                   "targets": [{"refId": "A", "datasource": DS, "editorMode": "code",
                                "format": fmt, "rawQuery": True, "rawSql": sql}], **extra})


def stat(title, sql, x, red_at=None):
    steps = [{"color": "green", "value": None}] + ([{"color": "red", "value": red_at}] if red_at else [])
    panel(title, "stat", sql, x, 0, 6, 4,
          fieldConfig={"defaults": {"thresholds": {"mode": "absolute", "steps": steps}}, "overrides": []},
          options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                   "colorMode": "background"})


stat("Active SOS alerts", "SELECT COUNT(*) AS value FROM active_sos", 0, red_at=1)
stat("Messages synced", "SELECT COUNT(*) AS value FROM messages WHERE $__timeFilter(first_received_at)", 6)
stat("Duplicate uploads", "SELECT COUNT(*) AS value FROM sync_receipts WHERE result IN ('duplicate', 'unchanged') AND $__timeFilter(received_at)", 12)
stat("Rejected uploads", "SELECT COUNT(*) AS value FROM rejected_uploads WHERE $__timeFilter(received_at)", 18, red_at=1)

panel("Active SOS alerts (real only, not resolved or cancelled)", "table",
      "SELECT id, source, status, created_at, first_received_at, lat, lon, accuracy_m, first_reported_by\n"
      "FROM active_sos ORDER BY created_at DESC", 0, 4, 12, 8)
panel("Last known position per node", "geomap",
      "SELECT node, lat AS latitude, lon AS longitude, kind, at FROM latest_positions", 12, 4, 12, 8,
      options={"view": {"id": "fit", "lat": 7.8, "lon": 80.7, "zoom": 7},
               "basemap": {"type": "default", "name": "Basemap"},
               "layers": [{"type": "markers", "name": "Nodes",
                           "location": {"mode": "coords", "latitude": "latitude", "longitude": "longitude"},
                           "config": {"showLegend": False, "style": {"size": {"fixed": 6}, "color": {"fixed": "blue"},
                                                                     "text": {"field": "node", "mode": "field"}}}}]})
panel("Uploads received per 5 minutes, by type", "timeseries",
      "SELECT $__timeGroupAlias(received_at, '5m'), entity AS metric, COUNT(*) AS value\n"
      "FROM sync_receipts WHERE $__timeFilter(received_at)\nGROUP BY 1, 2 ORDER BY 1", 0, 12, 12, 8, fmt="time_series")
panel("Sync delay: queued on phone -> stored in cloud (s)", "timeseries",
      "SELECT received_at AS time, sync_delay_s AS `sync delay`\nFROM sync_metrics\n"
      "WHERE $__timeFilter(received_at) AND result IN ('stored', 'updated')\nORDER BY received_at", 12, 12, 12, 8,
      fmt="time_series", fieldConfig={"defaults": {"unit": "s", "custom": {"drawStyle": "points", "pointSize": 4}},
                                     "overrides": []})
panel("Activity per node", "table",
      "SELECT node_id AS phone, COUNT(*) AS uploads, SUM(entity = 'message') AS messages,\n"
      "       SUM(entity = 'sosEvent') AS sos_uploads, MAX(received_at) AS last_upload\n"
      "FROM sync_receipts WHERE $__timeFilter(received_at)\nGROUP BY node_id ORDER BY last_upload DESC", 0, 20, 12, 7)
panel("SOS reach: phones that carried each SOS to the cloud", "table",
      "SELECT id, source, reporting_phones, first_received_at FROM sos_reach\n"
      "WHERE simulated = FALSE ORDER BY first_received_at DESC LIMIT 50", 12, 20, 12, 7)
panel("Nodes: latest reported status", "table",
      "SELECT node_id AS node, name, role, status, battery, rssi, last_seen_at, reported_by\n"
      "FROM node_status WHERE simulated = FALSE ORDER BY last_seen_at DESC", 0, 27, 12, 7)
panel("Messages: delivery status (sender's view)", "piechart",
      "SELECT COALESCE(status, 'received only') AS metric, COUNT(*) AS value\n"
      "FROM messages WHERE $__timeFilter(first_received_at) GROUP BY 1", 12, 27, 12, 7)
panel("Rejected uploads", "table",
      "SELECT received_at, client_id, reason FROM rejected_uploads\n"
      "WHERE $__timeFilter(received_at) ORDER BY received_at DESC LIMIT 50", 0, 34, 24, 6)

OUT.write_text(json.dumps({
    "uid": "ecolink-overview", "title": "EcoLink overview", "timezone": "utc", "schemaVersion": 39,
    "version": 3, "editable": False, "refresh": "30s", "time": {"from": "now-24h", "to": "now"},
    "tags": ["ecolink"],
    "description": "Events synchronised from EcoLink phones. Simulated SOS events and message text are not shown.",
    "panels": panels}, indent=2))
print(f"wrote {OUT}")
