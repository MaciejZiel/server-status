# server-status

[![CI](https://github.com/MaciejZiel/server-status/actions/workflows/ci.yml/badge.svg)](https://github.com/MaciejZiel/server-status/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

A status page for the demo apps I host on an old Pixel 6 (Reroute, Contrail, Undercut, plan-bot and my portfolio),
running on the same phone in Termux behind nginx and a Cloudflare Tunnel.

It is a small Python process using only the standard library. It checks each service every 45 seconds, keeps
8 days of history in SQLite and serves one page with the current state and 24 h / 7 d bars.

Live: [status.maciejzielinski.dev](https://status.maciejzielinski.dev)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/desktop-dark.png">
  <img src="docs/screenshots/desktop-light.png" width="860" alt="The status page: Undercut is down behind its public URL, the other four services are up; each row has 24 hour and 7 day bars, and the 7 day bars show a four-hour stretch without data">
</picture>

<img src="docs/screenshots/mobile-dark.png" width="260" alt="The same page on a phone, dark theme">

<sub>Screenshots from `tools/run_demo.sh`: fake endpoints and invented history (one service down, a few short outages,
four hours with the status server switched off), invented host figures.</sub>

## Quick start

```sh
cp services.example.toml services.toml       # edit your services
PYTHONPATH=src python3 -m server_status        # http://127.0.0.1:8090/
```

Or the demo with fake services and seeded history: `tools/run_demo.sh` (http://127.0.0.1:8190/, administrator token
`demo-token-for-screenshots-only-0000`).


### Services found automatically

Set `SERVER_STATUS_DISCOVER_URL` to a JSON document of the form
`{"services": [{"id": "...", "name": "...", "url": "https://...", "description": "..."}]}` and the page reads it every
`SERVER_STATUS_DISCOVER_INTERVAL` seconds (default 900). Any listed site that `services.toml` does not already name
(by id, or by the host of its `link` or `public_url`) is checked through its public address. If the document cannot be
read, the last good list stays. The live deployment points it at the portfolio's `live.json`, which the portfolio
build writes from the projects it links as live, so a new demo is monitored without editing this server.

## How it works

- Services come first, failing ones on top. Each row says Up, Down or No recent data in words and with an icon.
  A down service shows the reason and since when (`public URL: HTTP 502 · since 12:28 (3 h)`).
- A failed check is retried once after 3 s, and only the second result is stored, so one dropped request does not
  mark an hour as degraded.
- A bar segment is green with no failed checks, amber with some, and red when at least half failed. Its filled height
  is the part of the hour (or six-hour block) that checks actually covered.
- When the phone is off, nothing is recorded. The page draws that time as a hatched gap with "no data for 4 h" next
  to the bar, and the JSON reports it as `no_data_s_24h` / `no_data_s_7d`.
- Most services are checked on loopback, which says nothing about the tunnel or nginx. With `public_url` set, the
  checker also requests the address visitors use.
- The host is one line: uptime to the hour, and CPU, memory and storage rounded to 5 %.
- A service I switch off on purpose can be declared as planned downtime (see below). Inside the window it reads
  "Switched off on purpose" with my note instead of Down, and it does not count against the banner.

## Planned downtime

Add a window to `services.toml`, below the services, and restart the status page:

```toml
[[downtime]]
service = "undercut"                     # a service id from this file
from = 2026-12-03T00:00:00+01:00         # TOML date-time with a UTC offset
until = 2026-12-08T23:59:00+01:00        # optional; leave it out while the service is still off
note = "Switched off while I rework it"  # optional, public, one line, at most 120 characters
```

Checks keep running inside a window and are stored as usual; only how they count changes. A service that fails inside
an active window is `paused`, and a service that answers anyway is shown as up. Windows can be declared for the past
too, but the server remembers when it first saw each window (in the SQLite file), and one declared after it began is
published with `"marked_afterwards": true` and shown as "marked afterwards", so a window cannot quietly cover an
outage that was not planned. Narrowing a window (closing an open one, shortening it) keeps its original declaration
time; widening it, or taking it out of the file and putting it back, counts as a new declaration.

What the JSON adds per service (nothing existing changes meaning):

| Field | Meaning |
| --- | --- |
| `state` | can also be `paused`: inside a planned window now and not answering. `summary.state` ignores paused services (`paused` when all are) |
| `uptime_24h` / `uptime_7d` | unchanged: the share of all checks that passed, planned windows included |
| `uptime_scheduled_24h` / `_7d` | the share of passed checks outside planned windows (`null` if every check was inside one) |
| `planned_s_24h` / `_7d` | seconds of the period inside planned windows |
| `scheduled_pct_24h` / `_7d` | the share of the period outside planned windows, in % |
| `planned_windows` | windows overlapping the last 7 days: `from`, `until` (`null` = open), `note`, `declared_at`, `marked_afterwards` |
| `bars_*[i].planned`, `.scheduled_level` | only on segments that overlap a window: the share of the segment inside it, and the level of the checks outside it (`null` if none) |

The page shows uptime while scheduled as the main number and the share of all checks under it.

The public JSON contains no checked URLs, hosts, ports or paths, no exact byte counts, and no load, network or battery
data. The only URL in it is the optional `link` per service. A failed check is reported as one of a fixed set of
reasons (`timeout`, `connection refused`, `HTTP 502`, ...). `status.public_host()` and `status.public_error()` are the
only places that decide what leaves the process.

Checks and host sampling run in background threads. A request only reads the latest results and a JSON copy cached
for 5 seconds, so loading the page cannot make the server do extra work.

## Reading the host on Android 16

Most of `/proc` is denied to apps on recent Android, so each reader has a fallback and fails on its own
(a missing value shows as `n/a`). Checked in Termux without root:

| Value | Source used | Works |
| --- | --- | --- |
| Uptime | `/proc/uptime` denied, falls back to `CLOCK_BOOTTIME` | yes |
| CPU | `/proc/stat` denied, falls back to cpuidle residency in `/sys/devices/system/cpu/cpu*/cpuidle` | yes |
| Load average | `getloadavg()` (bionic uses `sysinfo()`; `/proc/loadavg` itself is denied) | yes |
| Memory | `/proc/meminfo` | yes |
| Storage | `statvfs` on `~`, `/data` and `/sdcard` (same volume) | yes |
| Network | `/proc/net/dev`, `/sys/class/net` and netlink `RTM_GETLINK` are all denied | no (collected, not published) |

## Limitations

- There is no outside monitor and there are no alerts. If the phone or its Wi-Fi goes down, the page goes down with
  it; afterwards the history shows that stretch as "no data".
- The public URL check leaves the phone and comes back through Cloudflare. It catches a dead tunnel or a broken nginx
  location, but it cannot see problems that only visitors elsewhere have.
- Uptime percentages are the share of passed checks in the observed time. Time without data is shown next to them.
  With planned downtime, the main number leaves out the checks inside the windows and the raw share is shown under it.
- Planned downtime is read at startup only, and there is no form for it in the administrator view yet.
- One process with sessions in memory: a restart logs the administrator out.

## Administrator view

A login-protected page with every figure the sampler collects (exact bytes, cores, load, power, temperature, network)
and the full text of failed checks. It is off unless `SERVER_STATUS_ADMIN_TOKEN` is set to at least 24 characters;
without it `/admin` and `/api/admin/*` answer 404.

<img src="docs/screenshots/admin-dark.png" width="520" alt="The administrator view: a grid with uptime, CPU, memory, storage, power, temperature, load and network, above the same service list and a table of processes grouped by service">

- `/admin/login` takes the token (POST over HTTPS, compared with `hmac.compare_digest`, never logged or echoed) and
  sets a random session id in a `__Secure-ss_admin` cookie (`HttpOnly`, `Secure`, `SameSite=Strict`, 12 hours).
  At most 64 sessions are kept in memory.
- Login attempts are limited to 5 per 5 minutes per visitor (IPv6 per /64), then 429 with `Retry-After`. The visitor
  is the socket address, or `CF-Connecting-IP` when `SERVER_STATUS_TRUST_CF_CONNECTING_IP=yes` and the request comes
  from loopback. See [Self-hosting on Termux](#self-hosting-on-termux) for when to set it.
- A process table shows what each service, PostgreSQL, the tunnel and the page itself use: memory (PSS), swap, CPU,
  threads and running time. A row opens to its processes. See [Processes](#processes).
- `/api/admin/status` returns the same data as JSON, `/api/admin/processes` the process table. Both send `Cache-Control: no-store`. `POST /admin/logout` ends
  the session.

### Processes

- A process belongs to a service when its working directory is `~/<service id>/...` or it was started by
  `run-<service id>*.sh`; otherwise it takes its parent's group.
- Memory is PSS from `/proc/<pid>/smaps_rollup`: a shared page is split between the processes using it, so rows add up
  even for PostgreSQL. Where PSS is not readable the row shows RSS and says so.
- CPU is the change in CPU time between two samples; 100 % is one core.
- Without root only processes of the same Android user are visible, so the system's own are missing. CPU of a process
  that started and ended between two samples is not counted.
- Command lines can hold secrets, so the browser only gets a program, script or module name (`procs.safe_name()`).
- Nothing is sampled for the table while no administrator page is visible, apart from one reading every 5 minutes for
  the 24 h memory line (one day is kept). On the Pixel 6 with about 95 processes a CPU sample costs 25 ms of one core, and
  the memory reading, at most once a minute, 350 ms.

Generate the token on the server and keep it out of the repository:

```sh
umask 077
python3 -c 'import secrets;print(secrets.token_urlsafe(32))' > ~/.server-status-admin-token
```

and reference it from `deploy/termux/env`: `SERVER_STATUS_ADMIN_TOKEN="$(cat "$HOME/.server-status-admin-token")"`.

## Configuration

The service list (`services.toml`), environment variables and HTTP paths are described in
[docs/configuration.md](docs/configuration.md).

## Self-hosting on Termux

```sh
pkg install python git
git clone https://github.com/MaciejZiel/server-status ~/server-status && cd ~/server-status
cp services.example.toml services.toml
cp deploy/termux/env.example deploy/termux/env
sh deploy/termux/start.sh                     # loads env, takes a wake lock, runs python -m server_status
```

The example env assumes Cloudflare Tunnel to nginx to the app, all on the phone, and sets
`SERVER_STATUS_TRUST_CF_CONNECTING_IP=yes`. Without it every request arrives from nginx on 127.0.0.1, all visitors
share one login limit, and five bad tokens lock everyone out for five minutes (the app logs a warning the first time
it sees the header untrusted). Remove the line if nginx can be reached other than through the tunnel, because then
the header could be forged.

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

Host readers are injectable (`HostReaders`), so tests never touch the real machine. The HTTP layer and the checker
are tested against local servers on random ports. CI runs the same on Python 3.12, 3.13 and 3.14.
Development tools and their licences are listed in `3rdparty_licenses.md`. MIT licence.
