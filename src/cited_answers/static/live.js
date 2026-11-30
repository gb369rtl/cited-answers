// cited-answers, live: the page's own script (no third-party code).
// The visitor's Anthropic API key is kept in this tab's sessionStorage only, never in localStorage or a cookie, and
// is sent only in the X-Anthropic-Key header of this page's own requests to this server, never in a URL.
(() => {
  "use strict";
  const KEY = "cited-answers:key", MODEL = "cited-answers:model", CAP = "cited-answers:cap";
  const tab = window.sessionStorage;
  const $ = (sel) => document.querySelector(sel);
  const ask = $("form.ask"), q = $("#q"), run = $("#run");
  const keyForm = $("#keyform"), keyInput = $("#key"), keyStatus = $("#keystatus"), forget = $("#forget");
  const model = $("#model"), cap = $("#cap"), estimate = $("#estimate");
  if (!ask || !run || !keyForm) return;
  const NO_KEY = keyStatus.textContent;
  let busy = false;

  const key = () => tab.getItem(KEY) || "";
  const mode = () => ($("#docspanel") || {dataset: {mode: "samples"}}).dataset.mode;
  const modelName = () => model.options[model.selectedIndex].text.replace(" (default)", "");

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function headers(extra) {
    const h = Object.assign({"X-Requested-With": "cited-answers"}, extra || {});
    if (!("X-Anthropic-Key" in h) && key()) h["X-Anthropic-Key"] = key();
    return h;
  }

  function showEstimate() {
    const o = model.options[model.selectedIndex];
    estimate.textContent = `Estimated cost with your key: about ${o.dataset.typical} a question, at most ${o.dataset.most}, ` +
      "including Claude Haiku 5.5 checking each sentence.";
  }

  function showKey(note) {
    const k = key();
    forget.hidden = !k;
    keyInput.value = "";
    keyInput.placeholder = k ? "Your key is set for this tab" : "sk-ant-...";
    keyStatus.textContent = (note ? note + " " : "") + (k
      ? `${modelName()} answers, on your key, and Claude Haiku 5.5 checks each sentence against its quote.`
      : NO_KEY);
    showEstimate();
  }

  function showLeft(left) {
    const span = $("#left");
    if (span && typeof left === "number") span.textContent = `${left} of ${span.dataset.max} left this hour from your address.`;
  }

  async function postJSON(url, body, extra) {
    try {
      const r = await fetch(url, {method: "POST", headers: headers(extra), body, credentials: "same-origin"});
      let data = {};
      try { data = await r.json(); } catch (_) { /* not JSON */ }
      return r.ok ? Object.assign({ok: true}, data) : {ok: false, error: data.error || `The server answered ${r.status}. Try again in a minute.`};
    } catch (_) {
      return {ok: false, error: "Could not reach this server. Check your connection and try again."};
    }
  }

  // POST, then read the server-sent events the server streams back: {stage}, {spend}, then {done} or {error}.
  async function stream(url, body, extra, on) {
    let r;
    try {
      r = await fetch(url, {method: "POST", headers: headers(extra), body, credentials: "same-origin"});
    } catch (_) {
      on.error({error: "Could not reach this server. Check your connection and try again."});
      return;
    }
    if (!r.ok || !(r.headers.get("content-type") || "").startsWith("text/event-stream")) {
      let data = {};
      try { data = await r.json(); } catch (_) { /* not JSON */ }
      on.error(Object.assign({}, data, {error: data.error || `The server answered ${r.status}. Try again in a minute.`}));
      return;
    }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "", finished = false;
    for (;;) {
      const {value, done} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, i).split("\n").find((l) => l.startsWith("data: "));
        buf = buf.slice(i + 2);
        if (!line) continue;
        const ev = JSON.parse(line.slice(6));
        if (ev.error) { finished = true; on.error(ev); }
        else if (ev.done) { finished = true; on.done(ev); }
        else if (ev.spend) { if (on.spend) on.spend(ev.spend); }
        else if (ev.stage) on.stage(ev.stage, ev);
      }
    }
    if (!finished) on.error({error: "The connection closed before the work was done. Try again."});
  }

  // ---- asking ----

  async function askQuestion(question) {
    if (!question || busy) return;
    busy = true;
    const button = ask.querySelector("button");
    button.disabled = true;
    run.replaceChildren();
    const box = el("div", "item working");
    const steps = el("ol", "steps");
    const spent = el("p", "hint spent");
    box.append(el("h2", "near", "Working on it"), steps, spent);
    run.append(box);
    const step = (text) => steps.append(el("li", "", text));
    await stream("/api/ask", JSON.stringify({question, model: model.value, cap: parseFloat(cap.value), documents: mode()}),
      {"Content-Type": "application/json"}, {
        stage: step,
        spend: (s) => { spent.textContent = `Spent so far on your key: ${s.text}.`; },
        done: (ev) => {
          const done = el("details", "item steps-done");
          done.append(el("summary", "", `How this answer was made (${steps.children.length} steps)`), steps);
          const answer = document.createElement("div");
          answer.innerHTML = ev.html; // built by the server from escaped text
          run.replaceChildren(answer, done);
          if (ev.session_spend) answer.querySelector("p.who").append(` This session so far: ${ev.session_spend.text}.`);
          showLeft(ev.left);
        },
        error: (ev) => {
          box.querySelector("h2").textContent = ev.stopped ? "Stopped" : "Not answered";
          const p = el("p", "notice refused", ev.error);
          box.append(p);
          if (ev.spend) spent.textContent = `Spent on your key: ${ev.spend.text}.`;
          if (ev.ended) {
            const a = el("a", "", "Start again with the sample documents");
            a.href = "/";
            box.append(el("p", "", ""), a);
          }
        },
      });
    button.disabled = false;
    busy = false;
  }

  ask.addEventListener("submit", (ev) => {
    ev.preventDefault();
    askQuestion(q.value.trim());
  });
  document.addEventListener("click", (ev) => {
    const a = ev.target.closest("ul.examples a[data-q]");
    if (!a) return;
    ev.preventDefault();
    q.value = a.dataset.q;
    askQuestion(a.dataset.q);
  });

  // ---- the key ----

  keyForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const k = keyInput.value.trim();
    if (!k) { keyStatus.textContent = key() ? "Your key is already set for this tab." : "Paste your Anthropic API key first."; return; }
    if (!/^sk-ant-[A-Za-z0-9_-]{8,300}$/.test(k)) {
      keyStatus.textContent = "That does not look like an Anthropic API key: they start with sk-ant- and hold no spaces.";
      return;
    }
    keyStatus.textContent = "Checking the key with Anthropic (this costs nothing)…";
    const r = await postJSON("/api/key", null, {"X-Anthropic-Key": k});
    keyInput.value = "";
    if (r.ok) {
      tab.setItem(KEY, k);
      showKey("Anthropic accepted this key.");
    } else {
      keyStatus.textContent = r.error;
    }
  });
  forget.addEventListener("click", () => {
    tab.removeItem(KEY);
    showKey("Your key is forgotten in this tab.");
  });
  model.addEventListener("change", () => { tab.setItem(MODEL, model.value); showKey(); });
  cap.addEventListener("change", () => { tab.setItem(CAP, cap.value); });
  if (tab.getItem(MODEL) && model.querySelector(`option[value="${CSS.escape(tab.getItem(MODEL))}"]`)) model.value = tab.getItem(MODEL);
  if (tab.getItem(CAP)) cap.value = tab.getItem(CAP);
  showKey();

  // ---- documents ----

  function uploadStatus() {
    let s = $("#upstatus");
    if (!s) {
      s = el("div", "upstatus");
      s.id = "upstatus";
      s.setAttribute("role", "status");
      $("#upload").after(s);
    }
    return s;
  }

  document.addEventListener("submit", async (ev) => {
    if (ev.target.id !== "upload") return;
    ev.preventDefault();
    if (busy) return;
    const status = uploadStatus();
    status.replaceChildren();
    const say = (text, cls) => status.append(el("p", cls || "hint", text));
    const files = $("#files").files;
    if (!key()) { say("Uploading needs your key: add it under “Who answers” first.", "notice refused"); keyInput.focus(); return; }
    if (!files.length) { say("Choose one or more files first.", "notice refused"); return; }
    busy = true;
    const button = ev.target.querySelector("button");
    button.disabled = true;
    const fd = new FormData();
    for (const f of files) fd.append("files", f, f.name);
    const bar = el("progress", "embed");
    bar.max = 1;
    bar.value = 0;
    await stream("/api/documents", fd, {}, {
      stage: (text, e) => {
        say(text);
        if (e.progress) {
          if (!bar.isConnected) status.append(bar);
          bar.max = e.progress[1];
          bar.value = e.progress[0];
        }
      },
      done: (e) => {
        const panel = $("#docspanel");
        const wrap = document.createElement("div");
        wrap.innerHTML = e.panel; // built by the server from escaped text
        panel.replaceWith(wrap.firstElementChild);
        model.innerHTML = e.models;
        if (tab.getItem(MODEL)) model.value = tab.getItem(MODEL);
        showEstimate();
        document.querySelectorAll(".samples-only").forEach((n) => { n.hidden = true; });
        const s = uploadStatus();
        if (e.notice) s.append(el("p", "notice", e.notice));
        s.append(el("p", "notice", `Added and indexed: ${e.added.join(", ")}. Questions now search your documents.`));
        if (e.refused.length) s.append(el("p", "notice refused", `Not added: ${e.refused.join("; ")}.`));
        showLeft(e.left);
        q.focus();
      },
      error: (e) => { say(e.error, "notice refused"); },
    });
    const b = $("#upload button");
    if (b) b.disabled = false;
    busy = false;
  });

  document.addEventListener("click", async (ev) => {
    if (!ev.target.closest("#samples")) return;
    const r = await postJSON("/api/documents/samples", null);
    if (r.ok) window.location.assign("/");
    else uploadStatus().append(el("p", "notice refused", r.error));
  });

  const end = $("#end");
  if (end) end.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    await postJSON("/api/session/end", null);
    tab.removeItem(KEY);
    window.location.assign("/");
  });
})();
