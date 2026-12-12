/*
  The only file that talks to the backend.

  ask(question, opts) -> Promise<Response>
    opts.mode     "mock" | "live"
    opts.endpoint full URL of the LLM team's /ask (live mode)
    opts.role     "owner" | "manager"
    opts.simulate "timeout" to force the TIMEOUT state
    opts.history  earlier messages, oldest first: [{ role: "user" | "assistant", content }]
                  (live mode), so follow-ups like "what about last month?" make sense

  Live mode posts { question, restaurant_id, role, history } and normalizes whatever comes back
  into the shape the screen renders, so the UI never has to change when the backend
  format is finalized. Unknown fields are ignored, missing ones fall back safely.
*/
window.BrainAPI = (function () {
  const D = window.BRAIN_DATA;
  const ORDERED = D.ROUTES.filter((r) => r.edge).concat(D.ROUTES.filter((r) => !r.edge));
  const TIMEOUT_MS = 8000;

  const wait = (ms, signal) =>
    new Promise((res, rej) => {
      const t = setTimeout(res, ms);
      if (signal) signal.addEventListener("abort", () => { clearTimeout(t); rej(new DOMException("aborted", "AbortError")); });
    });

  function route(question) {
    return ORDERED.find((r) => r.match.test(question)) || null;
  }

  /* What the loading state says while we wait. Mock knows the function up front;
     live mode shows a generic step. */
  function stepsFor(question, mode) {
    if (mode === "live") return ["Reading your question", "Checking your data"];
    const r = route(question);
    return ["Reading your question"].concat(r ? r.steps : ["Checking your data"]);
  }

  async function mockAsk(question, opts) {
    const r = route(question);
    await wait(900 + Math.random() * 700, opts.signal);

    if (opts.simulate === "timeout") {
      await wait(600, opts.signal);
      return { status: "error", code: "TIMEOUT", answer: "I couldn't get that right now.", detail: "Your data took too long to load. Nothing is wrong with it.", fn: r && r.fn, group: r && r.group, meta: null };
    }
    if (!r) {
      return {
        status: "no_data", code: "UNKNOWN", fn: null, group: "coverage",
        answer: "I don't have the data to answer that yet.",
        detail: "I won't guess. Someone from the support team will follow up to confirm.",
        meta: { period: "No matching data", source: "None", as_of: "Nov 16" },
        followups: ["What do you know about my restaurant?"],
      };
    }
    if (r.ownerOnly && opts.role !== "owner") {
      return { status: "error", code: "NOT_ALLOWED", fn: r.fn, group: r.group, answer: "That information isn't available to you.", detail: "Staff hours and overtime are visible to the owner only.", meta: null };
    }
    return Object.assign({ fn: r.fn, group: r.group }, r.respond());
  }

  function normalizeLive(raw) {
    const status = ["ok", "no_data", "error"].includes(raw && raw.status) ? raw.status : "ok";
    const src = raw && raw.source;
    const meta = raw && raw.meta
      ? raw.meta
      : typeof src === "string"
        ? { period: "", source: src, as_of: "" }
        : src || null;
    let view = raw && raw.view;
    let data = raw && raw.data;
    if (!view && Array.isArray(data) && data.length && typeof data[0] === "object") view = "table";
    const out = {
      status,
      code: raw && (raw.code || raw.error_code) || (status === "error" ? "ERROR" : null),
      answer: (raw && (raw.answer || raw.text)) || "No answer came back.",
      detail: raw && raw.detail,
      fn: raw && raw.fn,
      group: raw && raw.group,
      view, data,
      columns: raw && raw.columns,
      meta,
      followups: raw && raw.followups,
      local: !(raw && (raw.answer || raw.text)), // "No answer came back." is ours, not the brain's
    };
    /* The current FastAPI returns { answer, used_placeholder }. Flag placeholder answers
       so nobody grades a no-API-key test reply as a real answer. */
    if (raw && raw.used_placeholder) {
      out.meta = Object.assign({ period: "", source: "", as_of: "" }, out.meta || {}, { stale: "Placeholder answer: the backend has no Claude API key or no data for this restaurant." });
    }
    return out;
  }

  async function liveAsk(question, opts) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
    if (opts.signal) opts.signal.addEventListener("abort", () => ctrl.abort());
    try {
      const res = await fetch(opts.endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, restaurant_id: D.RESTAURANT.id, role: opts.role, history: opts.history || [] }),
        signal: ctrl.signal,
      });
      if (!res.ok) return { status: "error", code: "HTTP_" + res.status, answer: "I couldn't get that right now.", detail: "The brain returned an error (" + res.status + ").", meta: null, local: true };
      return normalizeLive(await res.json());
    } catch (e) {
      if (opts.signal && opts.signal.aborted) throw e;
      if (e.name === "AbortError") return { status: "error", code: "TIMEOUT", answer: "I couldn't get that right now.", detail: "The brain took too long to answer.", meta: null, local: true };
      return { status: "error", code: "OFFLINE", answer: "I can't reach the brain.", detail: "Check the /ask address or your connection.", meta: null, local: true };
    } finally {
      clearTimeout(timer);
    }
  }

  async function ask(question, opts) {
    opts = opts || {};
    const started = performance.now();
    const res = opts.mode === "live" && opts.endpoint ? await liveAsk(question, opts) : await mockAsk(question, opts);
    res.ms = Math.round(performance.now() - started);
    return res;
  }

  return { ask, stepsFor };
})();
