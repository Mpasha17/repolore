// RepoLore UI. Every call goes to the real API, which runs the real agent on the synced repo.
const $ = (id) => document.getElementById(id);
let repos = [];
let selected = null;
let es = null;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Minimal, safe markdown: escape first, then code, bold, links, lists, paragraphs.
function md(src) {
  let s = esc(src);
  s = s.replace(/```([\s\S]*?)```/g, (_, c) => `<pre><code>${c}</code></pre>`);
  s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  const lines = s.split(/\n/);
  let out = "", inList = false;
  for (const line of lines) {
    const m = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/);
    if (m) { if (!inList) { out += "<ul>"; inList = true; } out += `<li>${m[1]}</li>`; continue; }
    if (inList) { out += "</ul>"; inList = false; }
    if (/^#{1,6}\s/.test(line)) out += `<p><strong>${line.replace(/^#+\s/, "")}</strong></p>`;
    else if (line.trim()) out += `<p>${line}</p>`;
  }
  if (inList) out += "</ul>";
  return out;
}

async function loadHealth() {
  try {
    const h = await (await fetch("/health")).json();
    const llm = h.llm_providers_configured.length ? `LLM: ${h.llm_providers_configured.join(", ")}` : "no LLM key configured";
    $("health").textContent = `${llm} · GitHub token: ${h.github_token_configured ? "yes" : "no"}`;
  } catch (e) { $("health").textContent = "API unreachable"; }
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
  if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
  if (!sel.options.length) { const o = document.createElement("option"); o.textContent = "(sync a repository first)"; o.value = ""; sel.appendChild(o); }
  if (selected) showStatus(selected, true);
  return repos.some((r) => r.job && r.job.state === "running");
}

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

function addTrace(ev) {
  const li = document.createElement("li");
  const tool = ev.tool || ev.type;
  const args = ev.args && Object.keys(ev.args).length ? JSON.stringify(ev.args) : "";
  li.innerHTML = `<span class="tool">${esc(tool)}</span> <span class="args">${esc(args)}</span>` +
    (ev.thought && ev.tool !== "plan" ? `<div class="muted">${esc(ev.thought)}</div>` : "") +
    `<div class="sum">${esc((ev.result_summary || "").slice(0, 600))}</div>`;
  $("trace").appendChild(li);
}

function renderAnswer(a) {
  $("answer").classList.remove("muted");
  $("answer").innerHTML = md(a.answer_markdown || "");
  const u = a.usage || {};
  $("meta").textContent = `confidence: ${a.confidence} · LLM ${u.provider || ""}/${u.model || ""} · calls: ${u.llm_calls} · tokens: ${u.tokens} · ${u.latency_s}s`;
  const ul = $("citations"); ul.innerHTML = "";
  $("cit-title").hidden = !(a.citations && a.citations.length);
  for (const c of a.citations || []) {
    const li = document.createElement("li");
    const title = c.title && c.title !== c.id ? ` ${esc(c.title)}` : "";
    li.innerHTML = `<span class="cid">${esc(c.id)}</span><a href="${esc(c.url)}" target="_blank" rel="noopener">${title || esc(c.url)}</a>` +
      (c.quote ? `<div class="quote">“${esc(c.quote)}”</div>` : "");
    ul.appendChild(li);
  }
  if (a.citations && a.citations.length) drawGraph($("repo-select").value, a.citations.map((c) => c.id));
  else $("graph-panel").hidden = true;
  document.body.dataset.answerState = "done";
}

const COLORS = { issue: "#3fb950", pr: "#a371f7", commit: "#d29922", file: "#4f9cf9", person: "#f778ba", release: "#ff7b72", label: "#8b98a5" };

async function drawGraph(repo, ids) {
  const res = await fetch(`/api/graph?repo=${encodeURIComponent(repo)}&ids=${encodeURIComponent(ids.join(","))}`);
  if (!res.ok) return;
  const g = await res.json();
  const svg = $("graph"); svg.innerHTML = "";
  $("graph-panel").hidden = false;
  const W = 900, H = 460, cx = W / 2, cy = H / 2;
  const cited = g.nodes.filter((n) => n.cited), others = g.nodes.filter((n) => !n.cited);
  const pos = {};
  cited.forEach((n, i) => {
    const ang = (2 * Math.PI * i) / Math.max(1, cited.length) - Math.PI / 2;
    const r = cited.length > 1 ? 110 : 0;
    pos[n.id] = [cx + r * Math.cos(ang), cy + r * Math.sin(ang)];
  });
  others.forEach((n, i) => {
    const ang = (2 * Math.PI * i) / Math.max(1, others.length) - Math.PI / 2 + 0.2;
    pos[n.id] = [cx + 330 * Math.cos(ang), cy + 190 * Math.sin(ang)];
  });
  const NS = "http://www.w3.org/2000/svg";
  for (const e of g.edges) {
    if (!pos[e.src] || !pos[e.dst]) continue;
    const l = document.createElementNS(NS, "line");
    l.setAttribute("x1", pos[e.src][0]); l.setAttribute("y1", pos[e.src][1]);
    l.setAttribute("x2", pos[e.dst][0]); l.setAttribute("y2", pos[e.dst][1]);
    l.setAttribute("stroke", "#30363d"); svg.appendChild(l);
    const t = document.createElementNS(NS, "text");
    t.setAttribute("x", (pos[e.src][0] + pos[e.dst][0]) / 2); t.setAttribute("y", (pos[e.src][1] + pos[e.dst][1]) / 2);
    t.setAttribute("fill", "#6e7681"); t.setAttribute("font-size", "9"); t.textContent = e.type; svg.appendChild(t);
  }
  for (const n of g.nodes) {
    const [x, y] = pos[n.id];
    const a = document.createElementNS(NS, "a");
    if (n.url) { a.setAttribute("href", n.url); a.setAttribute("target", "_blank"); }
    const c = document.createElementNS(NS, "circle");
    c.setAttribute("cx", x); c.setAttribute("cy", y); c.setAttribute("r", n.cited ? 16 : 9);
    c.setAttribute("fill", COLORS[n.type] || "#8b98a5"); c.setAttribute("opacity", n.cited ? "1" : "0.45");
    const title = document.createElementNS(NS, "title"); title.textContent = `${n.id} ${n.title || ""}`; c.appendChild(title);
    a.appendChild(c);
    const t = document.createElementNS(NS, "text");
    t.setAttribute("x", x); t.setAttribute("y", y + (n.cited ? 30 : 22)); t.setAttribute("text-anchor", "middle");
    t.setAttribute("fill", n.cited ? "#e6edf3" : "#8b98a5"); t.setAttribute("font-size", n.cited ? "12" : "10");
    t.textContent = n.id.length > 28 ? n.id.slice(0, 26) + "…" : n.id;
    a.appendChild(t); svg.appendChild(a);
  }
}

$("ask-form").onsubmit = (e) => {
  e.preventDefault();
  const repo = $("repo-select").value, question = $("question").value.trim();
  if (!repo || !question) return;
  if (es) es.close();
  $("trace").innerHTML = ""; $("citations").innerHTML = ""; $("cit-title").hidden = true; $("meta").textContent = "";
  $("graph-panel").hidden = true;
  $("answer").className = "answer muted"; $("answer").textContent = "Working…";
  $("trace-state").textContent = "running"; $("ask-btn").disabled = true;
  document.body.dataset.answerState = "running";
  es = new EventSource(`/api/ask/stream?repo=${encodeURIComponent(repo)}&question=${encodeURIComponent(question)}`);
  const finish = () => { es.close(); $("ask-btn").disabled = false; };
  for (const t of ["plan", "tool", "stop", "answer", "verify", "step"]) es.addEventListener(t, (m) => addTrace(JSON.parse(m.data)));
  es.addEventListener("result", (m) => { renderAnswer(JSON.parse(m.data)); $("trace-state").textContent = "done"; finish(); });
  es.addEventListener("error", (m) => {
    let msg = "stream error";
    try { msg = JSON.parse(m.data).detail; } catch (_) {}
    $("answer").className = "answer err"; $("answer").textContent = msg;
    $("trace-state").textContent = "error"; document.body.dataset.answerState = "error"; finish();
  });
};

loadHealth();
poll();
