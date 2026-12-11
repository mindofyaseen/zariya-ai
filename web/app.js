// Zariya AI web client. Plain JS, no build step. All numbers shown come from the API (computed in code).
const CFG = window.ZARIYA_CONFIG || { api: "" };
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const h = (tag, attrs = {}, html = "") => { const e = document.createElement(tag); Object.assign(e, attrs); if (html) e.innerHTML = html; return e; };
const rs = (n) => "Rs " + Math.round(n).toLocaleString("en-US");
// one-click link "#key=..." (the part after # never reaches a server) wins over a key saved in this tab,
// so a link for another business switches to it; the key is then removed from the address bar
const LINK_KEY = new URLSearchParams(location.hash.slice(1)).get("key");
if (LINK_KEY) {
  sessionStorage.setItem("zk", LINK_KEY);
  const rest = new URLSearchParams(location.hash.slice(1)); rest.delete("key");  // keep deep links like #tab=ask
  history.replaceState(null, "", location.pathname + location.search + (rest.toString() ? "#" + rest : ""));
}
let KEY = sessionStorage.getItem("zk") || "";
let ERPS = [];
let uploaded = [];
let currentJob = null;

async function api(method, path, body) {
  const r = await fetch(CFG.api + path, { method, headers: { "content-type": "application/json", "x-zariya-key": KEY }, body: body ? JSON.stringify(body) : undefined });
  const data = await r.json().catch(() => ({ error: "bad response" }));
  if (r.status === 401) { sessionStorage.removeItem("zk"); showLogin(); throw new Error(data.error || "access key needed"); }
  if (!r.ok) throw new Error(data.error || r.status);
  return data;
}

// ---------- shell ----------
function showLogin() { $("#login").classList.remove("hidden"); $$(".tab").forEach((t) => t.classList.add("hidden")); }
$("#keyform").onsubmit = async (e) => {
  e.preventDefault(); KEY = $("#keyinput").value.trim(); sessionStorage.setItem("zk", KEY);
  try { await boot(); $("#login").classList.add("hidden"); tab("migrate"); } catch (err) { $("#keyerr").textContent = err.message; }
};
$("#demostart").onclick = async () => {
  $("#demostart").disabled = true; $("#keyerr").textContent = "";
  try {
    const r = await fetch(CFG.api + "/api/demo/session", { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || r.status);
    KEY = d.token; sessionStorage.setItem("zk", KEY);
    await boot(); $("#login").classList.add("hidden"); tab("migrate");
  } catch (err) { $("#keyerr").textContent = err.message; }
  $("#demostart").disabled = false;
};
$$("#tabs button").forEach((b) => (b.onclick = () => tab(b.dataset.tab)));
function tab(name) {
  $$("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== "tab-" + name));
  ({ sync: loadSync, erps: renderErps, audit: loadAudit, insights: loadInsights, recovery: loadRecovery }[name] || (() => {}))();
}

async function boot() {
  const d = await api("GET", "/api/erps");
  ERPS = d.erps;
  const live = ERPS.filter((e) => e.connection === "connected");
  $("#erppick").innerHTML = "<span class='muted small'>Migrate into:</span>" + ERPS.map((e) => {
    const on = e.connection === "connected";
    return `<label class="${on ? "" : "off"}" title="${on ? "connected: ready to migrate" : "account not connected yet: connect it in the ERPs tab"}"><input type="checkbox" value="${e.erp}" ${on && e.tier === "deep" ? "checked" : ""}> ${esc(e.display_name)} <span class="tag ${on ? "good" : ""}">${on ? "● Live" : "○ Connect"}</span></label>`;
  }).join("") + `<p id="erpnote" class="small muted"></p>`;
  $$("#erppick input").forEach((i) => i.onchange = () => {
    const off = $$("#erppick input:checked").map((x) => ERPS.find((e) => e.erp === x.value)).filter((e) => e.connection !== "connected");
    $("#erpnote").textContent = off.length ? `${off.map((e) => e.display_name).join(", ")}: account abhi connect nahi. ERPs tab mein credentials daal kar "Connect" dabayein, phir yahan migrate karein.` : "";
  });
  for (const sel of ["#syncerp", "#askerp"]) $(sel).innerHTML = live.map((e) => `<option value="${e.erp}">${esc(e.display_name)}</option>`).join("");
}

// ---------- migrate ----------
const fileInput = $("#files");
$("#drop").ondragover = (e) => { e.preventDefault(); $("#drop").classList.add("over"); };
$("#drop").ondragleave = () => $("#drop").classList.remove("over");
$("#drop").ondrop = (e) => { e.preventDefault(); $("#drop").classList.remove("over"); upload([...e.dataTransfer.files]); };
fileInput.onchange = () => upload([...fileInput.files]);

async function upload(files) {
  $("#joberr").textContent = "";
  for (const f of files) {
    const li = h("li", {}, `${esc(f.name)} <span class="muted">uploading…</span>`); $("#filelist").append(li);
    try {
      const u = await api("POST", "/api/uploads", { filename: f.name });
      const r = await fetch(u.url, { method: "PUT", headers: u.headers, body: f });
      if (!r.ok) throw new Error("upload failed " + r.status);
      uploaded.push(u.key); li.innerHTML = `${esc(f.name)} <span class="ok">✓</span>`;
    } catch (err) { li.innerHTML = `${esc(f.name)} <span class="err">${esc(err.message)}</span>`; }
  }
  $("#startjob").disabled = !uploaded.length;
}
$$(".usesample").forEach((b) => (b.onclick = async () => {
  b.disabled = true;
  try {
    const d = await api("POST", "/api/demo/sample-files", { set: b.dataset.set });
    uploaded.push(...d.keys);
    $("#filelist").innerHTML += d.keys.map((k) => `<li>${esc(k.split("/").pop())} <span class="tag">sample · ${esc(b.dataset.set)}</span> <span class="ok">✓</span></li>`).join("");
    $("#startjob").disabled = false;
  } catch (err) { $("#joberr").textContent = err.message; }
  b.disabled = false;
}));
$("#startjob").onclick = async () => {
  const erps = $$("#erppick input:checked").map((i) => i.value);
  if (!erps.length) return ($("#joberr").textContent = "Pick at least one ERP.");
  $("#startjob").disabled = true;
  $("#jobstatus").innerHTML = `<span class="spin"></span> Reading files: Excel sheets, the WhatsApp chat (AI extraction) and parchi photos (AI vision). This takes 20–60 s…`;
  ["#plancard", "#resultcard"].forEach((s) => $(s).classList.add("hidden"));
  try {
    const { job_id } = await api("POST", "/api/jobs", { files: uploaded, erps });
    currentJob = job_id; pollJob();
  } catch (err) { $("#joberr").textContent = err.message; $("#startjob").disabled = false; }
};

async function pollJob() {
  const j = await api("GET", "/api/jobs/" + currentJob);
  if (j.status === "parsing") return setTimeout(pollJob, 2000);
  if (j.status === "failed") { $("#jobstatus").innerHTML = `<span class="err">Failed: ${esc(j.error)}</span>`; return; }
  renderXray(j);
  if (j.status === "planned" || j.status === "awaiting_approval") renderPlan(j);
  if (j.status === "executing") { $("#plancard").classList.add("hidden"); showProgress(j); return setTimeout(pollJob, 2500); }
  if (j.status === "done") { $("#plancard").classList.add("hidden"); renderResults(j); }
  if (j.status === "rejected") { $("#plancard").classList.add("hidden"); $("#jobstatus").innerHTML = "Plan rejected. Nothing was written."; }
  if (j.status === "planned") setTimeout(pollJob, 2000); // waiting for the workflow to reach the approval step
}

function renderXray(j) {
  const hb = j.health_before, ha = j.health_after;
  $("#jobstatus").innerHTML = (j.files_report || []).map((f) => `<span class="chip ${f.status === "ok" ? "" : "bad"}">${esc(f.file)} · ${esc(f.kind || f.status)}</span>`).join(" ");
  const issues = Object.entries(hb.issues).filter(([, v]) => v);
  const label = { duplicates: "duplicates", unreadable_numbers: "unreadable numbers", inconsistent_units: "mixed units", missing_fields: "missing fields", date_problems: "date problems", amount_mismatches: "amount mismatches", messy_names_phones: "messy names/phones" };
  $("#health").classList.remove("hidden");
  $("#health").innerHTML = `
    <div class="score"><small>Data health before</small><b class="${hb.score < 60 ? "lo" : "mid"}">${hb.score}</b><span>/100</span></div>
    <div class="arrow">→</div>
    <div class="score"><small>After Zariya</small><b class="hi">${ha.score}</b><span>/100</span></div>
    <ul class="issues">${issues.map(([k, v]) => `<li><b>${v}</b> ${label[k] || k}</li>`).join("")}</ul>`;
  if (j.xray) {
    const names = { phone: "Phones normalised", name: "Names cleaned", number: "Numbers read (Urdu/Roman/“k”)", merge_party: "Duplicate customers merged", merge_item: "Duplicate items merged", unit: "Units standardised", check: "Totals checked", missing: "Missing values", date: "Dates fixed" };
    $("#xray").innerHTML = `<h3>${j.xray.total} fixes, each traced to its source</h3>` + Object.entries(j.xray.groups).map(([k, rows]) => `
      <details><summary>${esc(names[k] || k)} <span class="count">${(j.xray.group_counts || {})[k] ?? rows.length}</span></summary>
      <table class="tbl"><tr><th>Before</th><th>After</th><th>Why</th><th>Source</th></tr>${rows.map((r) => `<tr><td class="mono">${esc(r.before)}</td><td class="mono">${esc(r.after)}</td><td>${esc(r.reason)}</td><td class="src">${r.cites.map(esc).join("<br>")}</td></tr>`).join("")}</table></details>`).join("");
  }
}

function renderPlan(j) {
  const p = j.plan; if (!p) return;
  const names = { upsert_party: "customers/suppliers", upsert_item: "items", set_stock: "stock levels", set_opening: "opening balances", create_sale: "sales invoices", create_purchase: "purchase bills", record_payment: "payments" };
  $("#plancard").classList.remove("hidden");
  $("#planhash").textContent = "plan " + j.plan_hash.slice(0, 12);
  $("#plancounts").innerHTML = Object.entries(p.counts).map(([k, v]) => `<span class="chip"><b>${v}</b> ${names[k] || k}</span>`).join("");
  const total = p.ops_total || p.ops.length;
  $("#opcount").textContent = p.ops_truncated ? `first rows of each kind; ${total.toLocaleString("en-US")} steps in all` : total + " steps";
  $("#ops").innerHTML = `<tr><th>Step</th><th>Source</th></tr>` + p.ops.map((o) => `<tr><td>${esc(o.label)}</td><td class="src">${o.cites.map(esc).join("<br>")}</td></tr>`).join("");
  const c = p.cutover || {}, a = p.amounts || {};
  $("#plancut").innerHTML = c.cutover ? `<p><b>Cut-over ${esc(c.cutover)}</b>: older history becomes each customer's opening udhaar
    (<span class="amt">${rs(a.opening_udhaar || 0)}</span> in all; ${(c.folded_sales || 0).toLocaleString("en-US")} old bills and ${(c.folded_payments || 0).toLocaleString("en-US")} old payments folded in).
    Bills from ${esc(c.cutover)} onwards are written one by one (<span class="amt">${rs(a.sales || 0)}</span>).
    ${c.proposals_held ? `<b>${c.proposals_held}</b> WhatsApp-only entries are <b>not</b> written; they wait in <a href="#" id="golk">Leakage &amp; Credit</a> for your decision.` : ""}</p>` : "";
  if ($("#golk")) $("#golk").onclick = (e) => { e.preventDefault(); tab("insights"); };
  $("#planerps").textContent = j.erps.map(erpName).join(" + ");
  const ready = j.status === "awaiting_approval" || !CFG.stage || CFG.stage === "local";
  $("#approve").disabled = !ready;
  $("#approve").onclick = async () => {
    $("#approve").disabled = true;
    try { await api("POST", `/api/jobs/${j.id}/approve`, { plan_hash: j.plan_hash }); pollJob(); }
    catch (err) { alert(err.message); $("#approve").disabled = false; }
  };
  $("#reject").onclick = async () => { await api("POST", `/api/jobs/${j.id}/reject`, {}); pollJob(); };
}
const erpName = (k) => (ERPS.find((e) => e.erp === k) || { display_name: k }).display_name;

function showProgress(j) {
  $("#resultcard").classList.remove("hidden");
  const total = Object.values(j.plan_counts || {}).reduce((a, b) => a + b, 0);
  $("#results").innerHTML = j.erps.map((e) => `<div><h3>${esc(erpName(e))}</h3><div class="bar"><i style="width:${Math.min(100, (100 * ((j.progress || {})[e] || 0)) / total)}%"></i></div><p class="muted">${(j.progress || {})[e] || 0} / ${total} written…</p></div>`).join("");
}

function renderResults(j) {
  $("#resultcard").classList.remove("hidden");
  $("#results").innerHTML = j.erps.map((e) => {
    const r = (j.erp_results || {})[e] || { results: [], summary: {} };
    const rows = r.results.filter((x) => x.erp_url).slice(0, 60);
    return `<div><h3>${esc(erpName(e))} <span class="chip">${r.summary.ok ?? "?"} ok · ${r.summary.errors ?? 0} errors</span></h3>
      <table class="tbl"><tr><th>Record</th><th>Open in ERP</th></tr>${rows.map((x) => `<tr><td>${esc(x.label)}</td><td><a target="_blank" rel="noopener" href="${esc(x.erp_url)}">${esc(x.erp_label || "open")} ↗</a></td></tr>`).join("")}</table>
      ${(r.errors || []).length ? `<p class="err">${r.errors.map((x) => esc(x.label + ": " + x.error)).join("<br>")}</p>` : ""}</div>`;
  }).join("");
  $("#startjob").disabled = false;
}

// ---------- sync ----------
const QUICK = ["Rashid ko 10 Dalda 5kg diye, 2000 cash mila", "Haji Akram se 15000 wasool hue", "Lipton 20 packet aaye supplier se 18000 ka bill", "kal ka match dekha?"];
$("#quick").innerHTML = QUICK.map((q) => `<button class="pill">${esc(q)}</button>`).join("");
$$("#quick .pill").forEach((b) => (b.onclick = () => { $("#msg").value = b.textContent; $("#msgform").requestSubmit(); }));
function bubble(text, who, extra = "") { const d = h("div", { className: "bub " + who }, esc(text) + extra); $("#thread").append(d); $("#thread").scrollTop = 1e9; }
$("#msgform").onsubmit = async (e) => {
  e.preventDefault(); const text = $("#msg").value.trim(); if (!text) return;
  bubble(text, "me"); $("#msg").value = "";
  try {
    const d = await api("POST", "/api/sync/messages", { text, sender: "owner" });
    bubble(d.proposals.length ? `Samajh gaya: ${d.proposals.map((p) => p.summary).join(" · ")}. Approve karein →` : "Is message mein koi len-den nahi mila.", "bot");
    loadSync();
  } catch (err) { bubble("Error: " + err.message, "bot"); }
};
$("#photo").onchange = async () => {
  const f = $("#photo").files[0]; if (!f) return;
  bubble("📷 " + f.name, "me");
  const u = await api("POST", "/api/uploads", { filename: f.name });
  await fetch(u.url, { method: "PUT", headers: u.headers, body: f });
  const d = await api("POST", "/api/sync/messages", { photo_key: u.key });
  bubble(d.queued ? "Parchi parh raha hoon… (20–40 s)" : `Parchi se ${d.proposals.length} entries banin. Approve karein →`, "bot");
  let n = 0; const t = setInterval(() => { loadSync(); if (++n > 12) clearInterval(t); }, 5000);
};
async function loadSync() {
  const [{ proposals }, tr] = await Promise.all([api("GET", "/api/sync/proposals"), api("GET", "/api/trust")]);
  const pend = proposals.filter((p) => p.status === "pending");
  const done = proposals.filter((p) => p.status !== "pending").slice(0, 8);
  $("#proposals").innerHTML = (pend.length ? "" : `<p class="muted">Nothing waiting. Send a message on the left.</p>`) + pend.map((p) => `
    <div class="prop">
      <div><span class="tag ${p.risk === "money" ? "warn" : ""}">${esc(p.kind)}${p.risk === "money" ? " · money" : ""}${p.new_party ? " · new customer" : ""}</span>
      <span class="muted small">confidence ${Math.round(p.confidence * 100)}%</span></div>
      <p><b>${esc(p.summary)}</b></p><p class="muted small">“${esc(p.raw)}” · ${p.cites.map(esc).join(", ")}</p>
      <button class="primary" data-a="approve" data-id="${p.id}">Approve</button> <button class="ghost" data-a="reject" data-id="${p.id}">Reject</button>
    </div>`).join("") + (done.length ? `<h3>Recent</h3>` + done.map((p) => `<div class="prop done"><span class="tag">${esc(p.status)}</span> ${esc(p.summary)} ${p.erp_ref && p.erp_ref.url ? `<a target="_blank" rel="noopener" href="${esc(p.erp_ref.url)}">${esc(erpName(p.erp))} ↗</a>` : ""}</div>`).join("") : "");
  $$("#proposals button").forEach((b) => (b.onclick = async () => {
    b.disabled = true; b.textContent = "…";
    try { await api("POST", `/api/sync/proposals/${b.dataset.id}/decide`, { decision: b.dataset.a, erp: $("#syncerp").value }); } catch (err) { alert(err.message); }
    loadSync();
  }));
  $("#trust").innerHTML = `<div class="trust"><b>${Math.round(tr.score * 100)}%</b><span>${tr.approved} approved as-is · ${tr.edited} edited · ${tr.rejected} rejected</span></div>
    <p class="muted small">${tr.autopilot_eligible ? "Eligible for autopilot on routine entries. Payments always need approval." : `Shadow mode: every entry needs your approval. Autopilot unlocks after 20 decisions at 90%+ (now ${tr.decisions}).`}</p>`;
}

// ---------- ask ----------
const ASKQ = ["sab se zyada udhaar kis ka hai?", "Haji Akram ka kitna udhaar hai?", "is mahine kaunsa item sab se zyada bika?", "stock kitna bacha hai?"];
$("#askquick").innerHTML = ASKQ.map((q) => `<button class="pill">${esc(q)}</button>`).join("");
$$("#askquick .pill").forEach((b) => (b.onclick = () => { $("#q").value = b.textContent; $("#askform").requestSubmit(); }));
$("#askform").onsubmit = async (e) => {
  e.preventDefault(); const q = $("#q").value.trim(); if (!q) return;
  $("#answer").innerHTML = `<p><span class="spin"></span> Soch raha hoon…</p>`;
  try {
    const a = await api("POST", "/api/ask", { question: q, erp: $("#askerp").value });
    $("#answer").innerHTML = `<div class="ans"><p class="big">${esc(a.answer)}</p>
      <p class="muted small">Numbers computed in code from ${esc(erpName(a.erp))} (tool: ${esc(a.tool || "none")}) · ${a.ms} ms${a.model ? " · " + esc(a.model) : ""}</p></div>
      <div id="chart"></div>
      ${a.cites && a.cites.length ? `<p class="small">Sources: ${a.cites.slice(0, 8).map((c) => `<a target="_blank" rel="noopener" href="${esc(c.url || c)}">${esc(c.label || "record")} ↗</a>`).join(" · ")}</p>` : ""}`;
    if (a.chart && a.chart.labels && a.chart.labels.length) barChart($("#chart"), a.chart, a.result && a.result.title);
  } catch (err) { $("#answer").innerHTML = `<p class="err">${esc(err.message)}</p>`; }
};

// Horizontal bar chart: one series (magnitude by category) -> one hue, no legend, labels on the axis,
// value at bar end, hover tooltip, table view toggle. Values come straight from the API.
function barChart(el, c, title) {
  const n = c.labels.length, max = Math.max(...c.values, 0) || 1;
  const fmt = (v) => (c.unit === "PKR" ? rs(v) : `${(+v).toLocaleString("en-US")} ${c.unit || ""}`.trim());
  const rowH = 30, labW = 170, valW = 110, W = 640, plotW = W - labW - valW, H = n * rowH + 8;
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title || "chart")}" class="chart">`;
  c.labels.forEach((l, i) => {
    const y = i * rowH + 4, w = Math.max(2, (plotW * Math.max(0, c.values[i])) / max);
    svg += `<g class="hit" data-i="${i}"><rect x="0" y="${y}" width="${W}" height="${rowH}" fill="transparent"/>
      <text x="${labW - 10}" y="${y + rowH / 2 + 4}" text-anchor="end" class="lab">${esc(l.length > 24 ? l.slice(0, 23) + "…" : l)}</text>
      <path class="mark" d="M${labW},${y + 6} h${w - 4} a4,4 0 0 1 4,4 v${rowH - 20} a4,4 0 0 1 -4,4 h-${w - 4} z"/>
      <text x="${labW + w + 8}" y="${y + rowH / 2 + 4}" class="val">${esc(i < 3 || n <= 6 ? fmt(c.values[i]) : "")}</text></g>`;
  });
  svg += `<line x1="${labW}" x2="${labW}" y1="0" y2="${H}" class="base"/></svg>`;
  el.innerHTML = `<div class="charthead"><b>${esc(title || "")}</b><button class="ghost small" id="tv">Table view</button></div>${svg}
    <table class="tbl hidden" id="ctable"><tr><th>${esc(c.label_name || "Name")}</th><th>Value</th></tr>${c.labels.map((l, i) => `<tr><td>${esc(l)}</td><td>${esc(fmt(c.values[i]))}</td></tr>`).join("")}</table>`;
  $("#tv", el).onclick = () => { $("#ctable", el).classList.toggle("hidden"); $("svg", el).classList.toggle("hidden"); };
  const tip = $("#tip");
  $$(".hit", el).forEach((g) => {
    g.onmousemove = (e) => { const i = +g.dataset.i; tip.innerHTML = `<b>${esc(c.labels[i])}</b><br>${esc(fmt(c.values[i]))}`; tip.style.left = e.clientX + 14 + "px"; tip.style.top = e.clientY + 14 + "px"; tip.classList.remove("hidden"); g.classList.add("hov"); };
    g.onmouseleave = () => { tip.classList.add("hidden"); g.classList.remove("hov"); };
  });
}

// ---------- insights: leakage, galti pakar, credit ----------
let INS = null, INSK = "leakage";
$$("#instabs button").forEach((b) => (b.onclick = () => { INSK = b.dataset.k; $$("#instabs button").forEach((x) => x.classList.toggle("on", x === b)); renderInsights(); }));
async function loadInsights() {
  INS = await api("GET", "/api/insights");
  $("#insempty").classList.toggle("hidden", !INS.empty);
  if (INS.empty) { $("#kpis").innerHTML = ""; $("#inslist").innerHTML = ""; return; }
  const r = INS.summary.reconcile || {}, c = INS.summary.credit || {};
  $("#insasof").textContent = "data as of " + INS.as_of;
  $("#kpis").innerHTML = [
    ["Leakage (unbilled)", rs(r.leakage_amount || 0), `${r.leakage || 0} deliveries with no bill`],
    ["Galti Pakar", (r.mismatch || 0).toLocaleString("en-US"), "same sale, different numbers"],
    ["Payment not in books", rs(r.payment_not_in_books_amount || 0), `${r.payment_not_in_books || 0} payments`],
    ["Total udhaar", rs(c.outstanding || 0), `${rs(c.overdue || 0)} overdue`],
    ["Customers by grade", `A ${c.grades?.A ?? 0} · B ${c.grades?.B ?? 0}`, `C ${c.grades?.C ?? 0} · D ${c.grades?.D ?? 0} · ${c.broken_promises || 0} broken promises`],
  ].map(([k, v, s]) => `<div class="kpi"><small>${esc(k)}</small><b>${esc(v)}</b><span>${esc(s)}</span></div>`).join("");
  renderInsights();
}
const proofs = (ps) => (ps || []).map((p) => `<div class="proof">${esc(p.raw)}<br><i>${esc(p.cite)}</i></div>`).join("");
function renderInsights() {
  if (!INS || INS.empty) return;
  if (INSK === "credit") return renderCredit();
  const list = INS.findings[INSK] || [];
  const action = { leakage: [["bill", "Bill banao"], ["ignore", "Ignore"]], payment_not_in_books: [["receipt", "Receipt banao"], ["ignore", "Ignore"]],
    mismatch: [["keep_books", "Books sahi hain"], ["use_other", "Chat sahi hai"], ["ignore", "Ignore"]] }[INSK];
  $("#inslist").innerHTML = (list.length ? `<p class="muted small">Showing ${list.length} (largest first in the books order). Creating a bill or receipt puts it in Daily Sync for your approval before anything is written to the ERP.</p>` : `<p class="muted">Nothing found.</p>`) +
    list.map((f) => `<div class="find"><div class="planhead"><b>${esc(f.party)}</b><span class="amt">${f.kind === "mismatch" ? `books ${rs(f.book_total)} vs ${esc(f.other_source)} ${rs(f.other_total)}` : rs(f.amount)}</span></div>
      <p>${esc(f.summary)}</p>${f.diffs ? `<p class="small">${f.diffs.map((d) => `<span class="chip">${esc(d.text)}</span>`).join(" ")}</p>` : ""}
      <details><summary class="small">Proof (${(f.proofs || []).length})</summary>${proofs(f.proofs)}</details>
      <div class="row">${f.decision_by_owner ? `<span class="tag good">decided: ${esc(f.decision_by_owner.decision)}${f.decision_by_owner.proposal ? " → waiting in Daily Sync" : ""}</span>` :
        action.map(([d, l], i) => `<button class="${i ? "ghost" : "primary"} small" data-f="${f.id}" data-d="${d}">${esc(l)}</button>`).join("")}</div></div>`).join("");
  $$("#inslist button[data-f]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try { await api("POST", `/api/findings/${b.dataset.f}/decide`, { decision: b.dataset.d }); await loadInsights(); } catch (err) { alert(err.message); b.disabled = false; }
  }));
}
function renderCredit() {
  const rows = INS.credit || [];
  $("#inslist").innerHTML = `<p class="muted small">Score 0–100 computed in code from days-to-pay, overdue amount, promises kept or broken and credit-limit use. Click a row to see why. Showing the ${rows.length} customers with the most overdue.</p>
    <table class="tbl"><tr><th>Customer</th><th>Grade</th><th>Score</th><th>Udhaar</th><th>Overdue</th><th>Avg days to pay</th><th>Promises kept / broken</th></tr>
    ${rows.map((c, i) => `<tr class="crow" data-i="${i}" style="cursor:pointer"><td>${esc(c.party)}<br><span class="muted small">${esc(c.area || "")}</span></td>
      <td><span class="grade ${c.grade}">${c.grade}</span></td><td>${c.score}</td><td class="amt">${rs(c.outstanding)}</td><td class="amt">${rs(c.overdue)}${c.oldest_overdue_days ? `<br><span class="muted small">${c.oldest_overdue_days} din</span>` : ""}</td>
      <td>${c.avg_days_to_pay ?? "–"}</td><td>${c.promises.kept} / ${c.promises.broken}</td></tr>
      <tr class="hidden" id="why${i}"><td colspan="7"><ul class="small">${c.reasons.map((r) => `<li><b>${r.points > 0 ? "+" : ""}${r.points}</b> ${esc(r.text)}</li>`).join("")}</ul>
      ${c.promise_log.map((p) => `<div class="proof">${esc(p.status)} · said ${esc(p.said_on)}, due ${esc(p.due)}: ${esc(p.raw)}</div>`).join("")}</td></tr>`).join("")}</table>`;
  $$("#inslist .crow").forEach((r) => (r.onclick = () => $("#why" + r.dataset.i).classList.toggle("hidden")));
}

// ---------- udhaar recovery + morning report ----------
$("#mkdrafts").onclick = async () => {
  $("#mkdrafts").disabled = true;
  try { const d = await api("POST", "/api/recovery/drafts"); if (!d.drafts.length) alert("No new drafts: every overdue customer already has a recent reminder."); }
  catch (err) { alert(err.message); }
  $("#mkdrafts").disabled = false; loadRecovery();
};
async function loadRecovery() {
  const { items, outbox } = await api("GET", "/api/recovery");
  const open = items.filter((r) => r.status === "draft"), sent = items.filter((r) => r.status === "sent");
  $("#drafts").innerHTML = (open.length ? "" : `<p class="muted">No drafts waiting. Press "Draft reminders".</p>`) + open.map((r) => `
    <div class="find"><div class="planhead"><b>${esc(r.party)}</b><span><span class="grade ${r.grade || ""}">${esc(r.grade || "")}</span> <span class="tag ${r.kind === "followup" ? "warn" : ""}">${r.kind === "followup" ? "follow-up: promise missed" : "reminder"}</span></span></div>
      <p class="small muted">Udhaar ${rs(r.outstanding)} · overdue ${rs(r.overdue)} · ${esc((r.why || []).join(" · "))}</p>
      <textarea id="t${r.id}">${esc(r.text)}</textarea>
      <div class="row"><button class="primary small" data-r="${r.id}" data-d="approve">Approve &amp; send</button><button class="ghost small" data-r="${r.id}" data-d="reject">Reject</button></div></div>`).join("") +
    (sent.length ? `<h3>Sent: waiting for a reply</h3>` + sent.slice(0, 15).map((r) => `<div class="find"><b>${esc(r.party)}</b> <span class="muted small">${esc(r.sent_at)}</span>
      ${r.reply ? `<p class="small">Reply: “${esc(r.reply.text)}”</p>${r.reply_promise ? `<p><span class="tag ${r.reply_promise.status === "broken" ? "warn" : "good"}">promise ${esc(r.reply_promise.status)}</span> due ${esc(r.reply_promise.due)}${r.reply_promise.amount ? " · " + rs(r.reply_promise.amount) : ""}</p>` : `<p class="small muted">No promise found in the reply.</p>`}` :
      `<form class="replyf" data-r="${r.id}"><input placeholder="Customer reply (demo), e.g. Jumma ko 20000 de dunga"><button class="ghost small">Add reply</button></form>`}</div>`).join("") : "");
  $$("#drafts button[data-r]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try { await api("POST", `/api/recovery/${b.dataset.r}/decide`, { decision: b.dataset.d, text: $("#t" + b.dataset.r).value }); } catch (err) { alert(err.message); }
    loadRecovery();
  }));
  $$("#drafts .replyf").forEach((f) => (f.onsubmit = async (e) => {
    e.preventDefault(); const t = $("input", f).value.trim(); if (!t) return;
    try { await api("POST", `/api/recovery/${f.dataset.r}/reply`, { text: t }); } catch (err) { alert(err.message); }
    loadRecovery();
  }));
  $("#outbox").innerHTML = outbox.length ? outbox.slice(0, 12).map((m) => `<div class="prop done"><span class="tag">${esc(m.kind === "morning_report" ? "report → owner" : "to " + (m.to?.name || ""))}</span>
    <span class="muted small">${esc(m.at)} · ${esc(m.status)}</span><div class="small" style="white-space:pre-wrap">${esc(m.text.slice(0, 400))}</div></div>`).join("") : `<p class="muted small">Nothing sent yet.</p>`;
}
$("#reppreview").onclick = async () => { try { $("#report").textContent = (await api("GET", "/api/report/morning")).text; } catch (err) { $("#report").textContent = err.message; } };
$("#repsend").onclick = async () => { try { const d = await api("POST", "/api/report/morning/send"); $("#report").textContent = d.report.text; loadRecovery(); } catch (err) { alert(err.message); } };

// ---------- erps / audit ----------
function renderErps() {
  $("#erplist").innerHTML = ERPS.map((e) => {
    const on = e.connection === "connected";
    const form = e.self_hosted ? `<p class="small muted">Self-hosted demo ERP (managed by Zariya).</p>` :
      `<details ${on ? "" : "open"}><summary class="small">${on ? "Update credentials" : "Connect account"}</summary>
        <form class="connect" data-erp="${e.erp}">${(e.required_creds || []).map((f) =>
          `<label class="small">${esc(f)} <input name="${esc(f)}" type="${/secret|password|token|key/.test(f) ? "password" : "text"}" autocomplete="off"></label>`).join("")}
        <button type="submit">Connect</button> <span class="small result"></span>
        <p class="small muted">Credentials go straight to AWS Secrets Manager for this business; Zariya never shows them again.</p></form></details>`;
    return `<div class="erp">
    <div><b>${esc(e.display_name)}</b> <span class="tag ${e.tier === "deep" ? "good" : ""}">${esc(e.tier)}</span>
    <span class="tag ${on ? "good" : ""}">${on ? "✓ connected" : "○ " + esc(e.connection)}</span></div>
    <p class="small muted">${esc(e.status_note || "")}</p>
    <p class="small">${Object.entries(e.mapping || {}).map(([k, v]) => `<span class="chip">${esc(k)} → ${esc(v)}</span>`).join(" ")}</p>${form}</div>`;
  }).join("");
  $$("form.connect").forEach((f) => f.onsubmit = async (ev) => {
    ev.preventDefault();
    const out = f.querySelector(".result");
    const creds = Object.fromEntries([...new FormData(f)].filter(([, v]) => String(v).trim()));
    out.textContent = "Checking…";
    try {
      const r = await api("POST", `/api/erps/${f.dataset.erp}/connect`, { credentials: creds });
      out.textContent = r.connection === "connected" ? "✓ Connected" : r.missing ? `Missing: ${r.missing.join(", ")}` : `Error: ${(r.health || {}).error || r.connection}`;
      f.reset();
      await boot(); renderErps();
    } catch (err) { out.textContent = "Error: " + err.message; }
  });
}
async function loadAudit() {
  const { audit } = await api("GET", "/api/audit");
  $("#audit").innerHTML = `<tr><th>When (UTC)</th><th>Who</th><th>Action</th><th>Details</th></tr>` + audit.map((a) =>
    `<tr><td class="mono">${esc((a.at || "").replace("T", " ").slice(0, 19))}</td><td>${esc(a.actor)}</td><td><span class="tag">${esc(a.action)}</span></td><td class="small mono">${esc(JSON.stringify(a.detail)).slice(0, 220)}</td></tr>`).join("");
}

// ---------- start ----------
(async () => {
  $("#tenant").textContent = "";
  if (!KEY) return showLogin();
  try {
    await boot();
    const hp = new URLSearchParams(location.hash.slice(1)); // deep links: #tab=ask&q=...
    tab(hp.get("tab") || "migrate");
    if (hp.get("q")) { $("#q").value = hp.get("q"); $("#askform").requestSubmit(); }
  } catch { showLogin(); }
})();
