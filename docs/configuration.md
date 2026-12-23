# Configuration

## Services

```toml
[[services]]
id = "reroute"
name = "Reroute"
description = "Live Warsaw transit map and delay data"
health_url = "http://127.0.0.1:8081/health"        # checked from the server; 2xx/3xx = up; never sent to the browser
public_url = "https://reroute.example.com/health"  # optional: the address visitors use, checked after health_url
link = "https://reroute.example.com/"              # optional link on the service name
metrics_url = "http://127.0.0.1:8081/api/stats"    # optional JSON document

[[services.metrics]]
path = "observations.today"                        # dotted path, list indexes allowed
label = "Observations today"
```

Only numbers, booleans and short strings at the configured paths are shown. `timeout` (0.5 to 30 s, default 5) is optional.

## Planned downtime

```toml
[[downtime]]
service = "undercut"                       # required: a service id from this file
from = 2026-12-03T00:00:00+01:00           # required: TOML date-time with a UTC offset (+01:00 or Z)
until = 2026-12-08T23:59:00+01:00          # optional: leave out while the service is still off
note = "Switched off while I rework it"    # optional: public, one line, at most 120 characters
```

The window is `[from, until)`. Windows are read at startup, so restart the status page after editing. See
[Planned downtime](../README.md#planned-downtime) for how they count and what the JSON adds.

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `SERVER_STATUS_HOST` / `_PORT` | `127.0.0.1` / `8090` | Listen address |
| `SERVER_STATUS_BASE_PATH` | empty | URL prefix when served below a path, e.g. `/status` |
| `SERVER_STATUS_TITLE` | `Home server status` | Page title |
| `SERVER_STATUS_SERVICES_FILE` | `services.toml` | Service list |
| `SERVER_STATUS_DB_PATH` | `data/status.sqlite` | Check history |
| `SERVER_STATUS_CHECK_INTERVAL` | `45` | Seconds between checks (min 5) |
| `SERVER_STATUS_HOST_INTERVAL` | `15` | Seconds between host samples (min 2) |
| `SERVER_STATUS_RETENTION_DAYS` | `8` | Days of history kept (min 8) |
| `SERVER_STATUS_STORAGE_PATH` | `~` | Path whose filesystem is shown as storage |
| `SERVER_STATUS_ADMIN_TOKEN` | unset | Administrator view secret (min 24 characters); unset = view disabled |
| `SERVER_STATUS_TRUST_CF_CONNECTING_IP` | `no` | Key the login limit on `CF-Connecting-IP` from loopback peers |
| `SERVER_STATUS_LOG` | `INFO` | Log level |

Names from before the rename to server-status are still read for one release, with a deprecation warning.

## HTTP

| Path | Description |
| --- | --- |
| `/` | The page |
| `/api/status` | The JSON the page polls (`Cache-Control: public, max-age=5`) |
| `/healthz` | Liveness probe |
| `/admin`, `/admin/login`, `/admin/logout`, `/api/admin/status`, `/api/admin/processes` | Administrator view; 404 when no token is set |
| `/static/*`, `/favicon.ico`, `/apple-touch-icon.png` | Own CSS, JS and icons |
