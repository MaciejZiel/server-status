# Changelog

## Unreleased

### Added
- Administrator view: a process table with memory (PSS), swap, CPU, threads and running time per service and per
  process, and a 24 h memory line per service (`/api/admin/processes`, login required).
- A heart trace beside the banner: steady when all services are up, irregular when some are down, a flatline
  when all are, slow and dimmed when they are switched off on purpose, dotted without data. Decorative; it follows the
  banner state only and is drawn once, without motion, under `prefers-reduced-motion`.
- Planned downtime windows (`[[downtime]]` in `services.toml`): a service failing inside one is `paused`
  ("Switched off on purpose" with the owner's note) instead of down, and does not turn the banner red. New JSON fields
  `uptime_scheduled_*`, `planned_s_*`, `scheduled_pct_*` and `planned_windows`; segments overlapping a window carry
  `planned` and `scheduled_level`. A window declared after it began is marked `marked_afterwards`.

### Changed
- The page no longer shows the description under each service name (it stays in the JSON).
- A failed check is retried once after 3 s; only the second result is stored.
- Bar segments in the JSON are objects (`checks`, `failed`, `level`, `coverage`) instead of a pass ratio. The level
  comes from failure counts; `coverage` is the share of the segment that checks observed.
- A down service has `down_since` and no `latency_ms`.
- The page lists services first (failing ones on top), shows the host in one line, draws unobserved time as a hatched
  gap with a time axis under the bars, and uses a new palette in both themes.
- `CF-Connecting-IP` is used for the login limit only with `SERVER_STATUS_TRUST_CF_CONNECTING_IP=yes` and only from
  loopback peers. Behind Cloudflare Tunnel, set it, or every visitor shares one limit.

### Removed
- The blurred placeholder host cards on the public page and the `extra` list in the public JSON.

### Fixed
- The page, login and administrator pages load `app.js` and `app.css` with a content hash in the URL, so a browser or CDN
  that cached an older copy picks up a new deploy immediately.

### Added
- Administrator view (`/admin`, `/api/admin/status`) with every collected host figure (power, temperature, exact bytes, cores, load, network)
  and the full text of failed checks, behind a login with `SERVER_STATUS_ADMIN_TOKEN`. Disabled (404) when the token is unset.
  Sessions in memory (12 h, HttpOnly/Secure/SameSite=Strict cookie), login limited to 5 attempts per 5 minutes per visitor.
- nginx snippets for the administrator paths (no cache, login rate limit) and a generated-on-the-server token recipe.
- `tools/demo_app.py`: demo with an invented host, so screenshots never show real figures.
- Optional `public_url` per service, checked after `health_url`; a failure there reads `public URL: HTTP 502`.
- `no_data_s_24h` / `no_data_s_7d`: time without any check (the status server was not running).
