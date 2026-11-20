"use strict";
const $ = (s, r = document) => r.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  kids.flat().forEach(k => n.append(k));
  return n;
};
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmt = s => { s = Math.floor(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : String(m).padStart(2, "0")) + ":" + String(x).padStart(2, "0"); };

let token = localStorage.getItem("meetrec_token") || "";
let meetings = [], current = null, detail = null, tab = "summary";

// ---------- API ----------
async function api(path, opts = {}) {
  const headers = Object.assign({ Authorization: "Bearer " + token }, opts.headers || {});
  let body = opts.body;
  if (body && !(body instanceof FormData) && !(body instanceof Blob) && typeof body !== "string") {
    body = JSON.stringify(body); headers["Content-Type"] = "application/json";
  }
  const r = await fetch(path, { ...opts, headers, body });
  if (r.status === 401) { showLogin("Jeton refusé."); throw new Error("401"); }
  if (!r.ok) { let d = r.statusText; try { d = (await r.json()).detail || d; } catch {} throw new Error(d); }
  return r.headers.get("content-type")?.includes("json") ? r.json() : r;
}

// ---------- connexion ----------
function showLogin(msg = "") { $("#app").hidden = true; $("#login").hidden = false; $("#login-error").textContent = msg; }
$("#login-form").addEventListener("submit", async e => {
  e.preventDefault(); token = $("#token").value.trim();
  try { await api("/api/meetings"); localStorage.setItem("meetrec_token", token); start(); }
  catch (err) { if (err.message !== "401") $("#login-error").textContent = err.message; }
});
$("#logout").onclick = () => { localStorage.removeItem("meetrec_token"); token = ""; location.reload(); };

// ---------- liste ----------
async function loadList() {
  const q = $("#search").value.trim();
  meetings = await api("/api/meetings" + (q ? "?q=" + encodeURIComponent(q) : ""));
  const ul = $("#meetings"); ul.replaceChildren();
  $("#empty").hidden = meetings.length > 0 || !!q;
  for (const m of meetings) {
    const busy = m.percent != null, st = m.status === "error" ? "erreur" : busy ? `${m.percent} % · ${m.message}` : m.status === "recorded" ? "en attente" : "";
    const li = el("li", { className: m.id === current ? "on" : "" },
      el("strong", { textContent: m.title }),
      el("small", { className: m.status === "error" ? "st-error" : busy ? "st-busy" : "",
        textContent: new Date(m.started_at).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }) + " · " + fmt(m.duration) + (st ? " · " + st : "") }));
    li.onclick = () => select(m.id);
    ul.append(li);
  }
  const active = meetings.filter(m => m.percent != null).length;
  $("#jobs").hidden = !active; $("#jobs").textContent = active + " en traitement";
}
$("#search").addEventListener("input", () => loadList());

// ---------- détail ----------
async function select(id) {
  current = id; document.body.classList.add("detail"); $("#back").hidden = false;
  await loadDetail(true); loadList();
}
$("#back").onclick = () => { document.body.classList.remove("detail"); $("#back").hidden = true; };

function md(text) {
  const out = []; let list = false;
  const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*(.+?)\*/g, "<i>$1</i>");
  for (const raw of (text || "").split("\n")) {
    const line = raw.trim(), li = line.match(/^[-*]\s+(.*)/), h = line.match(/^#{1,4}\s+(.*)/);
    if (li) { if (!list) { out.push("<ul>"); list = true; } out.push("<li>" + inline(li[1]) + "</li>"); continue; }
    if (list) { out.push("</ul>"); list = false; }
    if (h) out.push("<h2>" + inline(h[1]) + "</h2>"); else if (line) out.push("<p>" + inline(line) + "</p>");
  }
  if (list) out.push("</ul>");
  return out.join("");
}

async function loadDetail(full = false) {
  if (current == null) return;
  let d; try { d = await api("/api/meetings/" + current); } catch { return; }
  detail = d;
  $("#no-selection").hidden = true; $("#detail").hidden = false;
  if (document.activeElement !== $("#title")) $("#title").value = d.title;
  const busy = d.percent != null;
  $("#info").textContent = new Date(d.started_at).toLocaleString("fr-FR") + " · durée " + fmt(d.duration) + (d.engine ? " · " + d.engine : "") + (d.error ? " · ⚠ " + d.error : "");
  $("#progress").hidden = !busy; if (busy) { $("#bar").style.width = d.percent + "%"; $("#progress-text").textContent = `Traitement ${d.percent} % — ${d.message}`; }
  for (const b of ["#redo-summary", "#redo-all", "#delete"]) $(b).disabled = busy;
  $("#dl-md").href = `/api/meetings/${d.id}/report.md?token=${encodeURIComponent(token)}`; $("#dl-md").download = d.title + ".md";
  $("#dl-docx").href = `/api/meetings/${d.id}/report.docx?token=${encodeURIComponent(token)}`; $("#dl-docx").download = d.title + ".docx";
  const player = $("#player"); player.hidden = !d.has_audio;
  const src = `/api/meetings/${d.id}/audio?token=${encodeURIComponent(token)}`;
  if (d.has_audio && !player.src.endsWith(src)) player.src = src;
  if (full || !busy) render(d);
}

function render(d) {
  let summary = d.summary_md || "*Pas encore de compte rendu.*";
  if (d.speaking_time.length > 1) summary += "\n\n## Temps de parole\n" + d.speaking_time.map(s => `- **${s.speaker}** — ${fmt(s.seconds)} (${Math.round(s.share * 100)} %)`).join("\n");
  if (d.markers.length) summary += "\n\n## Notes et marqueurs\n" + d.markers.map(k => `- **[${fmt(k.t)}]** ${k.text || "Marqueur"}`).join("\n");
  $("#tab-summary").innerHTML = md(summary);
  const t = $("#tab-transcript"); t.replaceChildren();
  if (!d.transcript.length) t.append(el("p", { className: "muted", textContent: "Pas encore de transcription." }));
  d.transcript.forEach((p, i) => {
    const row = el("div", { className: "para" }, el("span", { className: "ts", textContent: "[" + fmt(p.start) + "]" }), el("b", { textContent: p.speaker + " : " }), document.createTextNode(p.text));
    row.dataset.start = p.start; row.dataset.i = i;
    row.onclick = () => { const a = $("#player"); if (!a.hidden) { a.currentTime = p.start; a.play(); } };
    t.append(row);
  });
  const s = $("#tab-speakers"); s.replaceChildren();
  s.append(el("p", { className: "muted", textContent: "Donnez son nom à un locuteur : sa voix est mémorisée et reconnue dans les prochaines réunions." }));
  const table = el("table", {}, el("tr", {}, ...["Détecté", "Nom", "Temps de parole", "Voix"].map(h => el("th", { textContent: h }))));
  const talk = Object.fromEntries(d.speaking_time.map(x => [x.speaker, x]));
  for (const sp of d.speakers) {
    const input = el("input", { value: sp.name });
    input.onchange = async () => { const r = await api(`/api/meetings/${d.id}/speakers/${encodeURIComponent(sp.key)}`, { method: "PUT", body: { name: input.value } }); await loadDetail(true); if (r.memorized) $("#info").textContent += " · voix mémorisée"; };
    const x = talk[sp.name];
    table.append(el("tr", {}, el("td", { textContent: (sp.key.startsWith("mic") ? "Micro" : "Son du PC") + " · voix " + (parseInt(sp.key.split(":")[1]) + 1) }),
      el("td", {}, input), el("td", { textContent: x ? `${fmt(x.seconds)} (${Math.round(x.share * 100)} %)` : "—" }),
      el("td", { textContent: { memorized: "mémorisée", unknown: "inconnue", none: "—" }[sp.voice] })));
  }
  s.append(table);
}

document.querySelectorAll(".tabs button").forEach(b => b.onclick = () => {
  tab = b.dataset.tab;
  document.querySelectorAll(".tabs button").forEach(x => x.classList.toggle("on", x === b));
  for (const n of ["summary", "transcript", "speakers"]) $("#tab-" + n).hidden = n !== tab;
});
$("#player").addEventListener("timeupdate", () => {
  const t = $("#player").currentTime; let hit = null;
  document.querySelectorAll(".para").forEach(p => { if (+p.dataset.start <= t) hit = p; });
  document.querySelectorAll(".para.now").forEach(p => p.classList.remove("now"));
  if (hit) { hit.classList.add("now"); if (!$("#player").paused && tab === "transcript") hit.scrollIntoView({ block: "nearest" }); }
});
$("#title").onchange = async () => { await api("/api/meetings/" + current, { method: "PATCH", body: { title: $("#title").value } }); loadList(); };
$("#redo-summary").onclick = () => reprocess(true);
$("#redo-all").onclick = () => reprocess(false);
async function reprocess(summaryOnly) { try { await api(`/api/meetings/${current}/process`, { method: "POST", body: { summary_only: summaryOnly } }); } catch (e) { alert(e.message); } loadDetail(); loadList(); }
$("#delete").onclick = async () => {
  if (!confirm("Supprimer définitivement cette réunion, son audio et sa transcription ?")) return;
  await api("/api/meetings/" + current, { method: "DELETE" }); current = null; detail = null;
  $("#detail").hidden = true; $("#no-selection").hidden = false; $("#back").click(); loadList();
};

// ---------- enregistrement ----------
const rec = { media: null, chunks: [], t0: 0, timer: 0, stream: null, ctx: null, raf: 0, lock: null };
const dlg = $("#record-dialog");
$("#btn-record").onclick = () => { $("#rec-status").textContent = ""; $("#rec-start").hidden = false; $("#rec-stop").hidden = true; dlg.showModal(); };
$("#rec-close").onclick = () => { if (rec.media && rec.media.state !== "inactive" && !confirm("Abandonner l'enregistrement en cours ?")) return; cancelRecording(); dlg.close(); };

function drawMeter(analyser) {
  const c = $("#rec-meter"), g = c.getContext("2d"), data = new Uint8Array(analyser.fftSize);
  const tick = () => {
    analyser.getByteTimeDomainData(data); let peak = 0; for (const v of data) peak = Math.max(peak, Math.abs(v - 128) / 128);
    g.clearRect(0, 0, c.width, c.height); g.fillStyle = "#2e9e5b"; g.fillRect(0, 0, c.width * Math.min(1, Math.sqrt(peak)), c.height);
    rec.raf = requestAnimationFrame(tick);
  };
  tick();
}
$("#rec-start").onclick = async () => {
  try {
    rec.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: true } });
  } catch (e) { $("#rec-status").textContent = "Micro inaccessible : " + e.message + " (l'accès au micro exige HTTPS)."; return; }
  const type = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"].find(t => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || "";
  rec.media = new MediaRecorder(rec.stream, type ? { mimeType: type, audioBitsPerSecond: 64000 } : {});
  rec.chunks = []; rec.media.ondataavailable = e => e.data.size && rec.chunks.push(e.data);
  rec.media.start(5000); rec.t0 = Date.now();
  rec.ctx = new (window.AudioContext || window.webkitAudioContext)(); const an = rec.ctx.createAnalyser();
  rec.ctx.createMediaStreamSource(rec.stream).connect(an); drawMeter(an);
  try { rec.lock = await navigator.wakeLock?.request("screen"); } catch {}
  rec.timer = setInterval(() => $("#rec-timer").textContent = new Date(Date.now() - rec.t0).toISOString().substr(11, 8), 250);
  $("#rec-start").hidden = true; $("#rec-stop").hidden = false; $("#rec-status").textContent = "Enregistrement en cours — gardez cette page ouverte.";
};
function cancelRecording() {
  clearInterval(rec.timer); cancelAnimationFrame(rec.raf); rec.lock?.release?.(); rec.lock = null;
  try { rec.media?.state !== "inactive" && rec.media.stop(); } catch {}
  rec.stream?.getTracks().forEach(t => t.stop()); rec.ctx?.close?.(); rec.media = null; rec.stream = null;
}
$("#rec-stop").onclick = async () => {
  const media = rec.media, seconds = (Date.now() - rec.t0) / 1000;
  await new Promise(res => { media.onstop = res; media.stop(); });
  const blob = new Blob(rec.chunks, { type: media.mimeType || "audio/webm" });
  cancelRecording(); await submit(blob, "enregistrement." + (blob.type.includes("mp4") ? "m4a" : blob.type.includes("ogg") ? "ogg" : "webm"), seconds);
};
$("#rec-file").onchange = async e => { const f = e.target.files[0]; e.target.value = ""; if (f) await submit(f, f.name, 0); };
async function submit(blob, name, seconds) {
  $("#rec-status").textContent = "Envoi au serveur…";
  try {
    const { id } = await api("/api/meetings", { method: "POST", body: { started_at: new Date(Date.now() - seconds * 1000).toISOString().slice(0, 19) } });
    const form = new FormData(); form.append("file", blob, name);
    await api(`/api/meetings/${id}/upload`, { method: "POST", body: form });
    await api(`/api/meetings/${id}/process`, { method: "POST", body: { options: { diarize: $("#rec-diarize").checked } } });
    dlg.close(); await loadList(); select(id);
  } catch (e) { $("#rec-status").textContent = "Échec : " + e.message; $("#rec-start").hidden = false; $("#rec-stop").hidden = true; }
}

// ---------- réglages ----------
const SECTIONS = [
  ["Compte rendu et traduction", [
    ["llm_engine", "Moteur", "select", [["openai", "Fournisseur compatible OpenAI (OpenAI, OpenRouter, vLLM, Ollama…)"], ["claude", "Claude (API Anthropic)"], ["ollama", "Ollama (API native)"], ["hermes", "ChatGPT via Hermes (abonnement connecté sur ce serveur)"], ["none", "Aucun"]]],
    ["openai_base_url", "Adresse du fournisseur", "text", null, s => s.llm_engine === "openai"],
    ["openai_model", "Modèle", "text", null, s => s.llm_engine === "openai"],
    ["llm_api_key", "Clé API", "secret", null, s => s.llm_engine === "openai"],
    ["claude_model", "Modèle Claude", "text", null, s => s.llm_engine === "claude"],
    ["anthropic_api_key", "Clé API Anthropic", "secret", null, s => s.llm_engine === "claude"],
    ["ollama_url", "Adresse d'Ollama", "text", null, s => s.llm_engine === "ollama"],
    ["ollama_model", "Modèle Ollama", "text", null, s => s.llm_engine === "ollama"],
    ["hermes_reasoning", "Effort de raisonnement", "select", [["low", "faible"], ["medium", "moyen"], ["high", "élevé"]], s => s.llm_engine === "hermes"],
    ["llm_fast_model", "Modèle rapide (traduction, correction) — facultatif", "text", null, s => ["openai", "claude", "ollama"].includes(s.llm_engine)],
    ["llm_max_prompt_chars", "Taille maximale d'une demande (caractères)", "number", null, s => s.llm_engine !== "hermes" && s.llm_engine !== "none"],
    ["correct_transcript", "Corriger noms et sigles avant le compte rendu", "bool"],
    ["translate_english", "Traduire aussi l'anglais en français", "bool"],
  ]],
  ["Transcription", [
    ["languages", "Langues parlées", "text"],
    ["whisper_model", "Modèle Whisper", "select", [["large-v3-turbo", "large-v3-turbo"], ["large-v3", "large-v3"], ["medium", "medium"], ["small", "small"]]],
    ["whisper_device", "Calcul", "select", [["auto", "Automatique"], ["cuda", "GPU"], ["cpu", "Processeur"]]],
    ["darija_model", "Modèle darija (dossier sur le serveur)", "text"],
    ["diarize", "Séparer les voix par défaut", "bool"],
  ]],
  ["Worker GPU à la demande (facultatif)", [
    ["worker_url", "Adresse du worker", "text"],
    ["worker_token", "Jeton du worker", "secret"],
    ["worker_wake_url", "Adresse de démarrage (POST)", "text"],
    ["worker_stop_url", "Adresse d'arrêt (POST)", "text"],
    ["worker_hook", "En-tête Authorization des adresses ci-dessus", "secret"],
    ["worker_idle_minutes", "Arrêt après (minutes sans travail)", "number"],
  ]],
  ["Contexte et e-mail", [
    ["calendar_source", "Calendrier (lien iCal secret)", "secret"],
    ["email_enabled", "Envoyer le compte rendu par e-mail", "bool"],
    ["email_address", "Adresse Gmail", "text"],
    ["gmail_app_password", "Mot de passe d'application Gmail", "secret"],
  ]],
];
let settingsState = null;
async function openSettings() {
  settingsState = await api("/api/settings"); buildSettings(); $("#settings-msg").textContent = ""; await loadVoices(); $("#settings-dialog").showModal();
}
function buildSettings() {
  const root = $("#settings-fields"); root.replaceChildren();
  const values = () => Object.fromEntries(SECTIONS.flatMap(([, f]) => f).filter(f => f[2] !== "secret").map(([k]) => [k, readField(k)]));
  for (const [title, fields] of SECTIONS) {
    const fs = el("fieldset", {}, el("legend", { textContent: title }));
    for (const [key, label, type, options, showIf] of fields) {
      const wrap = el("div", { className: type === "bool" ? "field check" : "field" }); wrap.dataset.key = key;
      let input;
      if (type === "select") { input = el("select", {}, options.map(([v, l]) => el("option", { value: v, textContent: l }))); input.value = settingsState.settings[key]; }
      else if (type === "bool") { input = el("input", { type: "checkbox", checked: !!settingsState.settings[key] }); }
      else if (type === "secret") { input = el("input", { type: "password", placeholder: settingsState.secrets[key] ? "•••• enregistrée — laisser vide pour la garder" : "non renseignée", autocomplete: "off" }); }
      else { input = el("input", { type: type === "number" ? "number" : "text", value: settingsState.settings[key] ?? "" }); }
      input.id = "f-" + key; input.dataset.type = type;
      if (type === "bool") wrap.append(input, el("label", { textContent: label, htmlFor: input.id })); else wrap.append(el("label", { textContent: label, htmlFor: input.id }), input);
      if (type === "secret" && settingsState.secrets[key]) { const c = el("label", { className: "check" }, el("input", { type: "checkbox", id: "c-" + key }), "Effacer"); c.style.fontSize = "13px"; wrap.append(c); }
      wrap._showIf = showIf; fs.append(wrap);
      if (key === "llm_engine") input.addEventListener("change", refreshVisibility);
    }
    root.append(fs);
  }
  function refreshVisibility() {
    const s = { llm_engine: $("#f-llm_engine").value };
    root.querySelectorAll("[data-key]").forEach(w => { w.hidden = w._showIf ? !w._showIf(s) : false; });
  }
  refreshVisibility();
}
function readField(key) { const i = $("#f-" + key), t = i.dataset.type; return t === "bool" ? i.checked : t === "number" ? Number(i.value) : i.value; }
$("#btn-settings").onclick = openSettings;
$("#settings-close").onclick = () => $("#settings-dialog").close();
$("#settings-form").addEventListener("submit", async e => {
  e.preventDefault();
  const settings = {}, secrets = {}, clear = [];
  for (const [, fields] of SECTIONS) for (const [key, , type] of fields) {
    if (type === "secret") { const v = $("#f-" + key).value; if (v) secrets[key] = v; if ($("#c-" + key)?.checked) clear.push(key); }
    else settings[key] = readField(key);
  }
  try { await api("/api/settings", { method: "PUT", body: { settings, secrets, clear_secrets: clear } }); $("#settings-msg").textContent = "Réglages enregistrés."; settingsState = await api("/api/settings"); buildSettings(); }
  catch (err) { $("#settings-msg").textContent = "Échec : " + err.message; }
});
async function loadVoices() {
  const ul = $("#voices"); ul.replaceChildren(); const list = await api("/api/voices");
  if (!list.length) ul.append(el("li", { className: "muted", textContent: "Aucune voix mémorisée." }));
  for (const v of list) {
    const b = el("button", { type: "button", className: "danger", textContent: "Oublier" });
    b.onclick = async () => { if (confirm(`Oublier la voix de « ${v.name} » ?`)) { await api("/api/voices/" + v.id, { method: "DELETE" }); loadVoices(); } };
    ul.append(el("li", {}, el("span", { textContent: `${v.name} · ${v.samples} réunion(s)` }), b));
  }
}

// ---------- démarrage ----------
function start() {
  $("#login").hidden = true; $("#app").hidden = false;
  loadList(); setInterval(async () => {
    if (document.hidden) return;
    await loadList().catch(() => {});
    if (detail && (detail.percent != null || meetings.find(m => m.id === current)?.percent != null)) loadDetail();
  }, 2500);
}
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
if (token) api("/api/meetings").then(start).catch(() => showLogin()); else showLogin();
