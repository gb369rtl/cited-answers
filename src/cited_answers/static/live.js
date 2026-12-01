// cited-answers, live: the page's own script (no third-party code).
// The visitor's Anthropic API key is kept in this tab's sessionStorage only, never in localStorage or a cookie, and
// is sent only in the X-Anthropic-Key header of this page's own requests to this server, never in a URL.
// The visitor's own PDFs, by the name the server gives them, in this tab's memory only (never in storage).
const livePdfs = new Map();

// Shared by every live page: the key from this tab, the page's request headers, and reading a streamed answer.
const caKey = () => window.sessionStorage.getItem("cited-answers:key") || "";

function caEl(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

function caHeaders(extra) {
  const h = Object.assign({"X-Requested-With": "cited-answers"}, extra || {});
  if (!("X-Anthropic-Key" in h) && caKey()) h["X-Anthropic-Key"] = caKey();
  return h;
}

async function caPostJSON(url, body, extra) {
  try {
    const r = await fetch(url, {method: "POST", headers: caHeaders(extra), body, credentials: "same-origin"});
    let data = {};
    try { data = await r.json(); } catch (_) { /* not JSON */ }
    return r.ok ? Object.assign({ok: true}, data) : {ok: false, error: data.error || `The server answered ${r.status}. Try again in a minute.`};
  } catch (_) {
    return {ok: false, error: "Could not reach this server. Check your connection and try again."};
  }
}

// POST, then read the server-sent events the server streams back: {stage}, {spend}, then {done} or {error}.
async function caStream(url, body, extra, on) {
  let r;
  try {
    r = await fetch(url, {method: "POST", headers: caHeaders(extra), body, credentials: "same-origin"});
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
  const pdfs = livePdfs;
  const safeName = (n) => n.split(/[\\/]/).pop().replace(/ /g, "-");

  const key = caKey, el = caEl, headers = caHeaders, postJSON = caPostJSON, stream = caStream;
  const mode = () => ($("#docspanel") || {dataset: {mode: "samples"}}).dataset.mode;
  const modelName = () => model.options[model.selectedIndex].text.replace(" (default)", "");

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
    if (!files.length) { say("Choose one or more files first.", "notice refused"); return; }
    for (const f of files) if (/\.pdf$/i.test(f.name)) pdfs.set(safeName(f.name), f);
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

// On every live page (answers and draft checks): a quote's "on the PDF" link opens its page, drawn here.
(() => {
  "use strict";
  const pdfs = livePdfs;

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  // ---- a quote on its page of the original PDF ----
  // The server keeps only the text it extracted from a PDF. The page is drawn here, by PDF.js (static/pdfquote.js),
  // from the visitor's own copy of the file, held in this tab's memory and never sent again. After a reload the tab no
  // longer holds it, so the visitor is asked to choose it again; its SHA-256 must match the uploaded file's.

  async function sha16(buf) {
    const d = new Uint8Array(await crypto.subtle.digest("SHA-256", buf));
    return Array.from(d, (b) => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
  }

  let dialog = null;
  function pdfDialog() {
    if (dialog) return dialog;
    dialog = el("dialog", "pdfdialog");
    dialog.setAttribute("aria-labelledby", "pdftitle");
    const bar = el("div", "bar"), title = el("h2", "", ""), close = el("button", "quiet", "Close");
    title.id = "pdftitle";
    close.type = "button";
    close.addEventListener("click", () => dialog.close());
    bar.append(title, close);
    const body = el("div", "pdfbody");
    dialog.append(bar, body);
    document.body.append(dialog);
    return dialog;
  }

  async function openPdf(d) {
    const dlg = pdfDialog();
    const title = dlg.querySelector("#pdftitle"), body = dlg.querySelector(".pdfbody");
    title.textContent = `${d.doc}, page ${d.first}${d.last !== d.first ? `-${d.last}` : ""}`;
    const quote = el("blockquote", "clip");
    quote.append(el("p", "", d.text));
    body.replaceChildren(quote);
    if (!dlg.open) dlg.showModal();
    const fail = (msg) => body.append(el("p", "notice refused", msg));
    const show = async (file) => {
      const buf = await file.arrayBuffer();
      if (d.hash && (await sha16(buf.slice(0))) !== d.hash) {
        pdfs.delete(d.doc);
        fail(`That is not the file that was uploaded as ${d.doc}: its contents differ. Choose the same file.`);
        return ask();
      }
      const view = el("div", "pdfquote");
      body.replaceChildren(quote, view);
      try {
        const mod = await import("/static/pdfquote.js");
        await mod.showQuote(view, {data: buf}, {first: +d.first, last: +d.last, text: d.text});
      } catch (_) {
        fail("This PDF could not be drawn in the browser. The quote's place in the extracted text is one link away.");
      }
    };
    const ask = () => {
      const form = el("form", "again"), input = el("input");
      const label = el("label", "", `This tab no longer holds ${d.doc} (the page was reloaded since it was uploaded). ` +
        "Choose the same file to see the page: it is read here, in your browser, and not uploaded again.");
      input.type = "file";
      input.accept = ".pdf";
      input.id = "pdfagain";
      label.htmlFor = "pdfagain";
      form.append(label, input);
      body.append(form);
      input.addEventListener("change", () => {
        if (!input.files.length) return;
        pdfs.set(d.doc, input.files[0]);
        show(input.files[0]);
      });
    };
    const file = pdfs.get(d.doc);
    if (file) await show(file);
    else ask();
  }

  document.addEventListener("click", (ev) => {
    const a = ev.target.closest("a.pdflink");
    if (!a || !window.crypto || !crypto.subtle) return;  // without them, the link opens the text reader
    ev.preventDefault();
    openPdf(a.dataset);
  });

})();

// The questionnaire page: the file's questions and the estimate first, then each row as it is answered, then the
// spreadsheet, made into a download here from what the server sent (the server keeps nothing).
(() => {
  "use strict";
  const form = document.querySelector("#qform");
  if (!form) return;
  const file = form.querySelector("#qfile"), model = form.querySelector("#qmodel"), cap = form.querySelector("#qcap");
  const status = form.querySelector("#qestimate"), button = form.querySelector("#qrun");
  const out = document.querySelector("#qprogress");
  const tab = window.sessionStorage;
  const saved = tab.getItem("cited-answers:model");
  let preview = null, busy = false;
  if (saved && model.querySelector(`option[value="${CSS.escape(saved)}"]`)) model.value = saved;

  const money = (x) => (x < 0.01 ? `$${x.toFixed(4)}` : `$${x.toFixed(2)}`);
  function showPreview() {
    if (!preview) return;
    const est = preview.estimate[model.value];
    const name = model.options[model.selectedIndex].text.replace(" (default)", "");
    const blank = preview.skipped_blank ? ` (${preview.skipped_blank} blank rows skipped)` : "";
    const head = `${preview.questions} question${preview.questions === 1 ? "" : "s"} from the column ` +
      `“${preview.column}”${blank}. `;
    status.textContent = head + (caKey()
      ? `With your key and ${name}: about ${money(est.typical_usd)}, at most ${money(est.most_usd)}, ` +
        "including Claude Haiku 5.5 checking each sentence. The run stops before it could pass your cap."
      : "No key is set in this tab: the no-model stand-in will answer them, for nothing, labelled as such. " +
        "Add your key on the home page for Claude.");
  }

  file.addEventListener("change", async () => {
    preview = null;
    button.disabled = true;
    if (!file.files.length) return;
    status.textContent = "Reading the questions…";
    const fd = new FormData();
    fd.append("file", file.files[0], file.files[0].name);
    const r = await caPostJSON("/api/questionnaire/preview", fd);
    if (!r.ok) { status.textContent = r.error; return; }
    preview = r;
    showPreview();
    button.disabled = false;
  });
  model.addEventListener("change", showPreview);

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (busy || !preview || !file.files.length) return;
    busy = true;
    button.disabled = true;
    out.replaceChildren();
    const steps = caEl("ol", "steps"), spent = caEl("p", "hint spent"), bar = caEl("progress", "embed");
    bar.max = preview.questions;
    bar.value = 0;
    out.append(caEl("h2", "near", "Answering"), bar, spent, steps);
    const fd = new FormData();
    fd.append("file", file.files[0], file.files[0].name);
    fd.append("model", model.value);
    fd.append("cap", cap.value);
    fd.append("documents", form.dataset.documents || "samples");
    await caStream("/api/questionnaire", fd, {}, {
      stage: (text, e) => {
        steps.append(caEl("li", "", text));
        if (e.progress) bar.value = e.progress[0];
      },
      spend: (s) => { spent.textContent = `Spent so far on your key: ${s.text}.`; },
      done: (e) => {
        const sm = e.summary;
        out.querySelector("h2").textContent = "Done";
        const stopped = sm.not_answered ? `, ${sm.not_answered} not answered (stopped)` : "";
        out.append(caEl("p", "notice", `${sm.answered} answered, ${sm.not_covered} not covered by the documents${stopped}; ` +
          `${sm.quotes} quotes, each found in its passage` + (e.standin ? ". Answered by the no-model stand-in." : ".")));
        const links = caEl("p", "downloads");
        for (const f of e.files) {
          const bytes = Uint8Array.from(atob(f.data), (c) => c.charCodeAt(0));
          const a = caEl("a", "door", `Download ${f.name}`);
          a.href = URL.createObjectURL(new Blob([bytes], {type: f.type}));
          a.download = f.name;
          links.append(a, " ");
        }
        out.append(links);
        if (e.spend) spent.textContent = `Spent on your key: ${e.spend.text}.`;
      },
      error: (e) => {
        out.querySelector("h2").textContent = e.stopped ? "Stopped" : "Not answered";
        out.append(caEl("p", "notice refused", e.error));
      },
    });
    busy = false;
    button.disabled = false;
  });
})();
