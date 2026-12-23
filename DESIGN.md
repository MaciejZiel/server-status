# Design

The public page, the administrator view and the login form share `src/server_status/static/app.css`.
The page is an Operate surface: a visitor wants one answer ("is it up, has it been up?") and leaves.

## Principles

- Services before the host. Failing services sort to the top.
- State is a word plus an icon (check, cross, dashed circle, pause for "Switched off on purpose"). Colour reinforces it, never carries it alone.
- Draw only what the server knows. No placeholder figures; a stretch without checks is hatched, not green.
- One HTML file, one stylesheet, one script, no fonts or scripts from elsewhere (strict CSP).

## Tokens

Role-named custom properties in `:root`, redefined for dark (system preference or the toggle).

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--bg` | `#f7f6f2` | `#171614` | page ground (warm paper / warm charcoal) |
| `--ink` | `#1f1e1b` | `#ebe9e3` | text, primary button, focus ring |
| `--muted` | `#5d5a53` | `#a39f96` | secondary text (6.4:1 / 6.9:1) |
| `--line` | `#dedad1` | `#33312c` | hairlines between rows |
| `--soft` | `#ece9e1` | `#24221f` | hover fill |
| `--up` / `--up-bar` | `#1d7a4a` / `#2e9a62` | `#5cc98f` / `#3fae72` | state text / bar fill |
| `--partial` / `--partial-bar` | `#985b00` / `#8f5a00` | `#e8b04e` / `#f2c46a` | some failed checks |
| `--down` / `--down-bar` | `#b4302a` / `#7f1d16` | `#f2786b` / `#d8503d` | down |
| `--hatch` | `#8f897d` | `#7a756c` | no-data hatching, scrollbar, link underline |

State text colours are at least 4.5:1 on `--bg`; bar fills and the hatch at least 3:1 (graphical objects).
The three bar fills also differ from each other in lightness by at least 1.5:1, so they do not rely on hue.

## Type

System UI family on purpose: the page has to be tiny and self-contained. Four sizes: 14 px (meta,
axis, labels), 16 px (body), 18 px (banner, service names, section heading), 24 px (title).
Weights 400 / 550-600 / 650. Every number uses tabular figures. Sentence case everywhere.

## Layout

- Max width 72rem, 16 px side padding (safe-area aware).
- Header: favicon mark, title, banner (role=status) with the heart trace beside it, theme toggle.
- Host line between hairlines.
- Services: a list of rows separated by hairlines, no cards or shadows. From 64rem the row is a
  three-column grid (service, 24 h, 7 d) with column labels above and one shared time axis below.
  Narrower, the bars stack under the service and the axis appears under the first row only.

- Administrator process table: one table, groups as rows that open to their processes, sorted by memory or CPU from
  the column heading. Below 52rem only name, memory and CPU stay as columns; the rest moves under the name.

## Uptime bar (the signature)

24 hourly or 28 six-hour segments. Colour = what the checks saw (up, partial, down). Filled height =
the share of the segment that checks observed (`coverage` from the API); the rest shows the hatch.
Each bar has an `aria-label` summary; each segment a `title` with the time range and counts.
A segment at least half inside a planned downtime window (or with no check outside it) is an empty outlined slot,
neither a state colour nor the no-data hatch; a smaller planned part takes its colour from the checks outside it.

## Motion

A 120 ms background-colour change on button hover, and the heart trace. Both go under `prefers-reduced-motion`.

## Heart trace

A 144 × 28 px canvas beside the banner, drawn like a bedside monitor: the sweep writes the trace left to right at
50 px/s, the newest beat is strongest and the older ones fade, with a short blank gap just ahead of the sweep.
It is decorative (`aria-hidden`, outside the live region) and its only input is the banner state, the word the
page already prints, so it never carries a figure of its own.

| Banner state | Trace | Colour |
| --- | --- | --- |
| `up` | steady sinus rhythm, about 63 beats a minute | `--up` |
| `degraded` | irregular: some beats early (with a pause after), some skipped | `--partial` |
| `down` | flatline; after one sweep the trace stops and only a slow glow under it remains | `--down` |
| `paused` | slow rhythm (about 35 a minute), lower and dimmed | `--muted` at 70 % |
| `unknown` (no data, server unreachable) | dotted baseline, still after one sweep | `--hatch` |

A new state takes over at the next beat (or at once, if the current beat is back on the baseline), so a change on
refresh rolls in with the sweep rather than cutting. The loop pauses in hidden tabs and when the header is scrolled
out of view, and stops once a flat state has settled. Under reduced motion the trace is drawn once, evenly, with no
sweep and no glow.
