// RepoLore UI. Every call goes to the real API, which runs the real agent on the synced repo.
const $ = (id) => document.getElementById(id);
let repos = [];
let selected = null;
let es = null;
let steps = 0;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Minimal, safe markdown: escape first, then code, bold, italic, links, lists, headings, paragraphs.
function md(src) {
  let s = esc(src);
  const blocks = [];
  s = s.replace(/```[^\n]*\n?([\s\S]*?)```/g, (_, c) => { blocks.push(`<pre><code>${c.replace(/\n$/, "")}</code></pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*(?=$|[\s).,;:!?])/g, "$1<em>$2</em>");
  const lines = s.split(/\n/);
  let out = "", list = null;
  const closeList = () => { if (list) { out += `</${list}>`; list = null; } };
  for (const line of lines) {
    const ph = line.trim().match(/^\u0000(\d+)\u0000$/);
    if (ph) { closeList(); out += blocks[+ph[1]]; continue; }
    const ul = line.match(/^\s*[-*]\s+(.*)$/), ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (ul || ol) {
      const want = ul ? "ul" : "ol";
      if (list !== want) { closeList(); out += `<${want}>`; list = want; }
      out += `<li>${(ul || ol)[1]}</li>`;
      continue;
    }
    closeList();
    if (/^#{1,6}\s/.test(line)) out += `<h4>${line.replace(/^#+\s/, "")}</h4>`;
    else if (line.trim()) out += `<p>${line}</p>`;
  }
  closeList();
  return out.replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
}

async function loadHealth() {
  const el = $("health");
  try {
    const h = await (await fetch("/health")).json();
    const p = h.llm_providers_configured || [];
    el.classList.toggle("ok", p.length > 0); el.classList.toggle("bad", p.length === 0);
    el.querySelector("span").textContent = p.length ? p.join(", ") : "no LLM key";
    el.title = `LLM: ${p.join(", ") || "none"} · GitHub token: ${h.github_token_configured ? "yes" : "no"}`;
  } catch (e) { el.classList.add("bad"); el.querySelector("span").textContent = "API unreachable"; }
}

async function loadRepos() {
  repos = await (await fetch("/api/repos")).json();
  const ul = $("repo-list"); ul.innerHTML = "";
  const sel = $("repo-select"); const prev = sel.value; sel.innerHTML = "";
  for (const r of repos) {
    const li = document.createElement("li");
    const state = r.job && r.job.state === "running" ? "syncing…" : (r.synced ? "synced" : (r.job ? r.job.state : ""));
    li.innerHTML = `<span>${esc(r.repo)}</span><span class="muted">${esc(state)}</span>`;
    if (r.repo === selected) li.classList.add("active");
    li.onclick = () => { selected = r.repo; sel.value = r.repo; loadRepos(); showStatus(r.repo); };
    ul.appendChild(li);
    if (r.synced) { const o = document.createElement("option"); o.value = r.repo; o.textContent = r.repo; sel.appendChild(o); }
  }
  $("repo-count").textContent = `${sel.options.length} synced`;
  if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
  if (!sel.options.length) { const o = document.createElement("option"); o.textContent = "(sync a repository first)"; o.value = ""; sel.appendChild(o); }
  if (selected) showStatus(selected, true);
  return repos.some((r) => r.job && r.job.state === "running");
}

$("repo-select").onchange = () => { selected = $("repo-select").value; loadRepos(); };

async function showStatus(repo, quiet) {
  const [owner, name] = repo.split("/");
  const res = await fetch(`/api/repos/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/status`);
  if (!res.ok) { if (!quiet) $("repo-status").textContent = `${repo}: not synced`; return; }
  const s = await res.json();
  const lines = [`${repo}: ${s.state}`];
  if (s.job && s.job.error) lines.push(`error: ${s.job.error}`);
  if (s.stats && s.stats.nodes) {
    lines.push("nodes: " + Object.entries(s.stats.nodes).map(([k, v]) => `${k} ${v}`).join(", "));
    lines.push("edges: " + Object.values(s.stats.edges || {}).reduce((a, b) => a + b, 0));
    if (s.stats.vectors_ready === false) lines.push("search index: embeddings not built yet");
  }
  $("repo-status").textContent = lines.join("\n");
}

$("add-form").onsubmit = async (e) => {
  e.preventDefault();
  const repo = $("add-repo").value.trim();
  const res = await fetch("/api/repos", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ repo }) });
  const d = await res.json();
  if (!res.ok) { $("repo-status").textContent = `error: ${d.detail}`; return; }
  selected = d.repo; $("add-repo").value = "";
  poll();
};

async function poll() {
  const running = await loadRepos();
  if (running) setTimeout(poll, 3000);
}

function setTraceState(state) {
  const el = $("trace-state");
  el.className = "state" + (state ? " " + state : "");
  el.textContent = state || "";
  $("trace-count").textContent = steps ? `${steps} step${steps === 1 ? "" : "s"}` : "";
}

function addTrace(ev) {
  if (!steps) $("trace").innerHTML = "";
  steps += 1;
  const li = document.createElement("li");
  const tool = ev.tool || ev.type;
  const args = ev.args && Object.keys(ev.args).length ? JSON.stringify(ev.args) : "";
  li.innerHTML = `<span class="tool">${esc(tool)}</span> <span class="args">${esc(args)}</span>` +
    (ev.thought && ev.tool !== "plan" ? `<div class="thought">${esc(ev.thought)}</div>` : "") +
    (ev.result_summary ? `<div class="sum">${esc(String(ev.result_summary).slice(0, 600))}</div>` : "");
  $("trace").appendChild(li);
  setTraceState("running");
}

// Type icons (stroke SVGs) and labels for citation pills.
const ICONS = {
  issue: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="1.5"/></svg>',
  pr: '<svg viewBox="0 0 24 24"><circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M6 8.5v7M13 6h3a2 2 0 0 1 2 2v7.5"/><path d="m15.5 8.5-2.5-2.5 2.5-2.5"/></svg>',
  commit: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.5"/><path d="M3 12h5.5M15.5 12H21"/></svg>',
  file: '<svg viewBox="0 0 24 24"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
  person: '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>',
  release: '<svg viewBox="0 0 24 24"><path d="M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8z"/><circle cx="7.5" cy="7.5" r="1.2"/></svg>',
};
const TYPE_LABEL = { issue: "Issue", pr: "Pull request", commit: "Commit", file: "File", person: "Person", release: "Release", label: "Label" };
const COLORS = { issue: "#16a34a", pr: "#7c3aed", commit: "#d97706", file: "#2563eb", person: "#db2777", release: "#dc2626", label: "#6b7280" };

function citeLabel(c) {
  const id = String(c.id || "");
  const rest = id.includes(":") ? id.slice(id.indexOf(":") + 1) : id;
  const t = c.type || id.split(":")[0];
  if (t === "issue") return `Issue #${rest}`;
  if (t === "pr") return `PR #${rest}`;
  if (t === "commit") return `Commit ${rest.slice(0, 7)}`;
  if (t === "file") return "File";
  return `${TYPE_LABEL[t] || t} ${rest}`.trim();
}

function renderAnswer(a) {
  $("answer").className = "answer";
  $("answer").innerHTML = md(a.answer_markdown || "");
  const u = a.usage || {};
  const bits = [];
  if (a.confidence !== undefined && a.confidence !== null) bits.push(`confidence ${a.confidence}`);
  if (u.provider || u.model) bits.push([u.provider, u.model].filter(Boolean).join(" / "));
  if (u.llm_calls !== undefined) bits.push(`${u.llm_calls} LLM calls`);
  if (u.latency_s !== undefined) bits.push(`${u.latency_s}s`);
  $("meta").innerHTML = bits.map((b) => `<span>${esc(b)}</span>`).join("");
  const ul = $("citations"); ul.innerHTML = "";
  const cites = a.citations || [];
  $("cit-block").hidden = !cites.length;
  $("cit-title").textContent = `Sources · ${cites.length}`;
  for (const c of cites) {
    const t = c.type || String(c.id).split(":")[0];
    const li = document.createElement("li");
    const link = document.createElement("a");
    link.className = "cite"; link.href = c.url || "#"; link.target = "_blank"; link.rel = "noopener";
    link.style.setProperty("--c", COLORS[t] || "#6b7280");
    const title = c.title && c.title !== c.id ? c.title : (t === "file" ? String(c.id).replace(/^file:/, "") : "");
    link.innerHTML = `<span class="cite-ico">${ICONS[t] || ICONS.file}</span><span class="cite-body">` +
      `<span class="cite-id">${esc(citeLabel(c))}</span>` +
      (title ? `<span class="cite-title">${esc(title)}</span>` : "") +
      (c.quote && c.quote !== title ? `<span class="cite-quote">“${esc(c.quote)}”</span>` : "") + "</span>";
    if (c.quote) link.title = c.quote;
    li.appendChild(link);
    ul.appendChild(li);
  }
  $("trace-panel").open = false;
  if (cites.length) drawGraph($("repo-select").value, cites.map((c) => c.id));
  else $("graph-panel").hidden = true;
  document.body.dataset.answerState = "done";
}

function shortId(id) {
  const s = String(id);
  if (s.startsWith("commit:")) return s.slice(7, 14);
  if (s.startsWith("file:")) { const p = s.slice(5).split("#")[0]; return p.length > 26 ? "…" + p.slice(-25) : p; }
  return s.length > 26 ? s.slice(0, 25) + "…" : s;
}

async function drawGraph(repo, ids) {
  const res = await fetch(`/api/graph?repo=${encodeURIComponent(repo)}&ids=${encodeURIComponent(ids.join(","))}`);
  if (!res.ok) return;
  const g = await res.json();
  const svg = $("graph"); svg.innerHTML = "";
  $("graph-panel").hidden = false;
  const W = 760, H = 380, cx = W / 2, cy = H / 2;
  const cited = g.nodes.filter((n) => n.cited), others = g.nodes.filter((n) => !n.cited);
  const pos = {};
  cited.forEach((n, i) => {
    const ang = (2 * Math.PI * i) / Math.max(1, cited.length) - Math.PI / 2;
    const r = cited.length > 1 ? 78 : 0;
    pos[n.id] = [cx + r * Math.cos(ang) * 1.3, cy + r * Math.sin(ang)];
  });
  others.forEach((n, i) => {
    const ang = (2 * Math.PI * i) / Math.max(1, others.length) - Math.PI / 2 + 0.15;
    pos[n.id] = [cx + 290 * Math.cos(ang), cy + 150 * Math.sin(ang)];
  });
  const NS = "http://www.w3.org/2000/svg";
  const mk = (tag, attrs) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };
  for (const e of g.edges) {
    if (!pos[e.src] || !pos[e.dst]) continue;
    svg.appendChild(mk("line", { x1: pos[e.src][0], y1: pos[e.src][1], x2: pos[e.dst][0], y2: pos[e.dst][1], stroke: "#dcdce3", "stroke-width": 1.2 }));
  }
  for (const n of g.nodes) {
    const [x, y] = pos[n.id];
    const a = mk("a", {});
    if (n.url) { a.setAttribute("href", n.url); a.setAttribute("target", "_blank"); }
    const r = n.cited ? 15 : 8;
    const c = mk("circle", { cx: x, cy: y, r, fill: COLORS[n.type] || "#6b7280", opacity: n.cited ? "1" : "0.4", stroke: "#fff", "stroke-width": n.cited ? 3 : 1.5 });
    const title = mk("title", {}); title.textContent = `${n.id}${n.title ? " · " + n.title : ""}`; c.appendChild(title);
    a.appendChild(c);
    const below = y <= cy || n.cited;
    const t = mk("text", { x, y: below ? y + r + 14 : y - r - 7, "text-anchor": "middle", fill: n.cited ? "#18181b" : "#71717a", "font-size": n.cited ? 12 : 10.5, "font-weight": n.cited ? 600 : 400,
      stroke: "#fff", "stroke-width": 3, "paint-order": "stroke" });
    t.textContent = shortId(n.id);
    a.appendChild(t); svg.appendChild(a);
  }
  const types = [...new Set(g.nodes.map((n) => n.type))];
  $("legend").innerHTML = types.map((t) => `<span style="--c:${COLORS[t] || "#6b7280"}"><i></i>${esc(TYPE_LABEL[t] || t)}</span>`).join("") +
    '<span><i style="background:#a1a1aa;opacity:.5"></i>neighbour</span>';
}

function ask(repo, question) {
  if (!repo || !question) return;
  if (es) es.close();
  steps = 0;
  $("trace").innerHTML = '<li class="empty">Waiting for the first step…</li>';
  $("citations").innerHTML = ""; $("cit-block").hidden = true; $("meta").innerHTML = "";
  $("graph-panel").hidden = true;
  $("answer-q").textContent = `${repo} · ${question}`;
  $("answer").className = "answer muted working"; $("answer").textContent = "Reading the repository history…";
  $("trace-panel").open = true;
  setTraceState("running"); $("ask-btn").disabled = true;
  document.body.dataset.answerState = "running";
  es = new EventSource(`/api/ask/stream?repo=${encodeURIComponent(repo)}&question=${encodeURIComponent(question)}`);
  const finish = () => { es.close(); $("ask-btn").disabled = false; };
  for (const t of ["plan", "tool", "stop", "answer", "verify", "step"]) es.addEventListener(t, (m) => addTrace(JSON.parse(m.data)));
  es.addEventListener("result", (m) => { renderAnswer(JSON.parse(m.data)); setTraceState("done"); finish(); });
  es.addEventListener("error", (m) => {
    let msg = "The connection to the server was lost.";
    try { msg = JSON.parse(m.data).detail; } catch (_) {}
    $("answer").className = "answer err"; $("answer").textContent = msg;
    setTraceState("error"); document.body.dataset.answerState = "error"; finish();
  });
}

$("ask-form").onsubmit = (e) => {
  e.preventDefault();
  ask($("repo-select").value, $("question").value.trim());
};

for (const chip of document.querySelectorAll(".chip")) {
  chip.onclick = () => {
    const sel = $("repo-select");
    if ([...sel.options].some((o) => o.value === chip.dataset.repo)) sel.value = chip.dataset.repo;
    $("question").value = chip.textContent.trim();
    $("ask-form").requestSubmit();
  };
}

loadHealth();
poll();
