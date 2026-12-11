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
- Header: favicon mark, title, banner (role=status), theme toggle.
- Host line between hairlines.
- Services: a list of rows separated by hairlines, no cards or shadows. From 64rem the row is a
  three-column grid (service, 24 h, 7 d) with column labels above and one shared time axis below.
  Narrower, the bars stack under the service and the axis appears under the first row only.

## Uptime bar (the signature)

24 hourly or 28 six-hour segments. Colour = what the checks saw (up, partial, down). Filled height =
the share of the segment that checks observed (`coverage` from the API); the rest shows the hatch.
Each bar has an `aria-label` summary; each segment a `title` with the time range and counts.
A segment at least half inside a planned downtime window (or with no check outside it) is an empty outlined slot,
neither a state colour nor the no-data hatch; a smaller planned part takes its colour from the checks outside it.

## Motion

Only a 120 ms background-colour change on button hover; removed under `prefers-reduced-motion`.
