// cited-answers: a checked quote shown on its page of the original PDF, rendered in the browser with PDF.js
// (vendored in static/pdfjs, served by this app). The server found the quote in the text it extracted with pypdf;
// PDF.js extracts the page's text again, so the two can differ in spaces and line breaks. The quote is placed with the
// same rule as the server's check: exactly after normalising quotes, dashes, hyphenation and spaces, then ignoring
// spaces, then by its first and last words. How it was placed is said under the page, and if it cannot be placed the
// page is shown with that said plainly. Nothing is sent anywhere: the PDF comes from this app or the visitor's own copy.
import * as pdfjs from "./pdfjs/pdf.min.mjs";

pdfjs.GlobalWorkerOptions.workerSrc = new URL("./pdfjs/pdf.worker.min.mjs", import.meta.url).href;
const FONTS = new URL("./pdfjs/standard_fonts/", import.meta.url).href;
const FOLD = {"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"',
  "–": "-", "—": "-", "−": "-", " ": " ", "­": ""};

// The text normalised as quotes.py does, with, for each character kept, the index it came from.
export function normalise(text) {
  const out = [], where = [];
  for (let i = 0; i < text.length; i++) {
    const raw = text[i];
    if (raw === "-" && text[i + 1] === "\n" && out.length && /\p{L}/u.test(out[out.length - 1])) {
      i += 1;
      while (text[i + 1] === " " || text[i + 1] === "\t") i += 1;
      continue;  // a word hyphenated across a line
    }
    for (const ch of (FOLD[raw] ?? raw).normalize("NFKC")) {
      if (/\s/.test(ch)) {
        if (out.length && out[out.length - 1] !== " ") { out.push(" "); where.push(i); }
      } else {
        out.push(ch.toLowerCase());
        where.push(i);
      }
    }
  }
  while (out.length && out[out.length - 1] === " ") { out.pop(); where.pop(); }
  return {text: out.join(""), where};
}

function withoutSpaces(n) {
  const out = [], where = [];
  for (let i = 0; i < n.text.length; i++) if (n.text[i] !== " ") { out.push(n.text[i]); where.push(n.where[i]); }
  return {text: out.join(""), where};
}

// Where `needle` is in `hay` (indices in hay), and how it was found; null if it cannot be placed.
export function place(needle, hay) {
  const nn = normalise(needle), nh = normalise(hay);
  const trimmed = nn.text.replace(/^[ ."']+|[ ."']+$/g, "");
  if (!trimmed) return null;
  let j = nh.text.indexOf(trimmed);
  if (j >= 0) return {start: nh.where[j], end: nh.where[j + trimmed.length - 1] + 1, how: "exact"};
  const sn = withoutSpaces({text: trimmed, where: []}), sh = withoutSpaces(nh);
  j = sh.text.indexOf(sn.text);
  if (j >= 0) return {start: sh.where[j], end: sh.where[j + sn.text.length - 1] + 1, how: "ignoring spaces"};
  const k = Math.min(24, Math.floor(sn.text.length / 3));
  if (k >= 8) {
    const head = sn.text.slice(0, k), tail = sn.text.slice(-k);
    let a = sh.text.indexOf(head);
    while (a >= 0) {
      const b = sh.text.indexOf(tail, a + k);
      if (b >= 0 && b + k - a <= sn.text.length * 1.5) {
        return {start: sh.where[a], end: sh.where[b + k - 1] + 1, how: "by its first and last words"};
      }
      a = sh.text.indexOf(head, a + 1);
    }
  }
  return null;
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

// Render pages `first`..`last` of the PDF into `target` and mark `text` (the document's words at the quote, as the
// server extracted them) on them. `source` is {url} or {data: ArrayBuffer}. Returns {how, pages}.
export async function showQuote(target, source, {first, last, text}) {
  target.replaceChildren();
  const status = el("p", "hint pdfstatus", "Rendering the page…");
  status.setAttribute("role", "status");
  target.append(status);
  const task = pdfjs.getDocument({...(source.url ? {url: source.url} : {data: source.data}), standardFontDataUrl: FONTS,
    useWasm: false, isEvalSupported: false, enableXfa: false});
  const pdf = await task.promise;
  first = Math.max(1, Math.min(first || 1, pdf.numPages));
  last = Math.max(first, Math.min(last || first, pdf.numPages, first + 2));
  const width = Math.min(target.clientWidth || 800, 900);
  const pages = [];
  let hay = "";
  const owner = [];  // for each character of hay: [page index, item index, character in the item] or null
  for (let n = first; n <= last; n++) {
    const page = await pdf.getPage(n);
    const viewport = page.getViewport({scale: width / page.getViewport({scale: 1}).width});
    const box = el("div", "pdfpage");
    box.dataset.page = String(n);
    const canvas = el("canvas");
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    canvas.style.width = `${Math.floor(viewport.width)}px`;
    canvas.style.height = `${Math.floor(viewport.height)}px`;
    canvas.setAttribute("aria-label", `Page ${n} of the PDF`);
    box.append(canvas);  // the marks are placed over the canvas, so nothing else goes in this box
    target.append(el("p", "pdfpageno", `Page ${n}`), box);
    await page.render({canvas, canvasContext: canvas.getContext("2d"), viewport,
      transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null}).promise;
    const content = await page.getTextContent();
    const p = pages.length;
    pages.push({box, viewport, items: content.items});
    content.items.forEach((item, k) => {
      for (let c = 0; c < item.str.length; c++) { hay += item.str[c]; owner.push([p, k, c]); }
      if (item.hasEOL) { hay += "\n"; owner.push(null); }
    });
    hay += "\n\n";
    owner.push(null, null);
  }
  const found = place(text, hay);
  if (!found) {
    status.textContent = "The quote was checked in the text extracted from this PDF, but PDF.js reads this page's text " +
      "differently, so it could not be marked here. The page it is on is shown.";
    return {how: null, pages: pages.length};
  }
  // Each run of characters on one text item becomes one mark.
  const runs = new Map();
  for (let i = found.start; i < found.end; i++) {
    const o = owner[i];
    if (!o) continue;
    const key = `${o[0]}:${o[1]}`;
    const r = runs.get(key) || {p: o[0], k: o[1], c0: o[2], c1: o[2] + 1};
    r.c0 = Math.min(r.c0, o[2]);
    r.c1 = Math.max(r.c1, o[2] + 1);
    runs.set(key, r);
  }
  let firstMark = null;
  for (const r of runs.values()) {
    const {box, viewport, items} = pages[r.p];
    const item = items[r.k];
    const tx = pdfjs.Util.transform(viewport.transform, item.transform);
    const h = Math.hypot(tx[2], tx[3]);
    const w = item.width * viewport.scale;
    const len = Math.max(item.str.length, 1);
    const mark = el("span", "pdfmark");
    mark.style.left = `${tx[4] + (w * r.c0) / len}px`;
    mark.style.top = `${tx[5] - h * 0.95}px`;
    mark.style.width = `${Math.max((w * (r.c1 - r.c0)) / len, 2)}px`;
    mark.style.height = `${h * 1.2}px`;
    box.append(mark);
    firstMark = firstMark || mark;
  }
  const how = {"exact": "found in PDF.js's text of the page after normalising quotes, dashes and spaces",
    "ignoring spaces": "found in PDF.js's text of the page once spaces are ignored",
    "by its first and last words": "placed by its first and last words: PDF.js reads this page's text a little differently"}[found.how];
  status.textContent = `The checked quote is marked on the page (${how}).`;
  if (firstMark) firstMark.scrollIntoView({block: "center"});
  return {how: found.how, pages: pages.length};
}

// A page of its own (the app's /documents/<name>/pdf): render what its #pdfquote element names.
const own = document.querySelector("#pdfquote[data-src]");
if (own) {
  showQuote(own, {url: own.dataset.src}, {first: +own.dataset.first, last: +own.dataset.last, text: own.dataset.text})
    .catch(() => { own.replaceChildren(el("p", "notice refused", "This PDF could not be shown in the browser. The quote's place in its extracted text is linked above.")); });
}
