"use strict";
(() => {
  const REFRESH_MS = 15000;
  const $ = (id) => document.getElementById(id);

  // ---- theme -------------------------------------------------------------
  const root = document.documentElement;
  try {
    const saved = localStorage.getItem("theme");
    if (saved === "light" || saved === "dark") root.dataset.theme = saved;
  } catch (_) { /* storage unavailable */ }
  const systemDark = matchMedia("(prefers-color-scheme: dark)");
  const effective = () => root.dataset.theme || (systemDark.matches ? "dark" : "light");
  const syncToggle = () => $("theme").setAttribute("aria-pressed", String(effective() === "dark"));
  syncToggle();
  systemDark.addEventListener("change", syncToggle);
  $("theme").addEventListener("click", () => {
    const next = effective() === "dark" ? "light" : "dark";
    root.dataset.theme = next;
    syncToggle();
    try { localStorage.setItem("theme", next); } catch (_) { /* ignore */ }
  });

  // ---- helpers (all dynamic text goes through textContent) ----------------
  const h = (tag, cls, text, attrs) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = text;
    if (attrs) for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    return el;
  };
  const NA = "n/a";
  const nf = new Intl.NumberFormat("en", { maximumFractionDigits: 1 });
  const pctText = (p) => (p == null ? NA : `${nf.format(p)}%`);
  const clock = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
  const dayClock = new Intl.DateTimeFormat("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit" });
  const when = (ts) => {
    const d = new Date(ts * 1000);
    return (d.toDateString() === new Date().toDateString() ? clock : dayClock).format(d);
  };
  const duration = (s) => {
    const m = Math.round(s / 60);
    if (m < 60) return `${Math.max(1, m)} min`;
    const hrs = Math.floor(m / 60), rest = Math.round((m % 60) / 5) * 5;
    if (hrs < 10 && rest > 0 && rest < 60) return `${hrs} h ${rest} min`;
    if (hrs < 48) return `${Math.round(m / 60)} h`;
    return `${Math.floor(hrs / 24)} d ${hrs % 24} h`;
  };
  const ago = (ts) => {
    const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    return s < 60 ? `${s} s ago` : `${duration(s)} ago`;
  };

  // One icon set, drawn on a 16 px grid with the same stroke: the state is never colour alone.
  const ICONS = {
    up: [["circle", { cx: 8, cy: 8, r: 6.5 }], ["path", { d: "M5 8.3l2 2 4-4.3" }]],
    down: [["circle", { cx: 8, cy: 8, r: 6.5 }], ["path", { d: "M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4" }]],
    degraded: [["circle", { cx: 8, cy: 8, r: 6.5 }], ["path", { d: "M8 4.8v3.6M8 11h.01" }]],
    unknown: [["circle", { cx: 8, cy: 8, r: 6.5, "stroke-dasharray": "2.2 2.2" }]],
    paused: [["circle", { cx: 8, cy: 8, r: 6.5 }], ["path", { d: "M6.5 5.5v5M9.5 5.5v5" }]],
  };
  const SVG = "http://www.w3.org/2000/svg";
  function icon(state) {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "icon");
    for (const [tag, attrs] of ICONS[state] || ICONS.unknown) {
      const el = document.createElementNS(SVG, tag);
      for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
      svg.append(el);
    }
    return svg;
  }

  // ---- host -----------------------------------------------------------------
  const uptimeText = (s) => {
    const d = Math.floor(s / 86400), hr = Math.floor((s % 86400) / 3600);
    return d ? `${d} d ${hr} h` : hr ? `${hr} h` : "under 1 h";
  };

  function renderHost(host) {
    const el = $("host");
    if (host.exact === true) { renderHostDetail(el, host); return; }
    // Public figures are rounded to 5 % on the server; "~" says so.
    const usage = (p) => (p == null ? NA : `~${p}%`);
    const parts = [
      ["up", host.uptime_s != null ? uptimeText(host.uptime_s) : NA],
      ["CPU", usage(host.cpu_percent)],
      ["memory", usage(host.memory_percent)],
      ["storage", usage(host.storage_percent)],
    ];
    const items = parts.map(([label, value]) => {
      const item = h("span", "host-item");
      item.append(`${label} `, h("b", "num", value));
      return item;
    });
    el.replaceChildren(h("span", "host-label", "Host"), ...items);
  }

  // Administrator view: every figure, as a dense list rather than a row of cards.
  function renderHostDetail(el, host) {
    const sub = host.sub || {};
    const exact = (p) => (p == null ? NA : `${nf.format(p)}%`);
    const rows = [
      ["Uptime", host.uptime_s != null ? uptimeText(host.uptime_s) : NA, "since last boot"],
      ["CPU", exact(host.cpu_percent), sub.cpu],
      ["Memory", exact(host.memory_percent), sub.memory],
      ["Storage", exact(host.storage_percent), sub.storage],
    ];
    for (const c of Array.isArray(host.extra) ? host.extra : []) {
      rows.push([c.label, c.unit ? `${c.value} ${c.unit}` : c.value, c.sub]);
    }
    const dl = h("dl", "host-grid");
    for (const [label, value, note] of rows) {
      const group = h("div");
      group.append(h("dt", "", label), h("dd", "num", value));
      if (note) group.append(h("dd", "note num", note));
      dl.append(group);
    }
    el.replaceChildren(dl);
  }

  // ---- services ---------------------------------------------------------------
  const STATE_WORD = { up: "Up", down: "Down", unknown: "No recent data", paused: "Switched off on purpose" };
  const ORDER = { down: 0, unknown: 1, up: 2, paused: 3 };
  const OFF = "switched off on purpose";

  // The planned downtime window a service is in at `ts`, if any.
  const windowAt = (s, ts) => (s.planned_windows || []).find((w) => w.from <= ts && (w.until == null || ts < w.until));

  function history(span, s, generatedAt) {
    const buckets = (span === "24h" ? s.bars_24h : s.bars_7d) || [];
    const pct = span === "24h" ? s.uptime_24h : s.uptime_7d;
    const noData = (span === "24h" ? s.no_data_s_24h : s.no_data_s_7d) || 0;
    const planned = (span === "24h" ? s.planned_s_24h : s.planned_s_7d) || 0;
    const scheduled = span === "24h" ? s.uptime_scheduled_24h : s.uptime_scheduled_7d;
    const hours = span === "24h" ? 24 : 7 * 24;
    const size = (hours * 3600) / buckets.length;
    const start = generatedAt - hours * 3600;
    const counts = { up: 0, partial: 0, down: 0, none: 0, gaps: 0, planned: 0 };
    const bar = h("div", "bar");
    buckets.forEach((b, i) => {
      const from = start + i * size;
      const range = `${when(from)}–${when(from + size)}`;
      // A segment mostly inside a planned window (or with no check outside it) is drawn as planned;
      // otherwise its colour comes from the checks outside the window.
      const off = b && b.planned > 0 && (b.planned >= 0.5 || b.scheduled_level == null);
      const level = !b ? "none" : off ? "planned" : b.scheduled_level || b.level;
      counts[level] = (counts[level] || 0) + 1;
      let text = !b ? "no data" : b.failed ? `${b.failed} of ${b.checks} checks failed` : `${b.checks} checks, all passed`;
      if (b && b.planned > 0) text += `; ${OFF} for ${duration(b.planned * size)}`;
      const seg = h("i", `seg-${level}`);
      // The filled height is the part of the bucket that was observed; the rest stays hatched.
      if (b && !off && b.coverage < 0.95) {
        counts.gaps += 1;
        seg.style.setProperty("--cov", `${Math.max(8, Math.round(b.coverage * 100))}%`);
        text += `; no data for ${duration((1 - b.coverage) * size)}`;
      }
      seg.title = `${range}: ${text}`;
      bar.append(seg);
    });
    const unit = span === "24h" ? "hours" : "six-hour blocks";
    const summary = [
      `${counts.up} ${unit} with no failed checks`,
      counts.partial && `${counts.partial} with some failed checks`,
      counts.down && `${counts.down} with at least half of the checks failed`,
      counts.planned && `${counts.planned} ${OFF}`,
      counts.none && `${counts.none} without data`,
      counts.gaps && `${counts.gaps} only partly observed`,
    ].filter(Boolean).join(", ");
    const label = span === "24h" ? "Last 24 hours" : "Last 7 days";
    bar.setAttribute("role", "img");
    // With planned downtime the main number is uptime while scheduled; the share of all checks follows.
    const shown = planned ? scheduled : pct;
    const passed = pct != null ? `${nf.format(pct)}% of all checks passed.` : "";
    bar.setAttribute("aria-label", `${label}: ${summary}. ${planned && scheduled != null
      ? `${nf.format(scheduled)}% of checks passed while scheduled, ${passed}` : passed}`);

    const cell = h("div", `hist hist-${span}`);
    cell.append(
      h("span", "hist-span", span === "24h" ? "24 h" : "7 d"),
      bar,
      h("span", "hist-pct num", planned && scheduled == null ? "off" : pctText(shown)),
    );
    const axis = h("div", "axis", null, { "aria-hidden": "true" });
    axis.append(h("span", "", span === "24h" ? "24 h ago" : "7 d ago"), h("span", "", "now"));
    cell.append(axis);
    if (planned >= 60) {
      const from = generatedAt - hours * 3600;
      const late = (s.planned_windows || []).some((w) => w.marked_afterwards && (w.until == null || w.until > from));
      cell.append(h("span", "gap-note num",
        `${pctText(pct)} of all checks passed, ${duration(planned)} ${OFF}${late ? " (marked afterwards)" : ""}`));
    }
    if (noData >= 60) cell.append(h("span", "gap-note", `no data for ${duration(noData)}`));
    return cell;
  }

  function current(s, generatedAt) {
    const p = h("p", "svc-now num");
    if (s.state === "down") {
      p.classList.add("is-down");
      p.append(s.error || "failing");
      if (s.down_since) {
        // No passing check on record: the outage may be older than the history the server keeps.
        const since = s.down_since_before ? "since at least" : "since";
        p.append(` · ${since} ${when(s.down_since)} (${duration(Date.now() / 1000 - s.down_since)})`);
      }
    } else if (s.state === "up" && s.latency_ms != null) {
      p.append(`${Math.round(s.latency_ms)} ms`);
    } else if (s.state === "paused") {
      const w = windowAt(s, generatedAt);
      if (w) {
        const parts = [w.note, `since ${when(w.from)} (${duration(generatedAt - w.from)})`];
        if (w.until != null) parts.push(`until ${when(w.until)}`);
        if (w.marked_afterwards) parts.push("marked afterwards");
        p.append(parts.filter(Boolean).join(" · "));
      }
    } else if (s.state === "unknown") {
      p.append(s.checked_at ? `last check ${ago(s.checked_at)}` : "not checked yet");
    }
    for (const m of s.metrics || []) {
      const val = typeof m.value === "number" ? nf.format(m.value) : String(m.value);
      if (p.childNodes.length) p.append(" · ");
      p.append(`${m.label} `, h("b", "", m.unit ? `${val} ${m.unit}` : val));
    }
    return p;
  }

  function renderServices(list, generatedAt) {
    const box = $("svc");
    if (!list.length) {
      box.replaceChildren(h("li", "empty", "No services configured yet. Add them to services.toml (see services.example.toml)."));
      return;
    }
    const sorted = list.map((s, i) => [s, i])
      .sort((a, b) => (ORDER[a[0].state] ?? 1) - (ORDER[b[0].state] ?? 1) || a[1] - b[1])
      .map(([s]) => s);
    box.replaceChildren(...sorted.map((s) => {
      const row = h("li", "svc", null, { "data-state": s.state });
      const info = h("div", "svc-info");
      const head = h("div", "svc-head");
      const state = h("span", "state", null, { "data-state": s.state });
      state.append(icon(s.state), h("span", "", STATE_WORD[s.state] || STATE_WORD.unknown));
      const name = h("h3", "svc-name");
      if (s.link && /^https?:/.test(s.link)) {
        name.append(h("a", "", s.name, { href: s.link, rel: "noopener noreferrer" }));
      } else { name.textContent = s.name; }
      head.append(name, state);
      info.append(head);
      info.append(current(s, generatedAt));
      row.append(info, history("24h", s, generatedAt), history("7d", s, generatedAt));
      return row;
    }));
  }

  function bannerFor(data) {
    const services = data.services || [];
    const down = services.filter((s) => s.state === "down");
    const paused = services.filter((s) => s.state === "paused");
    const total = services.length;
    const off = paused.length === 1 ? `${paused[0].name} is` : `${paused.length} are`;
    switch (data.summary.state) {
      case "up":
        if (paused.length) return ["up", `${data.summary.up} of ${total} services are up, ${off} ${OFF}`];
        return ["up", total === 1 ? "The service is up" : `All ${total} services are up`];
      case "paused":
        return ["paused", total === 1 ? `The service is ${OFF}` : `All ${total} services are ${OFF}`];
      case "down":
        // Every service that should be running is down; the ones off on purpose are not among them.
        if (paused.length) return ["down", `${down.length} of ${total} services are down, ${off} ${OFF}`];
        return ["down", total === 1 ? "The service is down" : `All ${total} services are down`];
      case "degraded":
        return ["degraded", down.length === 1 ? `${down[0].name} is down` : `${down.length} of ${total} services are down`];
      default: {
        const up = data.summary.up || 0;
        if (!total) return ["unknown", "No services configured"];
        if (!up) return ["unknown", "Waiting for the first checks"];
        const stale = services.filter((s) => s.state === "unknown").length;
        return ["unknown", `${up} of ${total} services up, ${stale} without recent data`];
      }
    }
  }

  // ---- heart trace ------------------------------------------------------------
  // A decorative ECG-style trace next to the banner (aria-hidden; the banner text is what assistive tech reads).
  // It is driven by the banner state alone, the same word the page already prints, so it shows nothing more:
  // no latency, no counts, no names. The rhythm below is invented; only its character follows the state.
  const RATE = 100; // samples per second; two samples per CSS pixel, so the sweep moves at 50 px/s
  const RHYTHM = {
    up: { color: "--up", alpha: 1, amp: 1, beat: 95, jitter: 2 }, // steady sinus rhythm, about 63 per minute
    degraded: { color: "--partial", alpha: 1, amp: 1, beat: 80, jitter: 8, irregular: true }, // early and skipped beats
    paused: { color: "--muted", alpha: 0.7, amp: 0.6, beat: 170, jitter: 0 }, // slow and dimmed
    down: { color: "--down", alpha: 1, flat: true }, // flatline, then the trace goes still
    unknown: { color: "--hatch", alpha: 1, flat: true, dotted: true }, // idle dotted baseline
  };
  // One beat as [tick, value] corners (a tick is one sample); values between corners are interpolated.
  const SHAPES = {
    normal: [[0, 0], [6, 0], [9, 0.1], [13, 0.1], [16, 0], [22, 0], [24, -0.12], [27, 1], [30, -0.3], [32, 0],
      [42, 0.02], [48, 0.22], [55, 0.26], [62, 0]],
    pvc: [[0, 0], [3, -0.18], [9, 0.85], [16, -0.5], [22, 0], [30, -0.05], [42, -0.24], [56, 0]],
    dropped: [[0, 0], [6, 0], [9, 0.1], [13, 0.1], [16, 0]],
    flat: [[0, 0]],
  };

  function createTrace(wrap) {
    const canvas = wrap && wrap.querySelector("canvas");
    const ctx = canvas && canvas.getContext && canvas.getContext("2d");
    // Decoration must never stop the page: without these, there is simply no trace.
    if (!ctx || !window.Path2D || !window.ResizeObserver || !window.IntersectionObserver) return { set() {} };
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const GAP = 12; // samples blanked ahead of the sweep, like the erase bar on a ward monitor
    let w = 0, ht = 0, n = 0, ys = new Float32Array(0), keys = [];
    let state = "unknown", head = 0, settle = 1, written = 0, raf = 0, last = 0;
    let inView = true, colors = {};
    // The generator: the current beat's shape, its length in ticks and the tick reached within it.
    let beat = { key: "unknown", shape: SHAPES.flat, len: 50, amp: 0, tick: 0 }, nextKind = null;

    const readColors = () => {
      const css = getComputedStyle(root);
      for (const [k, r] of Object.entries(RHYTHM)) colors[k] = css.getPropertyValue(r.color).trim() || "#888";
    };

    function startBeat(rnd) {
      const r = RHYTHM[state];
      if (r.flat) { beat = { key: state, shape: SHAPES.flat, len: 50, amp: 0, tick: 0 }; nextKind = null; return; }
      let kind = "normal", len = r.beat + Math.round((rnd() * 2 - 1) * r.jitter);
      if (r.irregular) {
        if (nextKind) { kind = nextKind; len = 125; nextKind = null; } // compensatory pause after an early beat
        else {
          const roll = rnd();
          if (roll < 0.22) { len = 66; nextKind = "pvc"; } // the next beat comes early, just after this T wave
          else if (roll < 0.4) kind = "dropped"; // a P wave with no beat after it
        }
      } else nextKind = null;
      beat = { key: state, shape: SHAPES[kind], len, amp: r.amp, tick: 0 };
    }

    function sample(rnd) {
      // A new state takes over at the next beat, or as soon as the current one is back on the baseline.
      const ended = beat.tick > beat.shape[beat.shape.length - 1][0];
      if (beat.tick >= beat.len || (beat.key !== state && ended)) startBeat(rnd);
      const t = beat.tick++, pts = beat.shape;
      let v = 0;
      for (let i = 1; i < pts.length; i++) {
        if (t <= pts[i][0]) {
          const [t0, v0] = pts[i - 1], [t1, v1] = pts[i];
          v = v0 + (v1 - v0) * ((t - t0) / (t1 - t0 || 1));
          break;
        }
      }
      return [v * beat.amp, beat.key];
    }

    function resize() {
      const cw = Math.round(canvas.clientWidth), ch = Math.round(canvas.clientHeight);
      if (!cw || !ch || (cw === w && ch === ht)) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      w = cw; ht = ch; n = w * 2;
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(ht * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      // A flat baseline in the current state: for a still state that is already the finished picture.
      ys = new Float32Array(n); keys = new Array(n).fill(state);
      head = 0; written = n;
      if (reduced.matches) fillStatic(); else draw();
    }

    function draw() {
      if (!n) return;
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = 1;
      ctx.clearRect(0, 0, w, ht);
      const base = ht * 0.66, scale = ht * 0.55, hi = Math.floor(head) % n;
      const y = (i) => base - ys[i] * scale;
      // The whole trace at full strength, one path per state, then the fade applied as one mask.
      // While the sweep runs, the gap ahead of it is left out here (the mask alone would let the old
      // trace bleed into the newest pixel); a settling trace draws it and the mask fades it in.
      const paths = {};
      let prev = -1; // the last sample added to a path
      for (let i = 0; i < n; i++) {
        if (settle === 0 && (hi - i + n) % n > n - GAP) { prev = -1; continue; }
        const key = keys[i];
        const p = paths[key] || (paths[key] = new Path2D());
        if (RHYTHM[key].dotted) { if (i % 8 === 0) p.rect(i / 2 - 0.75, y(i) - 0.75, 1.5, 1.5); }
        else if (prev === i - 1 && prev >= 0) {
          if (keys[prev] !== key) p.moveTo(prev / 2, y(prev)); // join the run before it
          p.lineTo(i / 2, y(i));
        } else p.moveTo(i / 2, y(i));
        prev = i;
      }
      ctx.lineWidth = 1.6; ctx.lineJoin = "round"; ctx.lineCap = "round";
      for (const [key, p] of Object.entries(paths)) {
        ctx.globalAlpha = RHYTHM[key].alpha;
        ctx.strokeStyle = ctx.fillStyle = colors[key];
        if (RHYTHM[key].dotted) ctx.fill(p); else ctx.stroke(p);
      }
      // Strength by age: 1 at the sweep, fading towards the oldest sample, blank in the gap just ahead.
      // Settling evens the tail out and closes the gap.
      const alphaAt = (i) => {
        const age = (hi - i + n) % n;
        const fade = 1 - 0.85 * Math.pow(age / n, 1.2);
        return (fade + (0.9 - fade) * settle) * (age > n - GAP ? settle : 1);
      };
      const stops = new Set([hi, (hi + 1) % n, (hi + GAP - 1) % n, (hi + GAP) % n, n - 1]);
      for (let i = 0; i < n; i += 8) stops.add(i);
      const mask = ctx.createLinearGradient(0, 0, w, 0);
      for (const i of [...stops].sort((a, b) => a - b)) mask.addColorStop(i / n, `rgba(0,0,0,${alphaAt(i).toFixed(3)})`);
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "destination-in";
      ctx.fillStyle = mask;
      ctx.fillRect(0, 0, w, ht);
      ctx.globalCompositeOperation = "source-over";
      const dot = 1 - settle; // the bright point at the sweep fades out as the trace settles
      if (dot > 0.01) {
        const r = RHYTHM[keys[hi]];
        ctx.fillStyle = colors[keys[hi]];
        ctx.globalAlpha = 0.2 * dot * r.alpha;
        ctx.beginPath(); ctx.arc(hi / 2, y(hi), 4, 0, Math.PI * 2); ctx.fill();
        ctx.globalAlpha = dot * r.alpha;
        ctx.beginPath(); ctx.arc(hi / 2, y(hi), 1.8, 0, Math.PI * 2); ctx.fill();
      }
      ctx.globalAlpha = 1;
    }

    // Reduced motion: the same rhythm drawn once, at an even strength, with no sweep. A fixed sequence
    // instead of Math.random, so the still picture of an irregular rhythm always shows both oddities.
    function fillStatic() {
      const seq = [0.5, 0.3, 0.5, 0.1]; // a skipped beat, then an early one
      let k = 0;
      const rnd = () => (k < seq.length ? seq[k++] : 0.5);
      beat = { key: state, shape: SHAPES.flat, len: 0, amp: 0, tick: 0 };
      nextKind = null;
      for (let i = 0; i < n; i++) [ys[i], keys[i]] = sample(rnd);
      head = n - 1; settle = 1; written = n;
      wrap.classList.add("is-still");
      draw();
    }

    // Still states (flatline, idle) stop the loop once a full sweep has redrawn the trace and it has settled.
    const still = () => RHYTHM[state].flat;
    const done = () => still() && written >= n && settle >= 1;
    const canRun = () => !document.hidden && inView && !reduced.matches && n > 0;

    function frame(now) {
      raf = 0;
      const dt = Math.max(0, Math.min(0.1, (now - last) / 1000)); // a frame time can precede the last read
      last = now;
      const target = still() && written >= n - GAP ? 1 : 0;
      settle = target ? Math.min(1, settle + dt / 0.6) : Math.max(0, settle - dt / 0.3);
      if (!(target && written >= n)) {
        const to = head + dt * RATE;
        for (let s = Math.floor(head) + 1; s <= Math.floor(to); s++) {
          const i = s % n;
          [ys[i], keys[i]] = sample(Math.random);
          if (keys[i] === state) written++;
        }
        head = to % n;
      }
      draw();
      if (done()) { wrap.classList.add("is-still"); return; }
      schedule();
    }

    function schedule() {
      if (raf || !canRun() || done()) return;
      last = performance.now();
      raf = requestAnimationFrame(frame);
    }
    function stop() { if (raf) cancelAnimationFrame(raf); raf = 0; }

    readColors();
    resize();
    new ResizeObserver(resize).observe(canvas);
    new IntersectionObserver((entries) => {
      inView = entries.some((e) => e.isIntersecting);
      if (inView) schedule(); else stop();
    }).observe(canvas);
    document.addEventListener("visibilitychange", () => (document.hidden ? stop() : schedule()));
    reduced.addEventListener("change", () => { if (reduced.matches) { stop(); fillStatic(); } else schedule(); });
    const recolor = () => { readColors(); if (!raf) draw(); };
    new MutationObserver(recolor).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    systemDark.addEventListener("change", recolor);

    return {
      set(next) {
        if (!RHYTHM[next]) next = "unknown";
        if (next === state) return;
        state = next;
        wrap.dataset.state = next;
        written = 0;
        wrap.classList.remove("is-still");
        if (reduced.matches) fillStatic(); else schedule();
      },
    };
  }
  const trace = createTrace($("trace"));

  function setBanner(state, text) {
    trace.set(state);
    const banner = $("banner");
    // A live region: rewrite it only when something changed, or a screen reader repeats it every 15 s.
    if (banner.dataset.state === state && banner.textContent === text) return;
    banner.dataset.state = state;
    banner.replaceChildren(icon(state), h("span", "", text));
  }

  // ---- processes (administrator view) -------------------------------------------
  const MIB = 1048576;
  const mib = (b) => (b == null ? NA : b === 0 ? "0" : b >= 1024 * MIB ? `${(b / (1024 * MIB)).toFixed(2)} GiB`
    : b >= 10 * MIB ? `${Math.round(b / MIB)} MiB` : `${(b / MIB).toFixed(1)} MiB`);
  const cpuText = (p) => (p == null ? "\u2026" : `${p.toFixed(1)}%`);
  const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const openGroups = new Set();
  let sortBy = "memory", procData = null;

  // One small line per group: 24 h of memory from zero to its own peak, broken where nothing was recorded.
  function spark(points) {
    const known = (points || []).filter((v) => v != null);
    if (known.length < 2) return null;
    const W = 96, H = 20, top = Math.max(...known), step = W / (points.length - 1);
    let d = "", pen = false;
    points.forEach((v, i) => {
      if (v == null) { pen = false; return; }
      d += `${pen ? "L" : "M"}${(i * step).toFixed(1)} ${(H - 1 - (v / top) * (H - 2)).toFixed(1)}`;
      if (!pen && points[i + 1] == null) d += "h.01"; // a lone reading is a dot
      pen = true;
    });
    const svg = document.createElementNS(SVG, "svg");
    const text = `Last 24 h: ${mib(Math.min(...known))} to ${mib(top)}`;
    for (const [k, v] of Object.entries({ viewBox: `0 0 ${W} ${H}`, class: "spark", role: "img", "aria-label": text })) {
      svg.setAttribute(k, v);
    }
    const title = document.createElementNS(SVG, "title"), path = document.createElementNS(SVG, "path");
    title.textContent = text;
    path.setAttribute("d", d);
    svg.append(title, path);
    return svg;
  }

  function procRow(item, total, first) {
    const tr = h("tr", item.processes ? "proc-group" : "proc");
    const running = item.running_s == null ? "" : duration(item.running_s);
    const share = item.memory != null && total ? `${(100 * item.memory / total).toFixed(1)}%` : NA;
    const name = h("th", "", null, { scope: "row" });
    name.append(first);
    // Shown on narrow screens only, where these columns are hidden.
    name.append(h("span", "proc-more num", [`${share} of RAM`, `swap ${mib(item.swap)}`,
      count(item.threads, "thread"), running].filter(Boolean).join(" \u00b7 ")));
    const line = h("td", "wide");
    const drawn = item.processes && spark(item.history);
    if (drawn) line.append(drawn);
    tr.append(name, h("td", "num", `${mib(item.memory)}${item.pss ? "" : " RSS"}`), h("td", "num wide", share),
      h("td", "num wide", mib(item.swap)), h("td", "num", cpuText(item.cpu)), h("td", "num wide", item.threads),
      h("td", "num wide", running), line);
    return tr;
  }

  function renderProcesses() {
    const { groups, host, cores, cpu_window_s: span } = procData;
    const total = host && host.total;
    const sum = (rows, key) => rows.reduce((acc, r) => (r[key] == null ? acc : (acc || 0) + r[key]), null);
    const order = (a, b) => (b[sortBy] ?? -1) - (a[sortBy] ?? -1) || b.memory - a.memory;
    const rows = groups.map((g) => ({
      ...g, processes: [...g.processes].sort(order), pss: g.processes.every((p) => p.pss),
      memory: sum(g.processes, "memory"), swap: sum(g.processes, "swap"),
      cpu: sum(g.processes, "cpu"), threads: sum(g.processes, "threads"),
    })).sort(order);

    const focused = document.activeElement && document.activeElement.dataset.key;
    const table = h("table", "proc-table");
    const head = h("tr");
    const column = (label, key, cls) => {
      const th = h("th", cls || "", key ? null : label, { scope: "col" });
      if (key) {
        const button = h("button", "sort", label, { type: "button", "data-key": `sort-${key}` });
        button.addEventListener("click", () => { sortBy = key; renderProcesses(); });
        if (sortBy === key) th.setAttribute("aria-sort", "descending");
        th.append(button);
      }
      head.append(th);
    };
    column("Process"); column("Memory", "memory"); column("Share", null, "wide"); column("Swap", null, "wide");
    column("CPU", "cpu"); column("Threads", null, "wide"); column("Running", null, "wide");
    column("Memory, 24 h", null, "wide");
    const thead = h("thead");
    thead.append(head);
    const body = h("tbody");
    for (const g of rows) {
      const open = openGroups.has(g.id);
      const toggle = h("button", "proc-toggle", null,
        { type: "button", "aria-expanded": String(open), "data-key": `group-${g.id}` });
      toggle.append(h("span", "", g.name), h("span", "proc-count num", `${g.processes.length} process${g.processes.length === 1 ? "" : "es"}`));
      toggle.addEventListener("click", () => {
        if (open) openGroups.delete(g.id); else openGroups.add(g.id);
        renderProcesses();
      });
      body.append(procRow(g, total, toggle));
      if (open) for (const p of g.processes) body.append(procRow(p, total, h("span", "proc-name", p.name, { title: `pid ${p.pid}` })));
    }
    table.append(thead, body);
    $("procs").replaceChildren(table);
    const again = focused && [...table.querySelectorAll("button")].find((b) => b.dataset.key === focused);
    if (again) again.focus({ preventScroll: true }); // the table is rebuilt every 15 s

    $("procs-host").textContent = !host ? "" : [`${mib(host.available)} of ${mib(host.total)} memory available`,
      host.swap_total ? `swap ${mib(host.swap_used)} of ${mib(host.swap_total)} used` : ""].filter(Boolean).join(", ");
    const everyPss = rows.every((g) => g.pss);
    $("procs-note").textContent = [
      everyPss ? "Memory is PSS: shared pages are split between the processes using them, so rows add up."
        : "Memory is PSS where readable. RSS counts shared pages in every process, so those sums are too high.",
      `CPU: 100% is one core${cores ? ` of ${cores}` : ""}${span ? `, average of the last ${span < 90 ? `${span} s` : duration(span)}` : ", measuring"}.`,
      "The system's own processes are not readable and not listed.",
    ].join(" ");
  }

  async function refreshProcesses() {
    if (!$("procs")) return;
    try {
      const res = await fetch("api/admin/processes", { headers: { Accept: "application/json" } });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      procData = await res.json();
      renderProcesses();
      $("procs").classList.remove("is-old");
    } catch (_) {
      if (!procData) $("procs").replaceChildren(h("p", "empty", "Cannot read the processes. Retrying."));
      $("procs").classList.add("is-old");
    }
  }

  let lastGood = null;
  async function refresh() {
    try {
      const res = await fetch(document.body.dataset.api || "api/status", { headers: { Accept: "application/json" } });
      if (res.status === 401) { location.assign("admin/login"); return; }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      document.body.classList.remove("stale");
      setBanner(...bannerFor(data));
      renderHost(data.host || {});
      renderServices(data.services || [], data.generated_at);
      const every = data.check_interval_s ? ` every ${Math.round(data.check_interval_s)} s` : "";
      $("svc-note").textContent = `Checked${every}. A failed check is retried once before it counts.`;
      lastGood = data.generated_at;
      $("updated").textContent = `Updated ${ago(data.generated_at)}`;
    } catch (_) {
      document.body.classList.add("stale");
      setBanner("unknown", "Cannot reach the status server");
      $("updated").textContent = lastGood
        ? `Showing data from ${when(lastGood)}. Retrying every ${REFRESH_MS / 1000} s.`
        : `Retrying every ${REFRESH_MS / 1000} s.`;
    }
  }
  const refreshAll = () => { if (!document.hidden) { refresh(); refreshProcesses(); } };
  refresh();
  refreshProcesses();
  setInterval(refreshAll, REFRESH_MS);
  document.addEventListener("visibilitychange", refreshAll);
})();
