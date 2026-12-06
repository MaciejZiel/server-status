# server-status

[![CI](https://github.com/MaciejZiel/server-status/actions/workflows/ci.yml/badge.svg)](https://github.com/MaciejZiel/server-status/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

My demo apps (Reroute, Contrail, Undercut, plan-bot and my portfolio) run on a Pixel 6 in a drawer at home,
in Termux, behind nginx and a Cloudflare Tunnel. This is the status page for them, and it runs on the same phone:
a small Python process (standard library only) that checks each service every 45 seconds, keeps 8 days of
history in SQLite and serves one page with the current state and 24 h / 7 d bars.

Live: [status.maciejzielinski.dev](https://status.maciejzielinski.dev)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/desktop-dark.png">
  <img src="docs/screenshots/desktop-light.png" width="860" alt="The status page: Undercut is down behind its public URL, the other four services are up; each row has 24 hour and 7 day bars, and the 7 day bars show a four-hour stretch without data">
</picture>

<img src="docs/screenshots/mobile-dark.png" width="260" alt="The same page on a phone, dark theme">

<sub>Screenshots from `tools/run_demo.sh`: fake endpoints and invented history (one service down, a few short outages,
four hours with the status server switched off), invented host figures.</sub>

## What it shows, and how it stays honest

- **Services first**, failing ones on top. Each row says Up, Down or No recent data in words and with an icon.
  A down service shows the reason and since when (`public URL: HTTP 502 · since 12:28 (3 h)`), not a latency.
- **A failed check is retried once** after 3 s and only the second result is stored. Before this, one dropped request
  painted a whole hour amber.
- **Bars come from counts.** A segment is green with no failed checks, amber with some, red when at least half failed.
  Its filled height is the part of the hour (or six-hour block) that checks actually observed.
- **Gaps are gaps.** When the phone is off, nothing is recorded, so a pass rate alone would still say 100 %.
  The page shows the hatched stretch and "no data for 4 h" next to the bar; the JSON has `no_data_s_24h` / `no_data_s_7d`.
- **Public URL check.** Most services are checked on loopback, which says nothing about the tunnel or nginx in front
  of them. With `public_url` set, the checker also requests the address visitors use.
- **Host** in one line: uptime (to the hour) and CPU, memory and storage rounded to 5 %.

The public JSON never contains what is checked (`health_url`, `public_url`, `metrics_url`, hosts, ports, paths), nor exact byte counts, load, network or battery data; the only URL in it is the optional `link` you configure for each service.
A failed check is reported only as one of a fixed set of reasons (`timeout`, `connection refused`, `HTTP 502`, ...);
`status.public_host()` and `status.public_error()` are the only places that decide what leaves the process.

## Reading the host on Android 16

Most of `/proc` is denied to apps on recent Android, so each reader has a fallback and fails on its own
(a missing value shows as `n/a`, the rest keeps working). Checked in Termux without root:

| Value | Source used | Works |
| --- | --- | --- |
| Uptime | `/proc/uptime` denied, falls back to `CLOCK_BOOTTIME` | yes |
| CPU | `/proc/stat` denied, falls back to cpuidle residency in `/sys/devices/system/cpu/cpu*/cpuidle` | yes |
| Load average | `getloadavg()` (bionic uses `sysinfo()`; `/proc/loadavg` itself is denied) | yes |
| Memory | `/proc/meminfo` | yes |
| Storage | `statvfs` on `~`, `/data` and `/sdcard` (same volume) | yes |
| Network | `/proc/net/dev`, `/sys/class/net` and netlink `RTM_GETLINK` are all denied | no (collected, not published) |

## Limitations

- There is no outside monitor. If the phone or its Wi-Fi goes down, this page goes down with it and nobody is told;
  afterwards the history shows the stretch as "no data". There are no alerts of any kind.
- The public URL check leaves the phone and comes back through Cloudflare, so it catches a dead tunnel or a broken
  nginx location, not a problem visitors elsewhere might have.
- Uptime percentages are the share of passed checks in the time that was observed. Time without data is reported
  next to them, not counted as up or down.
- One process, sessions in memory: a restart logs the administrator out.

## Administrator view

Every figure the sampler collects (exact bytes, cores, load, power, temperature, network) and the full text of
failed checks, behind a login. It is off unless `SERVER_STATUS_ADMIN_TOKEN` is set to at least 24 characters;
without it `/admin` and `/api/admin/*` answer 404.

<img src="docs/screenshots/admin-dark.png" width="520" alt="The administrator view: a grid with uptime, CPU, memory, storage, power, temperature, load and network, above the same service list">

- `/admin/login` takes the token (POST over HTTPS, compared with `hmac.compare_digest`, never logged or sent back)
  and sets a random session id in a `__Secure-ss_admin` cookie (`HttpOnly`, `Secure`, `SameSite=Strict`, 12 hours).
  Sessions live in memory, at most 64.
- Login attempts are limited to 5 per 5 minutes per visitor, then 429 with `Retry-After`; nginx adds an outer limit.
  The visitor is the socket address, or `CF-Connecting-IP` when `SERVER_STATUS_TRUST_CF_CONNECTING_IP=yes` and the
  request comes from loopback. Behind the tunnel every request arrives from nginx on 127.0.0.1, so switch it on there,
  and only if nginx is reachable through the tunnel alone; otherwise the header could be forged.
- `/api/admin/status` is the same data as JSON. Both send `Cache-Control: no-store`. `POST /admin/logout` ends the session.

Generate the token on the server and keep it out of the repository:

```sh
umask 077
python3 -c 'import secrets;print(secrets.token_urlsafe(32))' > ~/.server-status-admin-token
```

and reference it from `deploy/termux/env`: `SERVER_STATUS_ADMIN_TOKEN="$(cat "$HOME/.server-status-admin-token")"`.

## Run it

```sh
cp services.example.toml services.toml       # edit your services
PYTHONPATH=src python3 -m server_status        # http://127.0.0.1:8090/
```

Or the demo with fake services and seeded history: `tools/run_demo.sh` (http://127.0.0.1:8190/, administrator token
`demo-token-for-screenshots-only-0000`).

### Services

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

### Environment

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

### HTTP

| Path | Description |
| --- | --- |
| `/` | The page |
| `/api/status` | The JSON the page polls (`Cache-Control: public, max-age=5`) |
| `/healthz` | Liveness probe |
| `/admin`, `/admin/login`, `/admin/logout`, `/api/admin/status` | Administrator view; 404 when no token is set |
| `/static/*`, `/favicon.ico`, `/apple-touch-icon.png` | Own CSS, JS and icons |

Checks and host sampling run in background threads; a request only reads the latest results and a JSON copy cached
for 5 seconds, so the page cannot be used to make the server do work.

## Self-hosting on Termux

```sh
pkg install python git
git clone https://github.com/MaciejZiel/server-status ~/server-status && cd ~/server-status
cp services.example.toml services.toml
cp deploy/termux/env.example deploy/termux/env   # keep SERVER_STATUS_TRUST_CF_CONNECTING_IP=yes behind the tunnel
sh deploy/termux/start.sh                     # loads env, takes a wake lock, runs python -m server_status
```

The example env assumes this setup: Cloudflare Tunnel to nginx to the app, all on the phone. It sets
`SERVER_STATUS_TRUST_CF_CONNECTING_IP=yes`, so the login limit is per visitor. Without it every request comes from
127.0.0.1, all visitors share one limit and anybody can lock the login for five minutes with five bad tokens
(the app logs a warning the first time it sees the header untrusted). Drop the line only if nginx is reachable
other than through the tunnel.

For autostart, copy `deploy/termux/boot-server-status` to `~/.termux/boot/server-status` (Termux:Boot) and `chmod +x` it.
The service binds to 127.0.0.1 and closes connections idle for 10 s, at most 64 at a time. nginx in front:

- `nginx-zones.conf` (in `http { }`): rate-limit zones keyed on `CF-Connecting-IP`, falling back to the remote address.
- `nginx-server-status.conf`: proxies `/status/` (use `SERVER_STATUS_BASE_PATH=/status`), GET/HEAD only, 10 requests/s per visitor.
- `nginx-headers.conf`: CSP, `nosniff`, `frame-ancestors 'none'`, `Referrer-Policy`, also on nginx's own error pages.
- `nginx-server-status-admin.conf` and `nginx-headers-admin.conf`: the administrator paths, no caching, 5 logins per minute.

Measured on a desktop with 4 services at the 45 s interval: about 40 MB RSS, 4 KB of JSON, about 1.5 ms per API request,
a few MB of SQLite for 8 days of history.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
. .venv/bin/activate && npx --yes pyright@1.1.414
```

Host readers are injectable (`HostReaders`), so tests never touch the real machine; the HTTP layer and the checker
are tested against local servers on random ports. CI runs the same on Python 3.12, 3.13 and 3.14.
Development tools and their licences are listed in `3rdparty_licenses.md`. MIT licence.
