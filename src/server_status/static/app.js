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
  const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
  const dayClock = new Intl.DateTimeFormat(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" });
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
      if (s.description) info.append(h("p", "svc-desc", s.description));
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

  function setBanner(state, text) {
    const banner = $("banner");
    // A live region: rewrite it only when something changed, or a screen reader repeats it every 15 s.
    if (banner.dataset.state === state && banner.textContent === text) return;
    banner.dataset.state = state;
    banner.replaceChildren(icon(state), h("span", "", text));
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
  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
})();
