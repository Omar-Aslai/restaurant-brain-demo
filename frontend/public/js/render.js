/* Pure rendering. Takes /ask responses, returns DOM strings.
   Formatting rules from the brief: money is shown exactly as returned (two decimals),
   hours arrive as 0-23 in the restaurant's time zone and display as "6 to 7 pm". */
window.Render = (function () {
  const D = window.BRAIN_DATA;

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (n) => "$" + Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const int = (n) => Number(n).toLocaleString("en-US");
  const dec = (n) => Number(n).toLocaleString("en-US", { maximumFractionDigits: 2 });
  const h12 = (h) => (h % 12 === 0 ? 12 : h % 12);
  const ampm = (h) => (h < 12 || h === 24 ? "am" : "pm");
  const hourRange = (h) => {
    const e = h + 1;
    const a = ampm(h), b = ampm(e === 24 ? 23 : e);
    return a === b ? `${h12(h)} to ${h12(e)} ${b}` : `${h12(h)} ${a} to ${h12(e)} ${b}`;
  };
  const shortHour = (h) => `${h12(h)}${h === 12 ? "p" : h < 12 ? "a" : "p"}`;

  const ICON = {
    chev: '<svg class="i" viewBox="0 0 16 16"><path d="M6 4l4 4-4 4"/></svg>',
    arrowR: '<svg class="i i-sm" viewBox="0 0 20 20"><path d="M4.5 10h11M11 5.5l4.5 4.5-4.5 4.5"/></svg>',
    up: '<svg class="i i-xs" viewBox="0 0 12 12"><path d="M6 9.5v-7M3 5.5l3-3 3 3"/></svg>',
    down: '<svg class="i i-xs" viewBox="0 0 12 12"><path d="M6 2.5v7M3 6.5l3 3 3-3"/></svg>',
    db: '<svg class="i" viewBox="0 0 16 16"><ellipse cx="8" cy="4" rx="5" ry="2"/><path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"/></svg>',
    warn: '<svg class="i" viewBox="0 0 16 16"><path d="M8 2.5l6 10.5H2L8 2.5z"/><path d="M8 6.5v3M8 11.3v.2"/></svg>',
    clock: '<svg class="i" viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M10 6v4l2.5 1.5"/></svg>',
    lock: '<svg class="i" viewBox="0 0 20 20"><rect x="4.5" y="9" width="11" height="8" rx="2"/><path d="M7 9V6.5a3 3 0 016 0V9"/></svg>',
    calendar: '<svg class="i" viewBox="0 0 20 20"><rect x="3.5" y="4.5" width="13" height="12" rx="2"/><path d="M3.5 8.5h13M7 3v3M13 3v3"/></svg>',
    plug: '<svg class="i" viewBox="0 0 20 20"><path d="M7 3v4M13 3v4M5 7h10v3a5 5 0 01-10 0V7zM10 15v2.5"/></svg>',
    empty: '<svg class="i" viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M5.2 14.8l9.6-9.6"/></svg>',
    question: '<svg class="i" viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M8 8a2 2 0 113 1.7c-.6.4-1 .8-1 1.5M10 13.6v.2"/></svg>',
    retry: '<svg class="i i-sm" viewBox="0 0 20 20"><path d="M15.5 10a5.5 5.5 0 11-1.6-3.9M15.5 4v3h-3"/></svg>',
    check: '<svg class="i" viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7"/></svg>',
    x: '<svg class="i" viewBox="0 0 16 16"><path d="M4 4l8 8M12 4l-8 8"/></svg>',
    minus: '<svg class="i" viewBox="0 0 16 16"><path d="M4 8h8"/></svg>',
    spark: '<svg viewBox="0 0 24 24"><path d="M12 2.5c.5 4.6 2.4 7.5 7.6 8.6v1.8c-5.2 1.1-7.1 4-7.6 8.6h-1.8c-.5-4.6-2.4-7.5-7.6-8.6v-1.8c5.2-1.1 7.1-4 7.6-8.6H12z"/></svg>',
  };

  const groupOf = (k) => D.GROUPS[k] || D.GROUPS.coverage;

  /* ---------- welcome ---------- */
  function welcome(firstName) {
    const order = ["sales", "menu", "ops", "guests"];
    const by = {};
    D.TEST_QUESTIONS.forEach((q) => (by[q.group] = by[q.group] || []).push(q));
    const hour = new Date().getHours();
    const greet = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
    return `
      <section class="welcome">
        <div class="mark" aria-hidden="true">${ICON.spark}</div>
        <h1 class="hello">${greet}${firstName ? ", " + esc(firstName) : ""}.</h1>
        <p class="hello-sub">Ask anything about your restaurant. Every answer comes from your own data.</p>
        ${order.filter((g) => by[g]).map((g) => `
          <div class="q-group">
            <div class="q-group-label" style="--g:${groupOf(g).color}"><span class="dot"></span>${esc(groupOf(g).label)}</div>
            <ul class="q-list">
              ${by[g].map((q) => `<li><button class="q" type="button" data-ask="${esc(q.text)}" data-qid="${q.id}"><span>${esc(q.text)}</span>${ICON.chev}</button></li>`).join("")}
            </ul>
          </div>`).join("")}
      </section>`;
  }

  function suggestionsSheet() {
    const order = ["sales", "menu", "ops", "guests"];
    const by = {};
    D.TEST_QUESTIONS.forEach((q) => (by[q.group] = by[q.group] || []).push(q));
    by.coverage = [{ id: "cov", text: "What do you know about my restaurant?" }];
    return `<p class="sheet-lead">Tap a question to ask it.</p>` +
      order.concat("coverage").map((g) => `
        <div class="q-group">
          <div class="q-group-label" style="--g:${groupOf(g).color}"><span class="dot"></span>${esc(groupOf(g).label)}</div>
          <ul class="q-list">${by[g].map((q) => `<li><button class="q" type="button" data-ask="${esc(q.text)}" data-qid="${q.id}"><span>${esc(q.text)}</span>${ICON.chev}</button></li>`).join("")}</ul>
        </div>`).join("");
  }

  function coverageSheet() {
    return `<p class="sheet-lead">This is everything the brain can answer from right now. It never fills gaps with guesses.</p>` + coverageList(D.COVERAGE);
  }

  /* ---------- messages ---------- */
  const question = (text) => `<div class="msg msg-q"><div class="bubble">${esc(text)}</div></div>`;

  function loading(steps) {
    return `
      <div class="msg msg-a loading">
        <div class="thinking"><span class="pulse"></span><span class="step">${esc(steps[0])}</span><button class="cancel" type="button" data-cancel>Cancel</button></div>
        <div class="skel" aria-hidden="true"><div class="sk" style="width:72%"></div><div class="sk" style="width:94%"></div><div class="sk" style="width:48%"></div></div>
      </div>`;
  }

  /* What's left of a question the owner stopped. replaced: they sent a new message instead. */
  function stopped(replaced) {
    return `<div class="msg msg-a stopped" data-stopped="${replaced ? "replaced" : "stopped"}">${ICON.minus}<span>${replaced ? "Stopped. Answering your new message instead." : "Stopped."}</span></div>`;
  }

  function provenance(meta) {
    if (!meta) return "";
    const bits = [meta.source, meta.period].filter(Boolean).map(esc);
    if (!bits.length && !meta.as_of && !meta.note) return meta.stale ? `<div class="flag">${ICON.warn}<span>${esc(typeof meta.stale === "string" ? meta.stale : "This data may be out of date.")}</span></div>` : "";
    const asOf = meta.as_of ? `data as of <b>${esc(meta.as_of)}</b>` : "";
    const note = meta.note ? ` · ${esc(meta.note)}` : "";
    return `<div class="prov">${ICON.db}<span>${bits.join(", ")}${asOf ? (bits.length ? " · " : "") + asOf : ""}${note}</span></div>` +
      (meta.stale ? `<div class="flag">${ICON.warn}<span>${esc(typeof meta.stale === "string" ? meta.stale : "This data may be out of date.")}</span></div>` : "");
  }

  function chips(list) {
    if (!list || !list.length) return "";
    return `<div class="chips">${list.map((q) => `<button class="chip" type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join("")}</div>`;
  }

  function head(res) {
    const g = groupOf(res.group);
    return `<div class="ans-head" style="--g:${g.color}"><span class="dot"></span>${esc(g.label)}</div>`;
  }

  function answer(res, q) {
    if (res.status !== "ok") return stateCard(res, q);
    return `
      <div class="msg msg-a" data-fn="${esc(res.fn || "")}">
        ${res.group ? head(res) : ""}
        <p class="ans-text">${esc(res.answer)}</p>
        ${res.detail ? `<p class="ans-detail">${esc(res.detail)}</p>` : ""}
        ${viz(res)}
        ${provenance(res.meta)}
        ${chips(res.followups)}
      </div>`;
  }

  /* One card per error code from the brief. A blank screen is never acceptable. */
  function stateCard(res, q) {
    const map = {
      NO_DATA: { cls: "", ic: ICON.calendar },
      OUT_OF_COVERAGE: { cls: "", ic: ICON.calendar },
      NOT_COLLECTED: { cls: "", ic: ICON.plug },
      NOT_ALLOWED: { cls: "lock", ic: ICON.lock },
      UNKNOWN: { cls: "unknown", ic: ICON.question },
      TIMEOUT: { cls: "err", ic: ICON.clock, retry: true },
      OFFLINE: { cls: "err", ic: ICON.plug, retry: true },
    };
    const m = map[res.code] || (res.status === "error" ? { cls: "err", ic: ICON.warn, retry: true } : { cls: "", ic: ICON.empty });
    let extra = "";
    if (res.code === "OUT_OF_COVERAGE" && res.coverage) {
      extra = `<div class="cov-range"><div class="cov-bar"><span></span><i></i></div><div class="cov-ends"><span>Jan 2025 asked</span><span>${esc(res.coverage.start)} to ${esc(res.coverage.end)} loaded</span></div></div>`;
    }
    if (res.code === "UNKNOWN") {
      extra = `<div class="tag-note">${ICON.check.replace('class="i"', 'class="i i-sm"')}Sent to the support team</div>`;
    }
    return `
      <div class="msg msg-a" data-code="${esc(res.code || "")}">
        ${res.group ? head(res) : ""}
        <div class="state ${m.cls}">
          <div class="state-top">
            <span class="state-ic">${m.ic}</span>
            <div>
              <p class="ans-text">${esc(res.answer)}</p>
              ${res.detail ? `<p class="ans-detail">${esc(res.detail)}</p>` : ""}
            </div>
          </div>
          ${extra}
          ${m.retry ? `<div class="state-actions"><button class="pill primary" type="button" data-retry="${esc(q)}">${ICON.retry}Try again</button></div>` : ""}
        </div>
        ${res.status !== "error" ? provenance(res.meta) : ""}
        ${chips(res.followups)}
      </div>`;
  }

  /* ---------- visualizations ---------- */
  function viz(res) {
    const d = res.data;
    if (!d || !res.view) return "";
    const fn = {
      hours: vHours, compare: vCompare, rank: vRank, fact: vFact, pricechange: vPriceChange,
      week: vWeek, table: vTable, themes: vThemes, split: vSplit, coverage: () => coverageList(d),
    }[res.view];
    if (!fn) return "";
    return `<div class="viz">${fn(d, res)}</div>`;
  }

  function vHours(rows) {
    const max = Math.max(...rows.map((r) => r.orders));
    const top = rows.reduce((a, b) => (b.orders > a.orders ? b : a));
    const total = rows.reduce((s, r) => s + r.orders, 0);
    return `
      <div class="v-cap"><span>Orders by hour</span><span><b>${hourRange(top.hour)}</b></span></div>
      <div class="hours" role="img" aria-label="Orders by hour. Busiest ${hourRange(top.hour)} with ${top.orders} orders.">
        ${rows.map((r, i) => `
          <div class="h-col ${r === top ? "top" : ""}" title="${hourRange(r.hour)}: ${r.orders} orders, ${money(r.net_sales)}">
            <span class="h-track"><span class="h-bar" style="height:${Math.max(3, (r.orders / max) * 100)}%;animation-delay:${i * 22}ms"></span>${r === top ? `<span class="h-val" style="bottom:calc(${(r.orders / max) * 100}% + 4px)">${r.orders}</span>` : ""}</span>
            <span class="h-lbl">${shortHour(r.hour)}</span>
          </div>`).join("")}
      </div>
      <div class="h-foot"><span>Top hour <b class="num">${money(top.net_sales)}</b></span><span>Day <b class="num">${int(total)}</b> orders</span></div>`;
  }

  function vCompare(d) {
    const up = d.change_pct >= 0;
    const max = Math.max(...d.by_day.flatMap((x) => [x.net_sales, x.prev]));
    const ordChg = ((d.current.orders / d.previous.orders - 1) * 100);
    return `
      <div class="cmp-top"><span class="big">${money(d.current.net_sales)}</span><span class="delta ${up ? "up" : "down"}">${up ? ICON.up : ICON.down}${dec(Math.abs(d.change_pct))}%</span></div>
      <div class="cmp-prev">${esc(d.previous.label)}: ${money(d.previous.net_sales)}</div>
      <div class="pairs" role="img" aria-label="Net sales by day, this week against last week">
        ${d.by_day.map((x, i) => `
          <div class="pair" title="${x.day}: ${money(x.net_sales)} vs ${money(x.prev)}">
            <div class="pair-bars"><span class="p" style="height:${(x.prev / max) * 100}%;animation-delay:${i * 30}ms"></span><span class="c" style="height:${(x.net_sales / max) * 100}%;animation-delay:${i * 30 + 15}ms"></span></div>
            <span class="pair-lbl">${x.day}</span>
          </div>`).join("")}
      </div>
      <div class="legend"><span><i style="background:var(--blue)"></i>${esc(d.current.label)}</span><span><i style="background:#E3E5EA"></i>${esc(d.previous.label)}</span></div>
      <dl class="stats">
        <div><dt>Orders</dt><dd>${int(d.current.orders)}<small>${ordChg >= 0 ? "+" : ""}${dec(Math.round(ordChg * 10) / 10)}%</small></dd></div>
        <div><dt>Avg order</dt><dd>${money(d.current.avg_order_value)}</dd></div>
      </dl>`;
  }

  function vRank(rows, res) {
    const max = Math.max(...rows.map((r) => r.qty));
    const color = groupOf(res.group).color;
    return `
      <div class="v-cap"><span>By quantity sold</span><span>vs last period</span></div>
      <ol class="rank" style="--g:${color}">
        ${rows.map((r, i) => `
          <li>
            <span class="rk-n">${i + 1}</span>
            <span class="rk-name">${esc(r.item)}</span>
            <span class="rk-meta"><span class="rk-qty">${int(r.qty)}</span><span class="rk-chg ${r.change_pct >= 0 ? "up" : "down"}">${r.change_pct >= 0 ? "+" : "−"}${Math.abs(r.change_pct)}%</span></span>
            <span class="rk-bar"><span style="width:${(r.qty / max) * 100}%;animation-delay:${i * 50}ms"></span></span>
          </li>`).join("")}
      </ol>`;
  }

  function vFact(d) {
    const v = d.unit === "money" ? money(d.value) : esc(d.value);
    return `<div class="fact"><div class="big">${v}</div><div class="fact-label">${esc(d.label)}</div>${d.sub ? `<div class="fact-sub">${esc(d.sub)}</div>` : ""}</div>`;
  }

  function vPriceChange(d) {
    const pct = ((d.to / d.from - 1) * 100);
    return `
      <div class="fact">
        <div class="pc"><span class="pc-old">${money(d.from)}</span>${ICON.arrowR}<span class="big">${money(d.to)}</span><span class="delta up">${ICON.up}${dec(Math.round(pct * 10) / 10)}%</span></div>
        <div class="fact-label">${esc(d.item)}</div><div class="fact-sub">Changed ${esc(d.date)}</div>
      </div>`;
  }

  function vWeek(rows) {
    return `<ul class="week">${rows.map((r) => `<li class="${r.highlight ? "hl" : ""}"><span>${esc(r.day)}</span><span>${esc(r.hours)}</span></li>`).join("")}</ul>`;
  }

  function vTable(rows, res) {
    const cols = res.columns || Object.keys(rows[0] || {}).map((k) => ({ key: k, label: k.replace(/_/g, " "), num: typeof rows[0][k] === "number" }));
    return `
      <table class="tbl">
        <thead><tr>${cols.map((c) => `<th class="${c.num ? "n" : ""}">${esc(c.label)}</th>`).join("")}</tr></thead>
        <tbody>${rows.slice(0, 20).map((r) => `<tr class="${r.highlight ? "hl" : ""}">${cols.map((c) => `<td class="${c.num ? "n" : ""} ${c.strong ? "s" : ""}">${c.money ? money(r[c.key]) : c.num ? dec(r[c.key]) : esc(r[c.key])}</td>`).join("")}</tr>`).join("")}</tbody>
      </table>`;
  }

  function vThemes(d) {
    const pts = d.rating;
    const lo = 4.0, hi = 4.6, W = 100, H = 40;
    const xy = pts.map((p, i) => [(i / (pts.length - 1)) * W, H - ((p.value - lo) / (hi - lo)) * H]);
    const path = xy.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
    const last = pts[pts.length - 1], first = pts[0];
    return `
      <div class="v-cap"><span>What comes up most</span><span>${int(d.reviews)} reviews</span></div>
      <ul class="themes">${d.themes.map((t) => `<li><div class="th-row"><span>${esc(t.theme)}</span><b>${int(t.mentions)}<small>reviews</small></b></div></li>`).join("")}</ul>
      <div class="rating">
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Rating from ${first.value} in ${first.month} to ${last.value} in ${last.month}">
          <path d="${path}" fill="none" stroke="var(--c-guests)" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round"/>
          ${xy.map((p, i) => `<circle cx="${p[0]}" cy="${p[1]}" r="${i === xy.length - 1 ? 3 : 0}" fill="var(--c-guests)" vector-effect="non-scaling-stroke"/>`).join("")}
        </svg>
        <span class="rating-val">${esc(first.month)} ${dec(first.value)} → <b>${dec(last.value)}</b></span>
      </div>`;
  }

  function vSplit(rows, res) {
    if (res.estimate) {
      return `
        <div class="v-cap"><span>Share of customers</span><span class="badge">Estimate</span></div>
        <ul class="split">${rows.map((r) => `<li><div class="sp-row"><span>${esc(r.option)}</span><b>~${r.share}%</b></div></li>`).join("")}</ul>`;
    }
    return `
      <div class="v-cap"><span>By dining option</span><span>Avg order</span></div>
      <ul class="split">${rows.map((r) => `
        <li class="${r.highlight ? "hl" : ""}">
          <div class="sp-row"><span>${esc(r.option)}</span><b>${money(r.avg_order_value)}</b></div>
          <div class="sp-sub">${int(r.orders)} orders · ${money(r.net_sales)}</div>
        </li>`).join("")}</ul>`;
  }

  function coverageList(rows) {
    return `<ul class="cov">${rows.map((r) => `
      <li class="${!r.ok ? "off" : r.stale ? "stale" : ""}">
        <span class="cov-ic">${!r.ok ? ICON.minus : r.stale ? ICON.warn : ICON.check}</span>
        <div><div class="cov-t">${esc(r.label)}</div><div class="cov-s">${esc(r.range)}${r.stale ? " · may be out of date" : ""}</div></div>
      </li>`).join("")}</ul>`;
  }

  return { welcome, suggestionsSheet, coverageSheet, question, loading, stopped, answer, ICON, esc };
})();
