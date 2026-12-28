// The whole page. Text from papers and models is only ever set as text; maths arrives as MathML the app itself rebuilt.
const main = document.getElementById("main"), toastBox = document.getElementById("toast");
const LEVEL = { big: "Big picture", deep: "Deep maths" };
let timer = 0, state = null, paper = null, chosen = 0;

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "safe") e.innerHTML = v;           // only for markup built by mathnotes.py
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat(9)) if (c !== null && c !== undefined && c !== false) e.append(c);
  return e;
}
const starred = t => String(t || "").split(/\*([^*]+)\*/).map((p, i) => i % 2 ? el("b", {}, p) : p);
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const count = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const when = iso => { const d = new Date(iso); return (d.toDateString() === new Date().toDateString() ? "today" : "tomorrow") + " at " + d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); };

function toast(t) { toastBox.textContent = t; toastBox.className = "on"; clearTimeout(toast.t); toast.t = setTimeout(() => toastBox.className = "", 3200); }

async function api(path, body) {
  let r;
  try {
    r = await fetch("/api/" + path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-Paperlamp": "1" }, body: JSON.stringify(body) });
  } catch { throw new Error("Paperlamp isn't running. Start it again in the terminal with ./paperlamp"); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `Something went wrong (${r.status}).`);
  return d;
}

// ---------------------------------------------------------------- home
function stepper(name, hint, id, value) {
  const out = el("output", { id, "aria-live": "polite" }, String(value));
  const move = d => { out.textContent = Math.max(0, Math.min(5, +out.textContent + d)); };
  return el("div", { class: "opt", role: "group", "aria-label": name }, el("span", {}, name),
    el("div", { class: "step" }, el("button", { type: "button", "aria-label": `Fewer ${name} videos`, onclick: () => move(-1) }, "−"), out,
      el("button", { type: "button", "aria-label": `More ${name} videos`, onclick: () => move(1) }, "+")), el("small", {}, hint));
}

function status(p) {
  const n = `${p.done} of ${count(p.total, "video")}`;
  switch (p.state) {
    case "done": return [count(p.done, "video"), `${p.minutes} min` + (p.done < p.total ? `, ${p.total - p.done} left out` : "")];
    case "queued": return ["Waiting its turn", p.total ? n : ""];
    case "working": return ["Working", p.total ? `${n} ready` : p.note];
    case "out_of_use": return ["Waiting for free use", p.again ? `carries on ${when(p.again)}` : ""];
    case "paused": return ["Paused", p.total ? `${n} ready` : ""];
    default: return ["Needs a look", p.error.slice(0, 90)];
  }
}

const row = p => { const [a, b] = status(p); return el("a", { class: "row", href: "#/p/" + p.key },
  p.poster ? el("img", { class: "thumb", src: `/media/${p.key}/${p.poster}/poster.jpg`, alt: "", loading: "lazy" }) : el("span", { class: "thumb" }),
  el("div", {}, el("h3", {}, p.title), el("p", {}, p.sample ? "A sample. Its scenes were written by Claude, not by Gemini." : p.authors.slice(0, 3).join(", ") + (p.authors.length > 3 ? ` and ${p.authors.length - 3} more` : ""))),
  el("div", { class: "state" }, el("b", {}, a), b)); };

async function home(first = true) {
  state = await api("state");
  showFree();
  if (!first && document.getElementById("shelf")) { document.getElementById("shelf").replaceWith(shelf()); return again(home); }
  const wrong = el("p", { class: "wrong", role: "alert" }), input = el("input", { id: "link", type: "text", inputmode: "url", autocomplete: "off", spellcheck: "false", placeholder: "arxiv.org/abs/1706.03762", "aria-labelledby": "ask" });
  const go = el("button", { class: "go" }, "Make the videos");
  const voice = el("select", { id: "voice" }, el("option", { value: "auto" }, "Best one ready"), state.voices.filter(v => v.ready).map(v => el("option", { value: v.id, selected: v.id === state.voice }, v.name)));
  const form = el("form", { class: "ask", onsubmit: async e => {
    e.preventDefault(); wrong.textContent = "";
    if (!input.value.trim()) { wrong.textContent = "Paste a link first."; return input.focus(); }
    go.disabled = true;
    try {
      const r = await api("papers", { link: input.value, big: +big.querySelector("output").textContent, deep: +deep.querySelector("output").textContent, voice: voice.value });
      if (!r.fresh) toast("You already have this paper.");
      location.hash = "#/p/" + r.key;
    } catch (x) { wrong.textContent = x.message; go.disabled = false; }
  } }, el("h1", { id: "ask" }, "Paste an arXiv link"), el("div", { class: "line" }, input, go), wrong);
  const big = stepper("Big picture", "The idea, how it works, what they found", "nbig", state.big);
  const deep = stepper("Deep maths", "Definitions, equations and proofs, line by line", "ndeep", state.deep);
  form.append(el("div", { class: "opts" }, big, deep, el("label", { class: "opt" }, el("span", {}, "Voice"), voice)));
  main.replaceChildren(form, state.need_key ? el("div", { class: "keybox" },
    el("p", {}, "To make videos from a new paper, add your free Google key. In a terminal, run ", el("code", {}, "./paperlamp key")),
    el("p", {}, "The sample below plays without it.")) : "", shelf());
  document.title = "Paperlamp"; paper = null;
  again(home);
}

function shelf() {
  const s = el("div", { id: "shelf" });
  if (state.papers.length) s.append(el("section", { class: "shelf" }, el("h2", {}, "Your papers"), state.papers.map(row)));
  if (state.samples.length) s.append(el("section", { class: "shelf" }, el("h2", {}, state.papers.length ? "Sample" : "Watch a sample first"), state.samples.map(row)));
  return s;
}

function showFree() {
  const f = document.getElementById("free");
  if (state.provider !== "gemini" || state.need_key) return f.textContent = "";
  f.textContent = `${count(state.used, "free Google request")} used today` + (state.spent.length ? `, ${count(state.spent.length, "model")} used up until ${when(state.reset)}` : "");
}

// ---------------------------------------------------------------- one paper
const WORD = { waiting: "Waiting", writing: "Writing the scene", speaking: "Recording the voice", drawing: "Drawing", skipped: "Left out" };

async function show(key, first = true) {
  const p = await api("papers/" + key);
  const sameVideo = paper && paper.key === key && !first && video(p, chosen)?.state === video(paper, chosen)?.state;
  paper = p;
  if (first || !video(p, chosen)) chosen = (p.videos.find(v => v.state === "done") || p.videos[0] || {}).n || 0;
  if (!first && video(p, chosen)?.state !== "done" && !document.querySelector("video")) chosen = (p.videos.find(v => v.state === "done") || video(p, chosen) || {}).n || 0;
  document.title = (p.title || "New paper") + " · Paperlamp";
  const head = el("div", { class: "head", id: "head" }, el("h1", {}, p.title || "Reading a new paper"),
    p.url ? el("p", {}, p.authors.slice(0, 8).join(", ") + (p.authors.length > 8 ? ` and ${p.authors.length - 8} more` : "") + `, ${(p.published || "").slice(0, 4)}. `,
      el("a", { href: p.url, target: "_blank", rel: "noreferrer" }, `Open arXiv ${p.id}${p.version}`)) : "");
  if (first || !document.getElementById("desk")) {
    main.replaceChildren(el("a", { class: "back", href: "#/" }, "← All papers"), head, strip(p), el("div", { class: "desk", id: "desk" }, el("div", { id: "stage" }), el("nav", { class: "list", id: "list", "aria-label": "Videos" })), ending(p));
    stage(); 
  } else {
    document.getElementById("head").replaceWith(head);
    document.getElementById("strip").replaceWith(strip(p));
    document.getElementById("end").replaceWith(ending(p));
    if (!sameVideo) stage();
    else if (video(p, chosen)?.state !== "done") stage();
  }
  list();
  if (["working", "queued", "out_of_use"].includes(p.state)) again(() => show(key, false), p.state === "out_of_use" ? 20000 : 1500);
}
const video = (p, n) => p.videos.find(v => v.n === n);

function strip(p) {
  const act = (what, label, cls = "plain") => el("button", { class: cls, onclick: async () => { try { await api(`papers/${p.key}/${what}`, {}); } catch (e) { toast(e.message); } show(p.key, false); } }, label);
  const lost = p.videos.filter(v => v.state === "skipped").length;
  let body = null, bad = false;
  if (p.sample) body = [el("p", {}, "This is a sample. Claude wrote its scenes by hand from the paper, so it shows what the drawings and checks look like, not how well Gemini writes.", el("small", {}, "The paper is under the CC BY 4.0 licence. Its authors haven't reviewed these videos."))];
  else if (p.state === "queued" || p.state === "working") body = [el("p", {}, p.note || "Working", el("small", {}, "You can leave this page. Finished videos are kept, even if you close the app.")), act("pause", "Pause")];
  else if (p.state === "out_of_use") body = [el("p", {}, `Today's free requests are used up. It carries on by itself ${p.again ? when(p.again) : "tomorrow"}, if the app is open.`, el("small", {}, "Finished videos are kept, and nothing is asked twice.")), act("again", "Try now")];
  else if (p.state === "paused") body = [el("p", {}, p.note), act("again", "Carry on")];
  else if (p.state === "error") { bad = true; body = [el("p", {}, p.error), act("again", "Try again")]; }
  else if (lost) body = [el("p", {}, `${count(lost, "video")} didn't pass the checks, so ${lost === 1 ? "it was" : "they were"} left out.`), act("again", lost === 1 ? "Try that one again" : "Try them again")];
  return el("div", { id: "strip", class: body ? "said" + (bad ? " bad" : "") : "", hidden: !body }, body || "");
}

function list() {
  const nav = document.getElementById("list"), focus = document.activeElement?.dataset?.n;
  const parts = Object.entries(LEVEL).map(([lv, name]) => {
    const vs = paper.videos.filter(v => v.level === lv);
    return vs.length ? [el("h2", {}, name), el("ol", {}, vs.map(v => el("li", {}, el("button", { class: "pick " + v.state, "data-n": v.n, "aria-current": v.n === chosen ? "true" : null,
      onclick: () => { chosen = v.n; stage(true); list(); } }, el("span", { class: "n" }, String(v.n)),
      el("span", {}, el("b", {}, v.title), el("small", {}, v.state === "done" ? clock(v.seconds) : v.state === "writing" && v.note ? v.note : WORD[v.state]),
        v.state === "drawing" ? el("span", { class: "bar" }, bar(v.progress)) : "")))))] : "";
  });
  nav.replaceChildren(...parts.flat(2).filter(Boolean));
  if (focus) nav.querySelector(`[data-n="${focus}"]`)?.focus();
}
function bar(f) { const i = el("i"); i.style.transform = `scaleX(${f || 0})`; return i; }

function stage(play = false) {
  const box = document.getElementById("stage"), v = video(paper, chosen);
  if (!v) return box.replaceChildren(el("div", { class: "stage" }, el("div", { class: "hold" }, el("b", {}, paper.state === "error" ? "Nothing to watch yet" : "Videos appear here as they are finished"))));
  if (v.state !== "done") return box.replaceChildren(el("div", { class: "stage" }, el("div", { class: "hold" }, el("b", {}, v.state === "skipped" ? "This video was left out" : v.title), el("p", {}, v.state === "skipped" ? v.note : v.goal))));
  const src = `/media/${paper.key}/${v.n}/`;
  const player = el("video", { src: src + "video.mp4", poster: src + "poster.jpg", controls: true, preload: "metadata" });
  const at = t => { player.currentTime = t + 0.05; player.play(); player.scrollIntoView({ block: "nearest", behavior: "smooth" }); };
  const next = paper.videos.find(q => q.n > v.n && q.state === "done");
  box.replaceChildren(
    el("div", { class: "stage" }, player),
    el("div", { class: "under" }, el("div", {}, el("h2", {}, v.title), el("p", {}, v.goal)),
      next ? el("button", { class: "plain", onclick: () => { chosen = next.n; stage(true); list(); } }, "Next video") : "", el("a", { class: "plain", href: src + "video.mp4?save=1" }, "Save video")),
    v.takeaway ? el("p", { class: "keep" }, starred(v.takeaway)) : "",
    maths(v), toCheck(v),
    el("section", { class: "part" }, el("h3", {}, "What is said"), el("div", {}, (v.script || []).map(s => el("button", { class: "chap", onclick: () => at(s.at) }, el("time", {}, clock(s.at)), el("span", {}, s.heading ? el("b", {}, s.heading) : "", s.text))))),
    sources(v), el("p", { class: "none part" }, `Scene by ${v.model === "recorded" ? "a recorded test answer" : v.model || "an AI model"}. Voice: ${{ kokoro: "Kokoro, on this computer", basic: "Flite, on this computer", gemini: "Google" }[v.voice] || v.voice}.`));
  if (play) player.play().catch(() => {});
}

const TAG = { found: "in the paper", checked: "added by the AI, tested with numbers", added: "added by the AI, not checked", unmatched: "not found in the paper", failed: "failed its test" };
function maths(v) {
  if (!v.maths?.length) return "";
  return el("section", { class: "part" }, el("h3", {}, "The maths, written out"), v.maths.map(m => el("div", { class: "sheet" + (m.kind === "symbols" ? " sym" : "") },
    el("h4", { safe: m.title }), el("p", { class: "from" }, m.origin === "illustration" ? "An illustration, not from the paper" : m.links.map((l, i) => [i ? ", " : "", link(l)])),
    m.rows.map(r => el("div", { class: "eqrow" + (r.math ? "" : " words") }, r.math ? el("div", { safe: r.math }) : "", el("div", { class: "why" }, el("span", { safe: r.text }),
      r.status ? el("div", {}, el("span", { class: "tag " + r.status }, TAG[r.status] || r.status)) : ""))))));
}
const link = l => /^https:\/\/arxiv\.org\//.test(l.link || "") ? el("a", { href: l.link, target: "_blank", rel: "noreferrer" }, l.label) : l.label;

function toCheck(v) {
  if (!v.notes?.length) return "";
  return el("section", { class: "part" }, el("h3", {}, "Check these yourself"), el("ul", { class: "notes" }, v.notes.map(n => el("li", {}, n.math ? el("div", { class: "m", safe: n.math }) : "", n.text))));
}

function sources(v) {
  const by = new Map();
  for (const w of v.where || []) { if (!by.has(w.label)) by.set(w.label, { ...w, quotes: new Set() }); if (w.quote) by.get(w.label).quotes.add(w.quote); }
  if (!by.size) return "";
  return el("section", { class: "part" }, el("h3", {}, "Where it comes from"), el("ul", { class: "src" }, [...by.values()].map(w => el("li", {}, link(w), [...w.quotes].map(q => el("q", {}, q))))));
}

function ending(p) {
  if (p.sample) return el("div", { id: "end" });
  let sure = false;
  const b = el("button", { class: "plain risk", onclick: async () => {
    if (!sure) { sure = true; b.textContent = "Remove it and its videos for good?"; setTimeout(() => { sure = false; b.textContent = "Remove this paper"; }, 5000); return; }
    try { await api(`papers/${p.key}/remove`, {}); toast("Removed."); location.hash = "#/"; } catch (e) { toast(e.message); }
  } }, "Remove this paper");
  return el("div", { id: "end", class: "end" }, ["queued", "working"].includes(p.state) ? "" : b);
}

// ---------------------------------------------------------------- moving about
function again(f, ms = 4000) { clearTimeout(timer); timer = setTimeout(() => run(() => f(false)), ms); }
async function run(f) {
  const here = location.hash;
  try { await f(); } catch (e) {
    if (here !== location.hash) return;
    if (!main.children.length) main.append(el("p", { class: "none" }, e.message)); else toast(e.message);
    again(f);
  }
}
function route() {
  clearTimeout(timer); paper = null;
  const m = location.hash.match(/^#\/p\/([\w.-]+)$/);
  main.replaceChildren(); scrollTo(0, 0);
  run(m ? () => show(m[1]) : () => home());
}
addEventListener("hashchange", () => { route(); main.focus({ preventScroll: true }); });
route();
