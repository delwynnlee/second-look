// Second Look: a static viewer for site/data/index.json and feeds.json. No framework, no tracking.
// All text from the data is inserted with textContent, never as HTML.

const KIND = { tool: "Tool", library: "Library", app: "App", game: "Game", toy: "Toy", hardware: "Hardware", dataset: "Dataset", writing: "Writing", other: "Other" };
const FLAG = { oss: "Open source", playable: "Playable", signup: "Sign-up needed", wrapper: "AI wrapper", waitlist: "Waitlist only" };
const PAGE = 30;
const INTRO = {
  unsung: "Good projects from the last 48 hours that few people have voted for, picked by Second Look.",
  playable: "Things you can try in the browser right now, without making an account.",
  browse: "",
};

const $ = (s) => document.querySelector(s);
const state = { tab: "unsung", q: "", kind: "", domain: "", theme: "", sort: "best", flags: new Set(), shown: PAGE };
let rows = [], byId = new Map(), feeds = { unsung: [], playable: [], theme_unsung: {} };
let themeLabel = {}, meta = {};

function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else n.setAttribute(k, v);
  }
  for (const k of kids) if (k) n.append(k);
  return n;
}

const safeUrl = (u) => (typeof u === "string" && /^https?:\/\//i.test(u) ? u : null);
const hnUrl = (id) => `https://news.ycombinator.com/item?id=${id}`;
const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? "" : "s"}`;

function ago(ts, now = Date.now() / 1000) {
  const s = Math.max(0, now - ts);
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 60) return `${Math.round(s / 86400)} days ago`;
  return `${Math.round(s / (86400 * 30))} months ago`;
}

function card(r) {
  const link = safeUrl(r.u) || hnUrl(r.id);
  const tags = el("div", { class: "chips" });
  if (r.ud) tags.append(el("span", { class: "tag unsung", text: "Unsung" }));
  for (const t of r.th) tags.append(el("span", { class: "tag", text: themeLabel[t] || t }));
  for (const f of r.f) if (FLAG[f]) tags.append(el("span", { class: "tag flag", text: FLAG[f] }));
  const links = [el("a", { href: hnUrl(r.id), target: "_blank", rel: "noopener noreferrer", text: "HN thread" })];
  if (safeUrl(r.u)) links.push(el("a", { href: r.u, target: "_blank", rel: "noopener noreferrer", text: "Project" }));
  return el("li", { class: "card" },
    el("div", { class: "top" },
      el("span", { class: "kind", text: KIND[r.k] || r.k }),
      el("span", { class: "gem" }, el("span", { class: "sr", text: "Gem score " }), el("b", { text: String(r.g) }),
        el("span", { "aria-hidden": "true", text: "gem" }), el("span", { class: "sr", text: " out of 100" }))),
    el("h2", {}, el("a", { href: link, target: "_blank", rel: "noopener noreferrer", text: r.t })),
    el("p", { class: "blurb", text: r.b }),
    tags,
    el("div", { class: "meta" },
      el("span", { text: `${plural(r.pt, "point")} · ${plural(r.c, "comment")} · ${ago(r.ts)}` }), ...links));
}

function matches(r) {
  if (state.kind && r.k !== state.kind) return false;
  if (state.domain && !r.d.includes(state.domain)) return false;
  if (state.theme && !r.th.includes(state.theme)) return false;
  if (state.flags.has("oss") && !r.f.includes("oss")) return false;
  if (state.flags.has("playable") && !r.f.includes("playable")) return false;
  if (state.flags.has("nosignup") && r.f.includes("signup")) return false;
  if (state.q) {
    r._h ??= `${r.t} ${r.b} ${r.th.map((t) => themeLabel[t] || t).join(" ")}`.toLowerCase();
    if (!state.q.split(/\s+/).every((w) => r._h.includes(w))) return false;
  }
  return true;
}

function visible() {
  if (state.tab === "unsung") return feeds.unsung.map((id) => byId.get(id)).filter(Boolean);
  if (state.tab === "playable") return feeds.playable.map((id) => byId.get(id)).filter(Boolean);
  const out = rows.filter(matches);
  const unsungFirst = (r) => (state.theme && r.tu.includes(state.theme) ? 0 : 1);
  if (state.sort === "new") out.sort((a, b) => b.ts - a.ts);
  else out.sort((a, b) => unsungFirst(a) - unsungFirst(b) || b.g - a.g || a.pt - b.pt);
  return out;
}

function render() {
  const list = visible();
  const ul = $("#list");
  ul.replaceChildren();
  for (const r of list.slice(0, state.shown)) ul.append(card(r));
  let status = plural(list.length, "post");
  if (state.tab === "browse" && state.theme) {
    const n = list.filter((r) => r.tu.includes(state.theme)).length;
    if (n) status += ` · ${n} unsung in ${themeLabel[state.theme] || state.theme}`;
  }
  $("#status").textContent = list.length ? status : "";
  if (!list.length) {
    ul.append(el("li", { class: "empty", text: state.tab === "browse"
      ? "No posts match. Try removing a filter."
      : "Nothing here yet. This list fills up after the next nightly run." }));
  }
  $("#more").hidden = list.length <= state.shown;
  $("#intro").textContent = INTRO[state.tab];
  $("#filters").hidden = state.tab !== "browse";
  for (const b of document.querySelectorAll("[data-tab]")) b.setAttribute("aria-pressed", String(b.dataset.tab === state.tab));
}

function fill(sel, items, label) {
  const s = $(sel);
  for (const it of items) s.append(el("option", { value: it.id, text: it.label }));
  s.setAttribute("aria-label", label);
}

function wire() {
  for (const b of document.querySelectorAll("[data-tab]"))
    b.addEventListener("click", () => { state.tab = b.dataset.tab; state.shown = PAGE; render(); });
  let t;
  $("#q").addEventListener("input", (e) => {
    clearTimeout(t);
    t = setTimeout(() => { state.q = e.target.value.trim().toLowerCase(); state.shown = PAGE; render(); }, 120);
  });
  for (const k of ["kind", "domain", "theme", "sort"])
    $("#" + k).addEventListener("change", (e) => { state[k] = e.target.value; state.shown = PAGE; render(); });
  for (const c of document.querySelectorAll("[data-flag]"))
    c.addEventListener("click", () => {
      const f = c.dataset.flag;
      state.flags.has(f) ? state.flags.delete(f) : state.flags.add(f);
      c.setAttribute("aria-pressed", String(state.flags.has(f)));
      state.shown = PAGE; render();
    });
  $("#more").addEventListener("click", () => { state.shown += PAGE; render(); });
}

async function load() {
  try {
    const get = async (p) => { const r = await fetch(p); if (!r.ok) throw new Error(`${p}: ${r.status}`); return r.json(); };
    const [index, f] = await Promise.all([get("data/index.json"), get("data/feeds.json")]);
    rows = index.items; feeds = f; meta = index;
    byId = new Map(rows.map((r) => [r.id, r]));
    themeLabel = Object.fromEntries(index.themes.map((t) => [t.id, t.label]));
    const used = (key) => new Set(rows.flatMap((r) => (Array.isArray(r[key]) ? r[key] : [r[key]])));
    const kinds = used("k"), doms = used("d"), themes = used("th");
    fill("#kind", Object.entries(KIND).filter(([k]) => kinds.has(k)).map(([id, label]) => ({ id, label })), "Kind");
    fill("#domain", index.domains.filter((d) => doms.has(d.id)), "Domain");
    fill("#theme", index.themes.filter((t) => themes.has(t.id)), "Theme");
    $("#updated").textContent = `Updated ${ago(Date.parse(index.generated_at) / 1000)}. Showing ${plural(index.count, "post")}` +
      (index.trimmed ? ` out of ${index.total.toLocaleString()}, the best and newest.` : ".");
    wire();
    render();
  } catch (err) {
    $("#intro").textContent = "No data yet. Run the pipeline (python -m pipeline.run) and reload.";
    console.error(err);
  }
}

load();
