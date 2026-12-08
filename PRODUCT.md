# Product

<!-- impeccable:product-schema 1 -->

<!-- Written from the repository (README, code, tests, git history) without an interview. Facts below
     come from those sources; open questions are marked as such. -->

## Platform

web

## Users

- Visitors of the owner's demo apps (and recruiters following a link from the portfolio) who want to know, in a few seconds, whether a given app is up right now and how reliable it has been.
- The owner, who checks the same page, and the token-protected administrator view, from a phone or laptop to see what broke and since when.

## Product Purpose

A read-only status page for a self-hosted home server that runs several small demo apps. It shows each service's current state, 24 h and 7 d history, and a few coarse host figures. Success: a visitor answers "is it up, and has it been up?" without reading anything else, and an outage (including one in the tunnel or nginx in front of a service) is visible and explained.

## Positioning

The page is served by the machine it reports on, an old Android phone running Termux, with no cloud monitor in front. The code is Python standard library only and is written for that hardware: `/proc` is mostly denied on Android 16, so host readers fall back to `CLOCK_BOOTTIME`, cpuidle residency and `sysinfo()`. Public copy calls the host a "home server" (owner's decision in the git history); the phone story belongs in the README.

## Operating Context

- Python process bound to 127.0.0.1 behind nginx and a Cloudflare Tunnel, started by Termux:Boot.
- Checks every 45 s, history in SQLite (8 days), page polls `/api/status` every 15 s.
- When the phone is off, nothing is recorded and the page itself is unreachable.

## Capabilities and Constraints

- Public JSON never carries URLs, hosts, ports, exact byte counts or battery data; failure reasons are a fixed vocabulary.
- Strict CSP: no inline scripts or styles, no CDN scripts or fonts, `form-action 'none'` on public pages.
- Light and dark themes, following the system with a manual toggle.
- Administrator view with every collected host figure behind a token login.

## Brand Commitments

- Name: server-status. Default page title "Home server status".
- Mark: the heartbeat line on a dark rounded square (`docs/logo.svg`, `static/favicon.svg`).
- Public page must not mention the phone, Android, Termux or the battery (tests enforce it).

## Evidence on Hand

- The live page and its JSON (`status.maciejzielinski.dev`), the demo (`tools/run_demo.sh`) with invented history.
- No user numbers, SLAs or testimonials exist. Do not invent uptime claims.

## Product Principles

1. Services first: the page answers "is it up?" before anything else.
2. Honest numbers: gaps without data are shown as gaps, failures are confirmed before they count, nothing is drawn that the server does not know.
3. State is said in words and icons, colour only reinforces it.
4. Small and self-contained: one HTML page, one CSS file, one script, no third-party requests.

## Accessibility & Inclusion

WCAG 2.2 AA as the floor: 4.5:1 text contrast in both themes, keyboard focus visible, uptime bars summarised in text for screen readers, usable at 390 px and at 200 % zoom.
