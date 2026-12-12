/* Wires the screen together: thread, composer, sheets, and the team-only run-through console. */
(function () {
  const D = window.BRAIN_DATA, R = window.Render, API = window.BrainAPI;
  const $ = (s) => document.querySelector(s);
  const store = {
    get: (k, d) => { try { const v = localStorage.getItem("brain." + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set: (k, v) => { try { localStorage.setItem("brain." + k, JSON.stringify(v)); } catch (e) {} },
  };

  const params = new URLSearchParams(location.search);
  /* Running from the repo (npm run dev on localhost): talk to the local FastAPI by default. */
  const LOCAL = /^(localhost|127\.0\.0\.1)$/.test(location.hostname);
  const state = {
    mode: params.get("mode") || (params.get("api") ? "live" : store.get("mode", LOCAL ? "live" : "mock")),
    endpoint: params.get("api") || store.get("endpoint", LOCAL ? "http://localhost:8000/ask" : ""),
    role: store.get("role", "owner"),
    busy: null,              // { ctrl, el, timer }
    run: store.get("run", {}), // qid -> { ms, status, grade: "ok"|"no"|null, at }
    convo: [],               // this chat's exchanges: { q, a, interrupted } (a is null if the brain gave no answer)
  };
  if (params.has("team") || window.matchMedia("(min-width: 1181px)").matches) document.body.classList.add("team");

  const thread = $("#thread"), input = $("#askInput"), sendBtn = $("#sendBtn"), form = $("#askForm");
  const testByText = Object.fromEntries(D.TEST_QUESTIONS.map((q) => [q.text.toLowerCase(), q]));

  /* ---------- thread ---------- */
  function showWelcome() {
    state.convo = [];
    thread.innerHTML = R.welcome("");
    thread.scrollTop = 0;
    $(".bar").classList.remove("scrolled");
  }

  /* Each question and its answer live in one .turn. The newest turn is at least as tall
     as the viewport, so the question pins to the top and the answer reads down from it. */
  function sizeLastTurn() {
    thread.querySelectorAll(".turn").forEach((t) => (t.style.minHeight = ""));
    const last = thread.querySelector(".turn:last-child");
    if (last) last.style.minHeight = thread.clientHeight - 24 + "px";
  }
  function pin(turn) {
    sizeLastTurn();
    requestAnimationFrame(() => thread.scrollTo({ top: Math.max(0, turn.offsetTop - 10), behavior: "smooth" }));
  }
  window.addEventListener("resize", sizeLastTurn);

  /* Earlier messages sent with each live question, so follow-ups and corrections
     ("sorry, I meant burritos", "what about last month?") make sense. Only the brain's
     own answer text goes back: errors and replies this screen made up are sent as a
     question with no answer. A question the owner stopped, or replaced by sending a new
     message, goes back marked interrupted, so the brain reads the next message as a
     correction of it. The backend keeps only the last few as well. */
  const HISTORY_EXCHANGES = 3;
  function chatHistory() {
    return state.convo.slice(-HISTORY_EXCHANGES).flatMap((x) =>
      [Object.assign({ role: "user", content: x.q }, x.interrupted ? { interrupted: true } : {})]
        .concat(x.a ? [{ role: "assistant", content: x.a }] : []));
  }
  function remember(q, res) {
    const fromBrain = !res.local && res.status !== "error" && typeof res.answer === "string" && res.answer.trim();
    state.convo.push({ q, a: fromBrain ? res.answer : null });
  }

  function el(html) {
    const t = document.createElement("template");
    t.innerHTML = html.trim();
    return t.content.firstElementChild;
  }

  async function ask(text, opts) {
    text = (text || "").trim();
    if (!text) return;
    opts = opts || {};
    if (state.busy) cancel(true, "replaced");
    closeSheet();

    const welcome = thread.querySelector(".welcome");
    if (welcome) welcome.remove();

    const turn = document.createElement("div");
    turn.className = "turn";
    turn.appendChild(el(R.question(text)));
    const steps = API.stepsFor(text, state.mode);
    const loadEl = el(R.loading(steps));
    turn.appendChild(loadEl);
    thread.appendChild(turn);
    pin(turn);

    let i = 0;
    const stepEl = loadEl.querySelector(".step");
    const timer = setInterval(() => {
      i = Math.min(i + 1, steps.length - 1);
      if (stepEl.textContent !== steps[i]) { stepEl.textContent = steps[i]; stepEl.style.animation = "none"; void stepEl.offsetWidth; stepEl.style.animation = ""; }
    }, 650);

    const ctrl = new AbortController();
    state.busy = { ctrl, turn, timer, loadEl, text };
    setComposerBusy(true);

    const test = opts.qid ? D.TEST_QUESTIONS.find((q) => q.id === opts.qid) : testByText[text.toLowerCase()];
    if (test) markRunning(test.id);

    try {
      const res = await API.ask(text, { mode: state.mode, endpoint: state.endpoint, role: state.role, simulate: opts.simulate, history: chatHistory(), signal: ctrl.signal });
      clearInterval(timer);
      remember(text, res);
      state.busy = null;
      setComposerBusy(false);
      loadEl.replaceWith(el(R.answer(res, text)));
      if (test) recordRun(test.id, res);
    } catch (e) {
      clearInterval(timer);
    }
  }

  /* Stops the question that is loading.
       how = "stopped"  (stop button, Esc, Enter on an empty box): keep the question with a "Stopped" note
       how = "replaced" (a new message sent while loading): same, and the note says the new one is being answered
       how = "discard"  (New chat): remove it, since the whole thread is cleared anyway
     A kept question stays in the chat history marked interrupted, so the next message can lean on it. */
  function cancel(silent, how) {
    if (!state.busy) return;
    how = how || "stopped";
    const { ctrl, turn, timer, loadEl, text } = state.busy;
    clearInterval(timer);
    ctrl.abort();
    state.busy = null;
    setComposerBusy(false);
    if (how === "discard") {
      turn.remove();
    } else {
      loadEl.replaceWith(el(R.stopped(how === "replaced")));
      state.convo.push({ q: text, a: null, interrupted: true });
    }
    renderTests();
    if (!thread.querySelector(".turn")) showWelcome(); else sizeLastTurn();
    if (!silent) input.focus();
  }

  function setComposerBusy(b) {
    sendBtn.classList.toggle("stop", b);
    sendBtn.setAttribute("aria-label", b ? "Stop" : "Send");
    sendBtn.innerHTML = b
      ? '<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><rect x="6.5" y="6.5" width="7" height="7" rx="1.5" fill="currentColor" stroke="none"/></svg>'
      : '<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 15.5v-11M5.5 9L10 4.5 14.5 9"/></svg>';
    sendBtn.disabled = !b && !input.value.trim();
  }
  /* The send button doubles as stop while loading; once the owner starts typing it
     turns back into send so the new question goes out in one press. */
  function paintSend() {
    if (!state.busy) { sendBtn.disabled = !input.value.trim(); return; }
    const typed = !!input.value.trim();
    sendBtn.classList.toggle("stop", !typed);
    sendBtn.setAttribute("aria-label", typed ? "Send" : "Stop");
    sendBtn.innerHTML = typed
      ? '<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 15.5v-11M5.5 9L10 4.5 14.5 9"/></svg>'
      : '<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><rect x="6.5" y="6.5" width="7" height="7" rx="1.5" fill="currentColor" stroke="none"/></svg>';
    sendBtn.disabled = false;
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const v = input.value;
    /* While an answer is loading: Enter with new text replaces the pending question
       (ask() cancels it first). Enter on an empty box, or the stop button, just cancels. */
    if (state.busy && !v.trim()) return cancel();
    input.value = "";
    sendBtn.disabled = true;
    ask(v);
  });
  input.addEventListener("input", paintSend);

  thread.addEventListener("scroll", () => $(".bar").classList.toggle("scrolled", thread.scrollTop > 4), { passive: true });

  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-ask]");
    if (a) return ask(a.dataset.ask, { qid: a.dataset.qid });
    const r = e.target.closest("[data-retry]");
    if (r) { const t = r.closest(".turn"); if (t) t.remove(); return ask(r.dataset.retry); }
    if (e.target.closest("[data-cancel]")) return cancel();
  });

  $("#newChat").addEventListener("click", () => { cancel(true, "discard"); showWelcome(); input.focus(); });

  /* ---------- sheet ---------- */
  const sheet = $("#sheet"), scrim = $("#scrim");
  let lastFocus = null, closeTimer = null;
  function openSheet(title, html) {
    clearTimeout(closeTimer);
    lastFocus = document.activeElement;
    $("#sheetTitle").textContent = title;
    $("#sheetBody").innerHTML = html;
    sheet.hidden = false; scrim.hidden = false;
    sheet.classList.remove("closing"); scrim.classList.remove("closing");
    $("#sheetClose").focus();
  }
  function closeSheet() {
    if (sheet.hidden) return;
    sheet.classList.add("closing"); scrim.classList.add("closing");
    closeTimer = setTimeout(() => { sheet.hidden = true; scrim.hidden = true; }, 200);
    if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
  }
  $("#suggestBtn").addEventListener("click", () => openSheet("Ask the brain", R.suggestionsSheet()));
  $("#coverageBtn").addEventListener("click", () => openSheet("What the brain knows", R.coverageSheet()));
  $("#sheetClose").addEventListener("click", closeSheet);
  scrim.addEventListener("click", closeSheet);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { if (!sheet.hidden) closeSheet(); else if (state.busy) cancel(); else $("#console").classList.remove("open"); }
    if (e.key === "/" && document.activeElement !== input && !e.metaKey && !e.ctrlKey && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); input.focus(); }
  });

  /* ---------- run-through console ---------- */
  function segment(el, value, onChange) {
    const btns = el.querySelectorAll("button");
    const paint = (v) => btns.forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === v)));
    paint(value);
    btns.forEach((b) => b.addEventListener("click", () => { paint(b.dataset.v); onChange(b.dataset.v); }));
  }

  function paintMode() {
    $("#endpointRow").hidden = state.mode !== "live";
    const live = state.mode === "live";
    $("#modeNote").innerHTML = live
      ? "Posts <code>{ question, restaurant_id, role, history }</code> to the LLM team's FastAPI. Responses are normalized, so the screen works with the draft format."
      : "Sample data mirroring memory/sample_data/demo.json. Same response shape as /ask, so nothing changes when we switch.";
    $(".live-dot").classList.toggle("live", live);
    $("#coverageLabel").textContent = live ? "Live /ask" : "Sample data";
  }

  segment($("#modeSeg"), state.mode, (v) => { state.mode = v; store.set("mode", v); paintMode(); if (v === "live" && !state.endpoint) $("#endpoint").focus(); });
  segment($("#roleSeg"), state.role, (v) => { state.role = v; store.set("role", v); toast(v === "owner" ? "Signed in as owner" : "Signed in as manager. Owner-only answers are hidden."); });
  $("#endpoint").value = state.endpoint;
  $("#endpoint").addEventListener("change", (e) => { state.endpoint = e.target.value.trim(); store.set("endpoint", state.endpoint); toast(state.endpoint ? "Endpoint saved" : "Endpoint cleared"); });
  paintMode();

  function markRunning(id) {
    const li = document.querySelector(`.tests li[data-id="${id}"]`);
    if (li) { li.classList.add("running"); li.querySelector("small").textContent = "Asking…"; }
  }
  function recordRun(id, res) {
    const prev = state.run[id] || {};
    state.run[id] = { ms: res.ms, status: res.status === "ok" ? "answered" : (res.code || res.status).toLowerCase().replace(/_/g, " "), grade: prev.grade || null, at: Date.now(), answer: res.answer };
    store.set("run", state.run);
    renderTests();
  }

  const fmtMs = (ms) => (ms / 1000).toFixed(1) + "s";
  function renderTests() {
    $("#tests").innerHTML = D.TEST_QUESTIONS.map((q, i) => {
      const r = state.run[q.id];
      const sub = (r ? `${r.status} · ${fmtMs(r.ms)}` : "Not asked yet") + (q.expect ? ` · expect: ${q.expect}` : "");
      const g = r && r.grade;
      return `
        <li data-id="${q.id}" class="${g ? "graded-" + g : ""}">
          <span class="t-n">${String(i + 1).padStart(2, "0")}</span>
          <button class="t-q" type="button" data-ask="${R.esc(q.text)}" data-qid="${q.id}">${R.esc(q.text)}<small>${R.esc(sub)}</small></button>
          <span class="t-g">
            <button type="button" class="${g === "ok" ? "on ok" : ""}" data-grade="ok" ${r ? "" : "disabled"} aria-label="Mark correct" title="Correct">${R.ICON.check}</button>
            <button type="button" class="${g === "no" ? "on no" : ""}" data-grade="no" ${r ? "" : "disabled"} aria-label="Mark wrong" title="Wrong or made up">${R.ICON.x}</button>
          </span>
        </li>`;
    }).join("");
    const vals = Object.values(state.run);
    const ok = vals.filter((v) => v.grade === "ok").length;
    const no = vals.filter((v) => v.grade === "no").length;
    const n = D.TEST_QUESTIONS.length;
    $("#tally").innerHTML = ok >= 7 ? `<span class="pass">${ok} of ${n} correct · passes</span>` : `<b>${ok}</b> correct · ${no} wrong · need 7`;
    $(".meter-c").style.width = (ok / n) * 100 + "%";
    $(".meter-w").style.width = (no / n) * 100 + "%";
  }
  $("#tests").addEventListener("click", (e) => {
    const b = e.target.closest("[data-grade]");
    if (!b || b.disabled) return;
    const id = b.closest("li").dataset.id;
    const r = state.run[id]; if (!r) return;
    r.grade = r.grade === b.dataset.grade ? null : b.dataset.grade;
    store.set("run", state.run);
    renderTests();
  });

  const STATE_LABELS = {
    NOT_COLLECTED: "Data we don't collect yet",
    OUT_OF_COVERAGE: "Date outside loaded data",
    NO_DATA: "Nothing happened that day",
    NOT_ALLOWED: "Role can't see this",
    TIMEOUT: "Slow query, with retry",
    UNKNOWN: "No data, never guesses",
  };
  $("#states").innerHTML = D.EDGE_QUESTIONS.map((q) => `<li><button type="button" data-edge="${q.id}"><span>${STATE_LABELS[q.code]}</span><span class="code">${q.code}</span></button></li>`).join("");
  $("#states").addEventListener("click", (e) => {
    const b = e.target.closest("[data-edge]"); if (!b) return;
    const q = D.EDGE_QUESTIONS.find((x) => x.id === b.dataset.edge);
    if (q.role === "manager" && state.role !== "manager") {
      const before = state.role;
      state.role = "manager";
      ask(q.text).then(() => { state.role = before; });
      return;
    }
    if (state.mode === "live" && !q.simulate) toast("Edge cases use sample data. Switch to Sample data to preview them.");
    const prevMode = state.mode;
    state.mode = "mock";
    ask(q.text, { simulate: q.simulate }).then(() => { state.mode = prevMode; });
  });

  $("#resetRun").addEventListener("click", () => { state.run = {}; store.set("run", state.run); renderTests(); toast("Run cleared"); });
  $("#copyRun").addEventListener("click", async () => {
    const lines = [`Restaurant Brain run-through, ${new Date().toLocaleString()}`, `Backend: ${state.mode === "live" ? state.endpoint || "live (no endpoint set)" : "sample data"}`, ""];
    let ok = 0;
    D.TEST_QUESTIONS.forEach((q, i) => {
      const r = state.run[q.id];
      if (r && r.grade === "ok") ok++;
      lines.push(`${i + 1}. ${q.text}`);
      if (q.expect) lines.push(`   expected: ${q.expect}`);
      lines.push(r ? `   ${r.grade === "ok" ? "PASS" : r.grade === "no" ? "FAIL" : "ungraded"} · ${r.status} · ${fmtMs(r.ms)} · "${r.answer}"` : "   not asked");
    });
    lines.push("", `${ok}/10 correct (${ok >= 7 ? "passes" : "needs 7"})`);
    try { await navigator.clipboard.writeText(lines.join("\n")); toast("Results copied"); }
    catch (e) { toast("Couldn't copy. Clipboard is blocked here."); }
  });

  $("#consoleOpen").addEventListener("click", () => $("#console").classList.add("open"));
  $("#teamBtn").addEventListener("click", () => $("#console").classList.add("open"));
  $("#consoleClose").addEventListener("click", () => $("#console").classList.remove("open"));

  let tt;
  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(tt);
    tt = setTimeout(() => t.classList.remove("show"), 2200);
  }

  renderTests();
  showWelcome();
  window.__brain = { ask, state };
})();
