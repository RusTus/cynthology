"""Ready-made Kibana dashboards for the logs and statistics a Cairnstone NAS sends (Log Center > Send logs,
format JSON), plus the Logstash pipeline that receives them.

Saved objects are written in Kibana's 7.10 format (aggregation-based visualizations, saved searches,
dashboards, one data view "cynthology-*"); every Kibana since 7.10, 8.x included, upgrades them on import
(Stack Management > Saved Objects > Import). Fields follow logfwd.format_line's JSON.
"""
import json

DV = "cynthology-dataview"
IDX_REF = "kibanaSavedObjectMeta.searchSourceJSON.index"
MIG = {"visualization": "7.10.0", "search": "7.9.3", "dashboard": "7.9.3", "index-pattern": "7.6.0"}


def _source(query: str) -> dict:
    return {"kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(
        {"query": {"query": query, "language": "kuery"}, "filter": [], "indexRefName": IDX_REF})}}


def _obj(typ: str, oid: str, attrs: dict, refs: list[dict]) -> dict:
    return {"type": typ, "id": oid, "attributes": attrs, "references": refs, "migrationVersion": {typ: MIG[typ]}}


def _vis(oid: str, title: str, vtype: str, aggs: list[dict], params: dict, query: str) -> dict:
    vis = {"title": title, "type": vtype, "aggs": aggs, "params": params}
    return _obj("visualization", oid, {"title": title, "visState": json.dumps(vis), "uiStateJSON": "{}",
                                       "description": "", "version": 1, **_source(query)},
                [{"name": IDX_REF, "type": "index-pattern", "id": DV}])


def _agg(i: int, typ: str, schema: str, **params) -> dict:
    return {"id": str(i), "enabled": True, "type": typ, "schema": schema, "params": params}


def _date(i: int = 2) -> dict:
    return _agg(i, "date_histogram", "segment", field="@timestamp", useNormalizedEsInterval=True, interval="auto",
                drop_partials=False, min_doc_count=1, extended_bounds={})


def _terms(i: int, field: str, schema: str = "group", size: int = 10, label: str = "") -> dict:
    return _agg(i, "terms", schema, field=field, size=size, order="desc", orderBy="1", otherBucket=False,
                missingBucket=False, customLabel=label)


def _xy(kind: str, n_metrics: int = 1, stacked: bool = False, y_title: str = "") -> dict:
    """params of a line/area/histogram chart (the 7.10 shape)."""
    mode = "stacked" if stacked else "normal"
    return {"type": kind, "grid": {"categoryLines": False}, "addTooltip": True, "addLegend": True,
            "legendPosition": "right", "times": [], "addTimeMarker": False, "thresholdLine": {"show": False, "value": 10, "width": 1, "style": "full", "color": "#E7664C"},
            "labels": {}, "detailedTooltip": True, "palette": {"type": "palette", "name": "default"}, "isVislibVis": True, "fittingFunction": "linear",
            "categoryAxes": [{"id": "CategoryAxis-1", "type": "category", "position": "bottom", "show": True, "style": {},
                              "scale": {"type": "linear"}, "labels": {"show": True, "filter": True, "truncate": 100}, "title": {}}],
            "valueAxes": [{"id": "ValueAxis-1", "name": "LeftAxis-1", "type": "value", "position": "left", "show": True, "style": {},
                           "scale": {"type": "linear", "mode": "normal"}, "labels": {"show": True, "rotate": 0, "filter": False, "truncate": 100},
                           "title": {"text": y_title}}],
            "seriesParams": [{"show": True, "type": "histogram" if kind == "histogram" else ("area" if kind == "area" else "line"),
                              "mode": mode, "data": {"label": "", "id": str(i + 1)}, "valueAxis": "ValueAxis-1",
                              "drawLinesBetweenPoints": True, "lineWidth": 2, "interpolate": "linear", "showCircles": False}
                             for i in range(n_metrics)]}


def _line(oid, title, metrics: list[tuple[str, str, str]], query, split: str = "", kind: str = "line", y_title: str = "") -> dict:
    """metrics: (agg type, field, label)."""
    aggs = [_agg(i + 1, t, "metric", field=f, customLabel=lab) for i, (t, f, lab) in enumerate(metrics)]
    n = len(aggs)
    aggs.append(_date(n + 1))
    if split:
        aggs.append(_terms(n + 2, split, "group", 10))
    p = _xy(kind, n, stacked=kind != "line", y_title=y_title)
    return _vis(oid, title, kind, aggs, p, query)


def _count_over_time(oid, title, query, split: str = "") -> dict:
    aggs = [_agg(1, "count", "metric", customLabel="Events"), _date(2)]
    if split:
        aggs.append(_terms(3, split, "group", 10))
    return _vis(oid, title, "histogram", aggs, _xy("histogram", 1, stacked=True), query)


def _table(oid, title, query, rows: list[tuple[str, str]], metrics: list[tuple[str, str, str]] | None = None, size: int = 15) -> dict:
    aggs = [_agg(i + 1, t, "metric", **({"field": f} if f else {}), customLabel=lab)
            for i, (t, f, lab) in enumerate(metrics or [("count", "", "Count")])]
    n = len(aggs)
    for j, (field, label) in enumerate(rows):
        aggs.append(_terms(n + j + 1, field, "bucket", size, label))
    return _vis(oid, title, "table", aggs, {"perPage": 10, "showPartialRows": False, "showMetricsAtAllLevels": False,
                                            "showTotal": False, "totalFunc": "sum", "percentageCol": ""}, query)


def _metric(oid, title, query, metrics: list[tuple[str, str, str]]) -> dict:
    aggs = [_agg(i + 1, t, "metric", **({"field": f} if f else {}), customLabel=lab) for i, (t, f, lab) in enumerate(metrics)]
    return _vis(oid, title, "metric", aggs, {"addTooltip": True, "addLegend": False, "type": "metric", "metric": {
        "percentageMode": False, "useRanges": False, "colorSchema": "Green to Red", "metricColorMode": "None",
        "colorsRange": [{"from": 0, "to": 10000}], "labels": {"show": True}, "invertColors": False,
        "style": {"bgFill": "#000", "bgColor": False, "labelColor": False, "subText": "", "fontSize": 36}}}, query)


def _pie(oid, title, query, field: str) -> dict:
    return _vis(oid, title, "pie", [_agg(1, "count", "metric"), _terms(2, field, "segment", 8)],
                {"type": "pie", "addTooltip": True, "addLegend": True, "legendPosition": "right", "isDonut": True,
                 "labels": {"show": False, "values": True, "last_level": True, "truncate": 100},
                 "palette": {"type": "palette", "name": "default"}}, query)


def _search(oid, title, query, columns: list[str]) -> dict:
    return _obj("search", oid, {"title": title, "description": "", "columns": columns, "sort": [["@timestamp", "desc"]],
                                "version": 1, **_source(query)},
                [{"name": IDX_REF, "type": "index-pattern", "id": DV}])


def _dashboard(oid, title, description, panels: list[tuple[str, str, int, int]], time_from="now-24h") -> dict:
    """panels: (type, id, width, height) laid out left to right on Kibana's 48-column grid."""
    out, refs, x, y, row_h = [], [], 0, 0, 0
    for i, (typ, pid, w, hgt) in enumerate(panels):          # (panel ids unique across dashboards: Kibana keeps panels by id)
        if x + w > 48:
            x, y, row_h = 0, y + row_h, 0
        out.append({"version": "7.10.0", "gridData": {"x": x, "y": y, "w": w, "h": hgt, "i": f"{oid}-{i + 1}"},
                    "panelIndex": f"{oid}-{i + 1}", "embeddableConfig": {}, "panelRefName": f"panel_{i}"})
        refs.append({"name": f"panel_{i}", "type": typ, "id": pid})
        x += w
        row_h = max(row_h, hgt)
    return _obj("dashboard", oid, {"title": title, "description": description, "hits": 0, "version": 1,
                                   "panelsJSON": json.dumps(out), "optionsJSON": json.dumps({"useMargins": True, "hidePanelTitles": False}),
                                   "timeRestore": True, "timeFrom": time_from, "timeTo": "now",
                                   "refreshInterval": {"pause": False, "value": 60000},
                                   "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"}, "filter": []})}},
                refs)


S = "cynthology.stats."
STATS = "cynthology.type:stats"


def saved_objects() -> str:
    objs = [_obj("index-pattern", DV, {"title": "cynthology-*", "timeFieldName": "@timestamp", "fieldFormatMap": json.dumps(
        {f: {"id": "bytes"} for f in ("cynthology.volume.used_bytes", "cynthology.volume.size_bytes", "cynthology.backup.bytes")} |
        {f: {"id": "bytes", "params": {"pattern": "0,0.[0]b"}} for f in (S + "net_rx_bps", S + "net_tx_bps", S + "disk_read_bps", S + "disk_write_bps")})}, [])]
    v = objs.append

    # ---- system health ----
    v(_line("cyn-cpu", "CPU and memory (%)", [("avg", S + "cpu_pct", "CPU %"), ("avg", S + "mem_pct", "Memory %")], STATS, y_title="%"))
    v(_line("cyn-temp", "Temperature (°C)", [("max", S + "temp_c", "Hottest sensor °C")], STATS, y_title="°C"))
    v(_line("cyn-load", "Load", [("avg", S + "load1", "Load (1 min)")], STATS))
    v(_line("cyn-net", "Network (bytes/s)", [("avg", S + "net_rx_bps", "In"), ("avg", S + "net_tx_bps", "Out")], STATS, y_title="bytes/s"))
    v(_line("cyn-disk", "Disk activity (bytes/s)", [("avg", S + "disk_read_bps", "Read"), ("avg", S + "disk_write_bps", "Write")], STATS, y_title="bytes/s"))
    v(_count_over_time("cyn-problems", "Errors and warnings", 'cynthology.type:log and log.level:("emergency" or "alert" or "critical" or "error" or "warning")', "log.level.keyword"))
    v(_table("cyn-problem-services", "Which services complain", 'cynthology.type:log and log.level:("emergency" or "alert" or "critical" or "error")',
             [("process.name.keyword", "Program")]))
    v(_search("cyn-s-errors", "Cairnstone: errors", 'cynthology.type:log and log.level:("emergency" or "alert" or "critical" or "error")',
              ["host.name", "process.name", "log.level", "message"]))

    # ---- storage and backups ----
    v(_line("cyn-vol-pct", "Space used per volume (%)", [("max", "cynthology.volume.used_pct", "Used %")], "cynthology.type:volume",
            split="cynthology.volume.name.keyword", y_title="%"))
    v(_table("cyn-vol-now", "Volumes", "cynthology.type:volume", [("cynthology.volume.name.keyword", "Volume")],
             [("max", "cynthology.volume.used_pct", "Used %"), ("max", "cynthology.volume.used_bytes", "Used (bytes)"),
              ("max", "cynthology.volume.size_bytes", "Size (bytes)")]))
    v(_count_over_time("cyn-backups", "Backup results", "cynthology.type:backup", "cynthology.backup.state.keyword"))
    v(_table("cyn-backup-tasks", "Backups per task", "cynthology.type:backup",
             [("cynthology.backup.task.keyword", "Task"), ("cynthology.backup.state.keyword", "Result")]))
    v(_search("cyn-s-backups", "Cairnstone: backups", "cynthology.type:backup",
              ["host.name", "cynthology.backup.task", "cynthology.backup.state", "message"]))
    v(_search("cyn-s-storage", "Cairnstone: storage alerts", "cynthology.type:alert and (message:*disk* or message:*drive* or message:*volume* or message:*pool* or message:*scrub* or message:*SMART*)",
              ["host.name", "cynthology.alert.level", "message"]))

    # ---- security ----
    v(_count_over_time("cyn-signins", "Sign-ins", "cynthology.type:signin", "event.action.keyword"))
    v(_table("cyn-failed-ip", "Failed sign-ins by address", 'cynthology.type:signin and event.outcome:"failure"',
             [("source.ip.keyword", "Address"), ("user.name.keyword", "Tried user")]))
    v(_pie("cyn-signin-users", "Successful sign-ins by user", 'cynthology.type:signin and event.action:"login"', "user.name.keyword"))
    v(_line("cyn-conn", "Connections", [("max", "cynthology.connections.total", "All"), ("max", "cynthology.connections.smb", "SMB"),
                                         ("max", "cynthology.connections.web", "Web"), ("max", "cynthology.connections.other", "SSH/NFS/VPN")],
            "cynthology.type:connections"))
    v(_table("cyn-devices", "Devices connected", "cynthology.type:connection",
             [("cynthology.connection.device.keyword", "Device"), ("cynthology.connection.protocol.keyword", "Protocol")],
             [("count", "", "Minutes seen")]))
    v(_table("cyn-new-devices", "New devices and outside connections", "cynthology.type:connection and (cynthology.connection.new:true or cynthology.connection.outside:true)",
             [("cynthology.connection.device.keyword", "Device"), ("cynthology.connection.ip.keyword", "Address")]))
    v(_count_over_time("cyn-alerts", "Alerts", "cynthology.type:alert", "cynthology.alert.level.keyword"))
    v(_search("cyn-s-signins", "Cairnstone: sign-ins", "cynthology.type:signin",
              ["host.name", "event.action", "user.name", "source.ip", "message"]))
    v(_search("cyn-s-alerts", "Cairnstone: alerts", "cynthology.type:alert", ["host.name", "cynthology.alert.level", "message"]))

    # ---- file access ----
    v(_count_over_time("cyn-files", "File activity", "cynthology.type:file_access", "event.action.keyword"))
    v(_table("cyn-file-users", "Most active users", "cynthology.type:file_access", [("user.name.keyword", "User"), ("event.action.keyword", "Action")]))
    v(_table("cyn-file-shares", "Busiest shared folders", "cynthology.type:file_access", [("cynthology.file_access.share.keyword", "Shared folder")]))
    v(_table("cyn-file-deletes", "Deletions by user", 'cynthology.type:file_access and event.action:delete*', [("user.name.keyword", "User"), ("source.ip.keyword", "From")]))
    v(_search("cyn-s-files", "Cairnstone: file access", "cynthology.type:file_access",
              ["host.name", "user.name", "source.ip", "cynthology.file_access.share", "event.action", "file.path"]))

    VIS, SRCH = "visualization", "search"
    v(_dashboard("cyn-dash-health", "Cairnstone – System health", "CPU, memory, temperature, network, disks and what is going wrong.", [
        (VIS, "cyn-cpu", 24, 12), (VIS, "cyn-temp", 24, 12), (VIS, "cyn-net", 24, 12), (VIS, "cyn-disk", 24, 12),
        (VIS, "cyn-load", 16, 10), (VIS, "cyn-problems", 16, 10), (VIS, "cyn-problem-services", 16, 10), (SRCH, "cyn-s-errors", 48, 14)]))
    v(_dashboard("cyn-dash-storage", "Cairnstone – Storage and backups", "Space per volume, backup results, storage alerts.", [
        (VIS, "cyn-vol-pct", 32, 12), (VIS, "cyn-vol-now", 16, 12), (VIS, "cyn-backups", 24, 12), (VIS, "cyn-backup-tasks", 24, 12),
        (SRCH, "cyn-s-backups", 24, 14), (SRCH, "cyn-s-storage", 24, 14)], time_from="now-30d"))
    v(_dashboard("cyn-dash-security", "Cairnstone – Security", "Sign-ins, failed attempts, who is connected, new devices, alerts.", [
        (VIS, "cyn-signins", 24, 12), (VIS, "cyn-failed-ip", 24, 12), (VIS, "cyn-conn", 24, 12), (VIS, "cyn-devices", 24, 12),
        (VIS, "cyn-new-devices", 16, 12), (VIS, "cyn-signin-users", 16, 12), (VIS, "cyn-alerts", 16, 12),
        (SRCH, "cyn-s-signins", 24, 14), (SRCH, "cyn-s-alerts", 24, 14)], time_from="now-7d"))
    v(_dashboard("cyn-dash-files", "Cairnstone – File access", "Who opened, changed and deleted what (shared folders with \"log file access\" on).", [
        (VIS, "cyn-files", 48, 12), (VIS, "cyn-file-users", 16, 12), (VIS, "cyn-file-shares", 16, 12), (VIS, "cyn-file-deletes", 16, 12),
        (SRCH, "cyn-s-files", 48, 16)]))
    return "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in objs)


def logstash_pipeline(port: int = 5514) -> str:
    return f"""# Logstash pipeline for Cairnstone NAS logs (Log Center > Send logs, format JSON).
# 1. Save as /etc/logstash/conf.d/cynthology.conf on the Logstash server.
# 2. Fill in the Elasticsearch address and a user allowed to write cynthology-* indices.
# 3. Open port {port} (TCP, and UDP if you choose UDP) in the server's firewall; restart Logstash.
# 4. In Log Center > Send logs: server = this machine, port {port}, format JSON, protocol TCP (or TLS, see below).
# 5. In Kibana: Stack Management > Saved Objects > Import cynthology-kibana-dashboards.ndjson.

input {{
  tcp {{
    port => {port}
    codec => json_lines
    ecs_compatibility => v8          # (connection details go to @metadata, not over the NAS's own "host" field)
    # For TLS (Log Center protocol "TLS"), uncomment and point at this server's certificate:
    # ssl_enabled => true
    # ssl_certificate => "/etc/logstash/certs/logstash.crt"
    # ssl_key => "/etc/logstash/certs/logstash.key"
  }}
  udp {{
    port => {port}
    codec => json
    ecs_compatibility => v8
  }}
}}

filter {{
  if ![cynthology][type] {{ drop {{ }} }}          # (only what a Cairnstone NAS sends)
}}

output {{
  elasticsearch {{
    hosts => ["https://localhost:9200"]
    # user => "logstash_writer"
    # password => "..."
    # ssl_certificate_authorities => ["/etc/logstash/certs/http_ca.crt"]
    index => "cynthology-%{{+YYYY.MM.dd}}"
    data_stream => false
  }}
}}
"""
