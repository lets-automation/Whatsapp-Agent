"use strict";
/* Lets Automation · WhatsApp AI Agent workspace. Plain JS, no inline code (strict CSP). */
const $ = (id) => document.getElementById(id);
const S = {
  key: "", overview: null, view: "overview", days: 14,
  contacts: [], selected: null, detail: null, detailSig: "", profileSig: "",
  quick: [], filter: "all", search: "", draftSender: "sim-customer-01",
  bookingFilter: "all", templates: null, busy: false,
};
const STAGES = ["new", "contacted", "booked", "won", "lost"];
const STAGE_LABEL = {new: "New", contacted: "Contacted", booked: "Booked", won: "Won", lost: "Lost"};
const STATE_LABEL = {bot: "AI agent", human: "Team", stopped: "Stopped", idle: "Idle", expired: "Expired", capped: "Reply limit"};
const BOOKING_LABEL = {requested: "Requested", confirmed: "Confirmed", completed: "Completed", cancelled: "Cancelled"};
const LANG = {en: "English", hi: "Hindi", gu: "Gujarati"};
const ACTIVITY = {
  customer_human: "Customer asked for a person", customer_stop: "Customer sent STOP", admin_pause: "Team took over",
  admin_resume: "Handed back to the AI agent", admin_reset: "Session reset", admin_extend: "Session extended",
  handed_to_team: "AI agent handed over with a summary", booking_cancelled_by_customer: "Customer cancelled the visit",
  model_detected_human_request: "AI agent handed over to the team", manual_app_reply: "Team replied from the WhatsApp app",
  global_off: "All bots paused", uncertain_send_review_required: "Delivery needs review", interrupted_send_review_required: "Delivery needs review",
};
function activityLabel(action) {
  if (ACTIVITY[action]) return ACTIVITY[action];
  if (action.startsWith("reconcile_")) return action.endsWith("_not_sent") ? "Delivery marked not sent" : "Delivery marked sent";
  const m = /^(status|booking)_(\w+)$/.exec(action);
  if (m) return m[1] === "status" ? "Stage → " + (STAGE_LABEL[m[2]] || m[2]) : "Booking " + (BOOKING_LABEL[m[2]] || m[2]).toLowerCase();
  return action.replaceAll("_", " ");
}
const TITLES = {
  overview: ["Overview", "Conversations, leads and response times at a glance."],
  inbox: ["Inbox", "Live WhatsApp chats. Take over from the AI agent any time."],
  contacts: ["Contacts", "Everyone who has messaged your business."],
  leads: ["Leads", "Move each enquiry from new to won."],
  bookings: ["Bookings", "Visit and appointment requests captured by the AI agent."],
  reports: ["Reports", "What customers asked for, how fast they got answers, and which sales slipped away."],
  catalogue: ["Catalogue", "Products, services and approved prices the AI agent uses."],
  broadcasts: ["Broadcasts", "Plan campaigns to opted-in customers."],
  templates: ["Templates", "WhatsApp message templates for campaigns and reminders."],
  quick: ["Quick replies", "Saved answers your team can send in one click."],
  settings: ["Settings", "Knowledge packs, privacy and integrations."],
};
const SIM_PROMPTS = [["Hi", "Hi"], ["Products", "What products or services do you offer?"], ["Prices", "What are your prices?"], ["Book a visit", "I'd like to visit your showroom on Saturday"], ["हिंदी", "हिंदी में बात करें"], ["Human", "HUMAN"]];
const SAMPLE_TEMPLATES = [
  {name: "welcome_new_customer", category: "Utility", language: "English", body: "Hi {{1}}, thanks for contacting us! Reply to this message any time to chat with our team."},
  {name: "appointment_reminder", category: "Utility", language: "English", body: "Hi {{1}}, a reminder of your visit on {{2}} at {{3}}. Reply YES to confirm or CHANGE to reschedule."},
  {name: "new_arrivals", category: "Marketing", language: "English", body: "Hi {{1}}, our new collection has arrived! Reply SHOW to see the highlights or VISIT to book a time."},
  {name: "enquiry_follow_up", category: "Marketing", language: "English", body: "Hi {{1}}, just checking in about your enquiry. Would you like us to share a few more options?"},
  {name: "order_ready", category: "Utility", language: "English", body: "Hi {{1}}, your order {{2}} is ready for pickup. See you soon!"},
  {name: "feedback_request", category: "Marketing", language: "English", body: "Hi {{1}}, thank you for visiting us! How was your experience? Reply with a number from 1 to 5."},
];

/* ------------------------------------------------------------ helpers */
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
}
// Text, a product photo sent by the assistant, or a note about a customer attachment.
function fillBubble(bubble, m) {
  if (m.media) {
    const img = el("img", "bubble-photo"); img.alt = m.text; img.loading = "lazy";
    img.src = m.media.startsWith("https://") ? m.media : "/photos/" + m.media;
    bubble.append(img, el("span", null, m.text));
  } else bubble.textContent = m.message_type === "text" ? m.text : "[" + m.message_type + " attachment]";
  return bubble;
}
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { t.hidden = true; }, 5000);
}
async function api(path, {method, body, raw} = {}) {
  const m = method || (body === undefined ? "GET" : "POST");
  const res = await fetch(path, {
    method: m, cache: "no-store",
    headers: {Authorization: "Bearer " + S.key, ...(body === undefined ? {} : {"Content-Type": "application/json"})},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = "The request could not be completed.";
    try { const d = await res.json(); if (typeof d.detail === "string") detail = d.detail; } catch (_) { /* keep default */ }
    throw new Error(detail);
  }
  return raw ? res : res.json();
}
function ago(ts) {
  if (!ts) return "—";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + "m ago";
  if (s < 86400) return Math.floor(s / 3600) + "h ago";
  if (s < 7 * 86400) return Math.floor(s / 86400) + "d ago";
  return new Date(ts * 1000).toLocaleDateString();
}
function when(ts) { return ts ? new Date(ts * 1000).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : "—"; }
function duration(sec) {
  if (sec === null || sec === undefined) return "—";
  if (sec < 60) return Math.round(sec) + "s";
  if (sec < 3600) return Math.round(sec / 60) + "m";
  return (sec / 3600).toFixed(1) + "h";
}
function displayName(c) { const id = String(c.whatsapp_id); return c.name || c.business || (id.startsWith("sim-") ? "Rehearsal " + id.slice(4) : "+" + id); }
function initials(name) { return name.replace(/[^\p{L}\p{N} ]/gu, "").trim().split(/\s+/).map(w => w[0]).join("").slice(0, 2).toUpperCase() || "?"; }
function stateOf(c) {
  if (c.state === "bot" && c.expires_at * 1000 <= Date.now()) return "expired";
  if (c.state === "bot" && S.overview && c.reply_count >= S.overview.reply_cap) return "capped";
  return c.state;
}
function pill(text, cls) { return el("span", "pill " + (cls || ""), text); }
function stagePill(stage) { return pill(STAGE_LABEL[stage] || stage, "stage-" + stage); }
function tagChips(tags) { const w = el("span", "tags"); for (const t of tags || []) w.append(el("span", "tag", t)); return w; }
function empty(text) { return el("p", "empty", text); }
function clear(node, ...children) { node.replaceChildren(...children); return node; }

/* ------------------------------------------------------------ shell */
async function loadOverview() {
  const o = await api("/api/overview");
  S.overview = o;
  const sim = o.mode === "simulator";
  $("mode-badge").textContent = sim ? "Rehearsal mode" : "WhatsApp connected";
  $("mode-badge").className = "pill " + (sim ? "warn" : "ok");
  $("ai-badge").textContent = o.ai === "mock" ? "Offline AI" : "AI: " + o.model;
  $("global-toggle").textContent = o.stats.automation_enabled ? "Pause all bots" : "Resume AI replies";
  $("global-toggle").classList.toggle("danger", o.stats.automation_enabled);
  const alert = $("alert");
  const issues = [];
  if (!o.stats.automation_enabled) issues.push("All AI replies are paused. Your team can still reply from the inbox.");
  if (o.worker_error) issues.push("Message processing needs attention: " + o.worker_error + ".");
  if (o.stats.uncertain) issues.push(o.stats.uncertain + " message(s) have an uncertain delivery. Open the chat to review.");
  alert.hidden = !issues.length; alert.textContent = issues.join(" ");
  renderSimPrompts(o.sample_prompts && o.sample_prompts.length ? o.sample_prompts : SIM_PROMPTS);
  $("new-sim").hidden = !sim; $("sim-prompts").hidden = !sim;
  $("speaker").querySelector('[value="customer"]').hidden = !sim;
  if (!sim && $("speaker").value === "customer") $("speaker").value = "team";
  $("footer-sync").textContent = "Updated " + new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
}
async function loadContacts() {
  S.contacts = await api("/api/crm/contacts");
  const waiting = S.contacts.filter(c => c.last_direction === "incoming" && c.state === "human").length;
  $("nav-inbox-count").hidden = !waiting; $("nav-inbox-count").textContent = waiting;
  const open = S.contacts.filter(c => c.booking_state === "requested").length;
  $("nav-bookings-count").hidden = !open; $("nav-bookings-count").textContent = open;
}
function renderSimPrompts(prompts) {
  const box = $("sim-prompts"), sig = JSON.stringify(prompts);
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  clear(box, el("span", "tiny muted", "Try as customer:"), ...prompts.map(([label, text]) => {
    const b = el("button", "chip", label); b.type = "button"; b.title = text;
    b.addEventListener("click", () => { $("speaker").value = "customer"; send(text); }); return b;
  }));
}
function renderDomains(packs) {
  const active = packs.find(p => p.active);
  $("foot-pack").textContent = active ? active.label : "Knowledge pack";
  clear($("domain-select"), ...packs.filter(p => !p.error).map(p => { const o = el("option", null, p.label); o.value = p.id; o.selected = p.active; return o; }));
}
async function activateDomain(id) {
  try {
    const r = await api("/api/packs/activate", {body: {id}});
    toast("Active demo: " + r.label + ". AI chats start fresh in this domain.");
    S.detailSig = ""; S.profileSig = "";
  } catch (e) { toast(e.message); }
  try { renderDomains((await api("/api/workspace")).packs); } catch (e) { toast(e.message); }
  await refresh(true);
}
async function setView(view) {
  S.view = view;
  document.querySelectorAll(".view").forEach(v => { v.hidden = v.id !== "view-" + view; });
  document.querySelectorAll(".nav").forEach(n => n.classList.toggle("on", n.dataset.view === view));
  $("page-title").textContent = TITLES[view][0]; $("page-sub").textContent = TITLES[view][1];
  await refresh(true);
}
async function refresh(full = false) {
  if (!S.key || S.busy) return;
  S.busy = true;
  try {
    await Promise.all([loadOverview(), loadContacts()]);
    const v = S.view;
    if (v === "overview" && (full || tick % 5 === 0)) await renderOverview();
    if (v === "inbox") await renderInbox();
    const typing = document.activeElement && document.activeElement.closest("#view-" + v) && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
    if (v === "contacts" && (full || (tick % 3 === 0 && !typing))) renderContacts();
    if (v === "leads" && (full || (tick % 3 === 0 && !typing))) renderLeads();
    if (v === "bookings" && (full || (tick % 3 === 0 && !S.rescheduling))) await renderBookings();
    if (v === "reports" && full) await renderReports();
    if (v === "catalogue" && full) await renderCatalogue();
    if (v === "broadcasts" && full) renderBroadcasts();
    if (v === "templates" && full) renderTemplates();
    if (v === "quick" && full) await renderQuick();
    if (v === "settings" && full) await renderSettings();
  } catch (e) { toast(e.message); } finally { S.busy = false; }
}

/* ------------------------------------------------------------ overview */
async function renderOverview() {
  const a = await api("/api/analytics?days=" + S.days);
  const t = a.totals, r = a.reply_time;
  const kpis = [
    ["Conversations", t.conversations, t.new_contacts + " new in " + a.days + " days"],
    ["Customer messages", t.incoming, (t.bot + t.team) + " replies sent"],
    ["Avg. reply time", duration(r.average_seconds), r.within_minute === null ? "No replies yet" : r.within_minute + "% within 1 minute"],
    ["Leads captured", t.leads, (a.pipeline.won || 0) + " won · " + (a.pipeline.booked || 0) + " booked"],
    ["Booking requests", t.bookings, t.bookings_open + " waiting for confirmation"],
    ["Human takeovers", t.takeovers, "Team stepped in"],
    ["AI replies", t.bot, a.ai.calls ? a.ai.calls + " AI calls · " + (a.ai.latency_ms / 1000).toFixed(1) + "s avg" : "No AI calls yet"],
    ["Team replies", t.team, "Sent from the inbox"],
  ];
  clear($("kpis"), ...kpis.map(([label, value, sub]) => {
    const k = el("div", "kpi"); k.append(el("span", "kpi-label", label), el("strong", null, String(value)), el("small", null, sub)); return k;
  }));
  // Stacked bar chart (SVG) of messages per day.
  const box = $("chart-messages"), W = 560, H = 190, pad = 22;
  const max = Math.max(1, ...a.per_day.map(d => d.incoming + d.bot + d.team));
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg"); svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "svg-chart");
  const bw = (W - pad) / a.per_day.length;
  a.per_day.forEach((d, i) => {
    let y = H - pad;
    for (const [key, cls] of [["incoming", "in"], ["bot", "bot"], ["team", "team"]]) {
      const h = (d[key] / max) * (H - pad - 10);
      if (h > 0) {
        const rect = document.createElementNS(ns, "rect");
        rect.setAttribute("x", pad + i * bw + bw * 0.18); rect.setAttribute("width", bw * 0.64);
        rect.setAttribute("y", y - h); rect.setAttribute("height", h); rect.setAttribute("rx", 2); rect.setAttribute("class", "bar-" + cls);
        const title = document.createElementNS(ns, "title"); title.textContent = `${d.date}: ${d[key]} ${key === "incoming" ? "customer" : key}`; rect.append(title);
        svg.append(rect); y -= h;
      }
    }
    if (a.per_day.length <= 14 || i % 3 === 0) {
      const label = document.createElementNS(ns, "text");
      label.setAttribute("x", pad + i * bw + bw / 2); label.setAttribute("y", H - 6); label.setAttribute("class", "axis");
      label.textContent = d.date.slice(8) + "/" + d.date.slice(5, 7); svg.append(label);
    }
  });
  const maxLabel = document.createElementNS(ns, "text"); maxLabel.setAttribute("x", 0); maxLabel.setAttribute("y", 14); maxLabel.setAttribute("class", "axis start"); maxLabel.textContent = max; svg.append(maxLabel);
  clear(box, svg);
  hbars($("chart-pipeline"), STAGES.map(s => [STAGE_LABEL[s], a.pipeline[s] || 0, "stage-" + s]));
  hbars($("chart-topics"), a.topics.map(x => [x.topic, x.count, "topic"]), "No customer questions yet.");
  clear($("top-messages"), ...(a.top_messages.length ? a.top_messages.map(m => { const li = el("li"); li.append(el("span", null, "“" + m.text + "”"), el("b", null, "×" + m.count)); return li; }) : [empty("Repeated questions will appear here.")]));
}
function hbars(node, rows, emptyText) {
  const max = Math.max(1, ...rows.map(r => r[1]));
  if (!rows.length || rows.every(r => !r[1])) { if (emptyText) return clear(node, empty(emptyText)); }
  clear(node, ...rows.map(([label, n, cls]) => {
    const row = el("div", "hbar"), track = el("div", "track"), fill = el("div", "fill " + cls);
    fill.style.width = Math.max(2, (n / max) * 100) + "%";
    track.append(fill); row.append(el("span", "hbar-label", label), track, el("b", null, String(n))); return row;
  }));
}

/* ------------------------------------------------------------ inbox */
function filteredInbox() {
  const q = S.search.trim().toLowerCase();
  return S.contacts.filter(c => {
    const st = stateOf(c);
    if (S.filter === "bot" && st !== "bot") return false;
    if (S.filter === "human" && st !== "human") return false;
    if (S.filter === "waiting" && c.last_direction !== "incoming") return false;
    if (!q) return true;
    return [c.name, c.business, c.whatsapp_id, c.preview, ...(c.tags || [])].some(v => v && String(v).toLowerCase().includes(q));
  });
}
async function renderInbox() {
  const list = filteredInbox();
  clear($("inbox-list"), ...(list.length ? list.map(c => {
    const b = el("button", "conv" + (c.id === S.selected ? " on" : "")), name = displayName(c), st = stateOf(c);
    const body = el("div", "conv-body"), top = el("div", "conv-top");
    top.append(el("strong", null, name), el("span", "tiny muted", ago(c.last_activity)));
    const bottom = el("div", "conv-bottom");
    bottom.append(el("span", "preview", (c.last_direction === "incoming" ? "" : "↩ ") + (c.preview || "New conversation")));
    const meta = el("div", "conv-meta"); meta.append(pill(STATE_LABEL[st] || st, "state-" + st), stagePill(c.status));
    if (c.last_direction === "incoming" && st === "human") meta.append(pill("Waiting", "warn"));
    body.append(top, bottom, meta);
    b.append(el("span", "avatar", initials(name)), body);
    b.addEventListener("click", () => selectChat(c.id));
    return b;
  }) : [empty(S.contacts.length ? "No conversations match." : "No conversations yet. When a customer messages your WhatsApp number it appears here.")]));
  if (S.selected) {
    const [detail, contact] = await Promise.all([api("/api/conversations/" + S.selected), api("/api/crm/contacts/" + S.selected)]);
    renderChat(detail, contact);
    renderProfile($("profile"), contact, detail, true);
  }
}
async function selectChat(id) { S.selected = id; S.detailSig = ""; S.profileSig = ""; await refresh(); const m = $("messages"); m.scrollTop = m.scrollHeight; }
function renderChat(detail, c) {
  S.detail = detail;
  const name = displayName(c), st = stateOf(c);
  $("chat-title").textContent = name; $("chat-avatar").textContent = initials(name);
  $("chat-sub").textContent = c.whatsapp_id + " · " + (LANG[c.language] || c.language) + " · " + c.reply_count + "/" + S.overview.reply_cap + " AI replies this session";
  $("chat-state").hidden = false; $("chat-state").textContent = STATE_LABEL[st] || st; $("chat-state").className = "pill state-" + st;
  $("chat-actions").hidden = false;
  $("btn-takeover").hidden = st === "human"; $("btn-handback").hidden = st !== "human";
  $("composer-hint").textContent = $("speaker").value === "team" ? (st === "human" ? "You're handling this chat." : "Sending pauses the AI agent for this chat.") : "Simulated customer message";
  const sig = JSON.stringify(detail.messages);
  if (sig === S.detailSig) return;
  S.detailSig = sig;
  const box = $("messages"), near = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  if (!detail.messages.length) return clear(box, empty("No messages yet."));
  let lastDay = "";
  const nodes = [];
  for (const m of detail.messages) {
    const day = new Date(m.created_at * 1000).toDateString();
    if (day !== lastDay) { nodes.push(el("div", "day", new Date(m.created_at * 1000).toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"}))); lastDay = day; }
    const who = m.direction === "incoming" ? "in" : m.direction === "manual" ? "team" : "bot";
    const row = el("div", "msg " + who), bubble = el("div", "bubble");
    fillBubble(bubble, m);
    const meta = el("div", "msg-meta");
    meta.textContent = (who === "in" ? "Customer" : who === "team" ? "Team" : "AI agent") + " · " + new Date(m.created_at * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) + (m.delivery ? " · " + m.delivery + (m.error ? " (" + m.error.replaceAll("_", " ") + ")" : "") : "");
    row.append(bubble, meta);
    if (m.delivery === "unknown") {
      const act = el("div", "resolve"); act.append(el("small", "muted", "Delivery uncertain: check WhatsApp, then record the outcome."));
      for (const [outcome, label] of [["sent", "Mark sent"], ["not_sent", "Mark not sent"]]) {
        const btn = el("button", "btn small ghost", label);
        btn.addEventListener("click", async () => { try { await api("/api/outbox/" + m.outbox_id + "/resolve", {body: {outcome}}); toast("Recorded. The chat stays with your team."); await refresh(); } catch (e) { toast(e.message); } });
        act.append(btn);
      }
      row.append(act);
    }
    nodes.push(row);
  }
  clear(box, ...nodes);
  if (near) box.scrollTop = box.scrollHeight;
}
function field(label, value) { const d = el("div", "field"); d.append(el("span", null, label), el("b", value ? "" : "muted", value || "—")); return d; }
function renderProfile(node, c, detail, live) {
  const sig = JSON.stringify([c, detail ? detail.lead : null, detail ? detail.audit : null]);
  if (live && (sig === S.profileSig || node.contains(document.activeElement))) return;
  if (live) S.profileSig = sig;
  const lead = (detail && detail.lead) || {};
  const head = el("div", "profile-head"), name = displayName(c);
  head.append(el("span", "avatar lg", initials(name)), el("h3", null, name), el("p", "tiny muted", c.whatsapp_id + " · " + (LANG[c.language] || c.language)));
  // Stage
  const stage = el("select", "stage-select"); stage.setAttribute("aria-label", "Lead stage");
  for (const s of STAGES) { const o = el("option", null, STAGE_LABEL[s]); o.value = s; o.selected = s === c.status; stage.append(o); }
  stage.addEventListener("change", () => saveCrm(c.id, {status: stage.value}, "Stage updated."));
  // Tags
  const tags = el("div", "tag-edit");
  for (const t of c.tags) {
    const chip = el("span", "tag", t), x = el("button", "tag-x", "×"); x.setAttribute("aria-label", "Remove tag " + t);
    x.addEventListener("click", () => saveCrm(c.id, {tags: c.tags.filter(v => v !== t)}, "Tag removed."));
    chip.append(x); tags.append(chip);
  }
  const tagInput = el("input", "tag-input"); tagInput.placeholder = "+ tag"; tagInput.maxLength = 24;
  tagInput.addEventListener("keydown", e => { if (e.key === "Enter" && tagInput.value.trim()) { e.preventDefault(); saveCrm(c.id, {tags: [...c.tags, tagInput.value.trim()]}, "Tag added."); } });
  tags.append(tagInput);
  const section = (title, ...kids) => { const s = el("div", "p-section"); s.append(el("h4", null, title), ...kids); return s; };
  const parts = [head, section("Lead stage", stage), section("Tags", tags)];
  if (c.booking_state) {
    const b = el("div", "booking-box");
    const visit = visitText({...c, timeline: lead.timeline});
    b.append(pill(BOOKING_LABEL[c.booking_state], "book-" + c.booking_state), el("p", "tiny", visit ? (visitDate(c) ? "Visit: " : "Preferred: ") + visit : "No day or time given yet"));
    b.append(bookingActions(c, c.id, el("div", "row gap wrap"))); parts.push(section("Booking", b));
  }
  const q = c.enquiry;
  if (q && q.summary) { const box = el("div", "handover"); box.textContent = q.summary; parts.push(section("Handover summary", box)); }
  if (q && (q.wants.length || q.shown.length)) {
    const need = el("div", "fields");
    for (const w of q.wants) need.append(field(w.label, w.value));
    if (q.shown.length) need.append(field("Shown", q.shown.join(", ")));
    parts.push(section("Requirement", need));
  }
  const facts = el("div", "fields");
  for (const [k, label] of [["name", "Name"], ["service_interest", "Interested in"], ["budget", "Budget"], ["timeline", "Timeline"], ["email", "Email"], ["business", "Business"], ["problem", "Need"]]) if (lead[k] || ["name", "service_interest", "budget"].includes(k)) facts.append(field(label, lead[k]));
  parts.push(section("Captured by the AI agent", facts));
  const notes = el("textarea", "notes"); notes.rows = 4; notes.maxLength = 2000; notes.placeholder = "Private team notes…"; notes.value = c.notes || "";
  const saveNotes = el("button", "btn small", "Save notes"); saveNotes.addEventListener("click", () => saveCrm(c.id, {notes: notes.value}, "Notes saved."));
  parts.push(section("Notes", notes, saveNotes));
  if (detail && detail.audit && detail.audit.length) {
    const log = el("ul", "activity");
    for (const a of detail.audit.slice(0, 8)) { const li = el("li"); li.append(el("span", null, activityLabel(a.action)), el("small", "muted", ago(a.created_at))); log.append(li); }
    parts.push(section("Activity", log));
  }
  clear(node, ...parts);
}
async function saveCrm(id, body, msg) {
  try { await api("/api/crm/contacts/" + id, {body}); S.profileSig = ""; toast(msg); await refresh(true); if (!$("drawer").hidden) openDrawer(id); } catch (e) { toast(e.message); }
}
async function control(action) {
  if (!S.selected) return;
  try { await api("/api/conversations/" + S.selected + "/control", {body: {action}}); toast({pause: "You've taken over. The AI agent is paused for this chat.", resume: "Handed back to the AI agent.", extend: "Session extended.", reset: "Fresh session started."}[action]); await refresh(); } catch (e) { toast(e.message); }
}
async function send(text) {
  text = text.trim(); if (!text) return;
  $("send").disabled = true;
  try {
    if ($("speaker").value === "customer") {
      const sender = (S.detail && S.selected && S.detail.contact.whatsapp_id.startsWith("sim-")) ? S.detail.contact.whatsapp_id : S.draftSender;
      const r = await api("/api/simulate", {body: {sender, text}}); S.selected = r.contact_id;
    } else {
      if (!S.selected) throw new Error("Select a conversation first.");
      const c = S.contacts.find(x => x.id === S.selected);
      if (c && c.state !== "human") { await api("/api/conversations/" + S.selected + "/control", {body: {action: "pause"}}); toast("AI agent paused. You're handling this chat."); }
      await api("/api/conversations/" + S.selected + "/reply", {body: {text}});
    }
    $("message-input").value = ""; S.detailSig = "";
    await refresh();
  } catch (e) { toast(e.message); } finally { $("send").disabled = false; $("message-input").focus(); }
}
function renderQuickMenu() {
  const menu = $("qr-menu");
  clear(menu, ...(S.quick.length ? S.quick.map(q => {
    const b = el("button", "qr-item"); b.type = "button"; b.append(el("strong", null, q.title), el("span", null, q.text));
    b.addEventListener("click", () => { const i = $("message-input"); i.value = (i.value ? i.value + " " : "") + q.text; menu.hidden = true; $("speaker").value = "team"; i.focus(); });
    return b;
  }) : [empty("No quick replies yet. Add them under Quick replies.")]));
}

/* ------------------------------------------------------------ contacts */
function renderContacts() {
  const q = $("contacts-search").value.trim().toLowerCase();
  const rows = S.contacts.filter(c => !q || [c.name, c.business, c.whatsapp_id, ...(c.tags || [])].some(v => v && String(v).toLowerCase().includes(q)));
  $("contacts-count").textContent = rows.length + " of " + S.contacts.length + " contacts";
  clear($("contacts-table"), ...(rows.length ? rows.map(c => {
    const tr = el("tr", "clickable"), who = el("td"), name = displayName(c);
    const id = el("div", "who"); id.append(el("span", "avatar sm", initials(name)), el("div")); id.lastChild.append(el("strong", null, name), el("small", "muted", c.whatsapp_id)); who.append(id);
    const tagsTd = el("td"); tagsTd.append(tagChips(c.tags));
    const stageTd = el("td"); stageTd.append(stagePill(c.status));
    tr.append(who, el("td", null, LANG[c.language] || c.language), stageTd, tagsTd, el("td", null, String(c.message_count)), el("td", null, ago(c.last_activity)));
    tr.addEventListener("click", () => openDrawer(c.id));
    return tr;
  }) : [emptyRow(6, "No contacts yet.")]));
}
function emptyRow(cols, text) { const tr = el("tr"), td = el("td", "empty", text); td.colSpan = cols; tr.append(td); return tr; }
async function openDrawer(id) {
  try {
    const [c, detail] = await Promise.all([api("/api/crm/contacts/" + id), api("/api/conversations/" + id)]);
    const body = $("drawer-body"), profile = el("div", "drawer-profile"), history = el("div", "drawer-history");
    renderProfile(profile, c, detail, false);
    history.append(el("h4", null, "Chat history (" + detail.messages.length + ")"));
    for (const m of detail.messages.slice(-40)) {
      const who = m.direction === "incoming" ? "in" : m.direction === "manual" ? "team" : "bot";
      const row = el("div", "msg " + who); row.append(fillBubble(el("div", "bubble"), m), el("div", "msg-meta", when(m.created_at)));
      history.append(row);
    }
    const open = el("button", "btn primary", "Open in inbox"); open.addEventListener("click", () => { closeDrawer(); S.selected = id; S.detailSig = ""; S.profileSig = ""; setView("inbox"); });
    clear(body, profile, open, history);
    $("drawer").hidden = false;
  } catch (e) { toast(e.message); }
}
function closeDrawer() { $("drawer").hidden = true; }

/* ------------------------------------------------------------ leads board */
function renderLeads() {
  const q = $("leads-search").value.trim().toLowerCase(), tag = $("leads-tag").value;
  const allTags = [...new Set(S.contacts.flatMap(c => c.tags))].sort();
  const sel = $("leads-tag"), current = sel.value;
  clear(sel, el("option", null, "All tags")); sel.firstChild.value = "";
  for (const t of allTags) { const o = el("option", null, t); o.value = t; o.selected = t === current; sel.append(o); }
  const rows = S.contacts.filter(c => (!tag || c.tags.includes(tag)) && (!q || [c.name, c.business, c.whatsapp_id, c.service_interest, c.preview].some(v => v && String(v).toLowerCase().includes(q))));
  clear($("board"), ...STAGES.map(stage => {
    const col = el("div", "column"), items = rows.filter(c => c.status === stage);
    const head = el("div", "col-head"); head.append(stagePill(stage), el("span", "tiny muted", String(items.length)));
    col.append(head);
    if (!items.length) col.append(el("p", "col-empty", "—"));
    for (const c of items) {
      const card = el("div", "lead-card"), name = displayName(c);
      const top = el("div", "row between"); top.append(el("strong", null, name), el("span", "tiny muted", ago(c.last_activity)));
      card.append(top);
      if (c.service_interest) card.append(el("p", "tiny", "Interested in: " + c.service_interest));
      if (c.budget) card.append(el("p", "tiny", "Budget: " + c.budget));
      if (c.booking_state) card.append(pill("Visit " + BOOKING_LABEL[c.booking_state].toLowerCase(), "book-" + c.booking_state));
      card.append(tagChips(c.tags));
      const foot = el("div", "row between"), move = el("select", "mini-select"); move.setAttribute("aria-label", "Move to stage");
      for (const s of STAGES) { const o = el("option", null, "→ " + STAGE_LABEL[s]); o.value = s; o.selected = s === c.status; move.append(o); }
      move.addEventListener("change", () => saveCrm(c.id, {status: move.value}, "Moved to " + STAGE_LABEL[move.value] + "."));
      const view = el("button", "btn small ghost", "Open"); view.addEventListener("click", () => openDrawer(c.id));
      foot.append(move, view); card.append(foot); col.append(card);
    }
    return col;
  }));
}

/* ------------------------------------------------------------ bookings */
function visitDate(b) {
  if (!b.visit_date || !b.visit_time) return null;
  const [y, m, d] = b.visit_date.split("-").map(Number), [hh, mm] = b.visit_time.split(":").map(Number);
  return new Date(y, m - 1, d, hh, mm);
}
function visitText(b) {
  const at = visitDate(b);
  if (!at) return b.preferred_time || b.timeline || "";
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((new Date(at.getFullYear(), at.getMonth(), at.getDate()) - today) / 86400000);
  const day = days === 0 ? "Today" : days === 1 ? "Tomorrow" : days === -1 ? "Yesterday" : at.toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"});
  return day + ", " + at.toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
}
function prefCell(b) {
  const td = el("td"), text = visitText(b);
  td.append(el(visitDate(b) ? "strong" : "span", text ? null : "muted", text || "Not given"));
  if (b.preferred_excerpt) td.title = "Customer wrote: " + b.preferred_excerpt;
  return td;
}
function rescheduleForm(b, done) {
  const f = el("form", "reschedule"), d = el("input"), t = el("input");
  d.type = "date"; d.required = true; t.type = "time"; t.required = true; t.step = 900;
  const at = visitDate(b) || new Date(Date.now() + 86400000);
  d.value = at.getFullYear() + "-" + String(at.getMonth() + 1).padStart(2, "0") + "-" + String(at.getDate()).padStart(2, "0");
  t.value = visitDate(b) ? b.visit_time : (S.hours ? S.hours.open : "11:00");
  const save = el("button", "btn small primary", "Save"), cancel = el("button", "btn small ghost", "Back");
  save.type = "submit"; cancel.type = "button";
  cancel.addEventListener("click", () => { S.rescheduling = false; done(); });
  f.addEventListener("submit", async e => {
    e.preventDefault();
    try {
      const r = await api("/api/bookings/" + b.contact_id + "/reschedule", {body: {date: d.value, time: t.value}});
      S.rescheduling = false; S.profileSig = "";
      toast("Visit moved to " + r.preferred_time + ". Let the customer know from the inbox.");
      await refresh(true); if (!$("drawer").hidden) openDrawer(b.contact_id);
    } catch (err) { toast(err.message); }
  });
  f.append(d, t, save, cancel);
  return f;
}
function bookingActions(b, id, holder) {
  const make = () => {
    clear(holder);
    if (b.booking_state !== "confirmed") { const c = el("button", "btn small ghost", "Confirm"); c.addEventListener("click", () => saveCrm(id, {booking_state: "confirmed"}, "Booking confirmed.")); holder.append(c); }
    const r = el("button", "btn small ghost", "Reschedule");
    r.addEventListener("click", () => { S.rescheduling = true; clear(holder, rescheduleForm({...b, contact_id: id}, make)); });
    holder.append(r);
    for (const [state, label] of [["completed", "Done"], ["cancelled", "Cancel"]]) {
      if (state === b.booking_state) continue;
      const btn = el("button", "btn small ghost", label); btn.addEventListener("click", () => saveCrm(id, {booking_state: state}, "Booking " + BOOKING_LABEL[state].toLowerCase() + ".")); holder.append(btn);
    }
  };
  make();
  return holder;
}

async function renderBookings() {
  const order = {confirmed: 0, requested: 1, completed: 2, cancelled: 3};
  const rows = (await api("/api/bookings")).filter(b => S.bookingFilter === "all" || b.booking_state === S.bookingFilter)
    .sort((a, b) => (order[a.booking_state] - order[b.booking_state]) || ((visitDate(a) || Infinity) - (visitDate(b) || Infinity)));
  clear($("bookings-table"), ...(rows.length ? rows.map(b => {
    const tr = el("tr"), name = displayName(b), who = el("td");
    who.append(el("strong", null, name), el("br"), el("small", "muted", b.whatsapp_id));
    const status = el("td"); status.append(pill(BOOKING_LABEL[b.booking_state], "book-" + b.booking_state));
    const actions = el("td", "actions"), buttons = el("span");
    actions.append(bookingActions(b, b.contact_id, buttons));
    const chat = el("button", "btn small", "Chat"); chat.addEventListener("click", () => { S.selected = b.contact_id; S.detailSig = ""; S.profileSig = ""; setView("inbox"); }); actions.append(chat);
    tr.append(who, el("td", "quote", "“" + b.request + "”"), prefCell(b), el("td", null, b.service_interest || "—"), el("td", null, when(b.requested_at)), status, actions);
    return tr;
  }) : [emptyRow(7, "No booking requests yet. When a customer asks to visit or book, it appears here.")]));
}

/* ------------------------------------------------------------ reports */
async function renderReports() {
  const days = +$("report-range").querySelector(".on").dataset.days;
  const r = await api("/api/report?days=" + days + "&quiet_hours=" + $("report-quiet").value), t = r.totals;
  S.reportText = r.text;
  const due = $("nav-reports-count"); due.hidden = !t.follow_ups_due; due.textContent = t.follow_ups_due;
  clear($("report-kpis"), ...[
    ["Enquiries", t.enquiries, t.new + " new"], ["Repeat customers", t.repeat, "Messaged on more than one day"],
    ["Avg. reply time", duration(r.reply_time.average_seconds), r.reply_time.within_minute === null ? "No replies yet" : r.reply_time.within_minute + "% within 1 minute"],
    ["Handed to team", t.handovers, "With a summary"], ["Won", t.won, "Marked won"], ["Missed sales", t.missed, t.follow_ups_due + " follow-ups due"],
  ].map(([label, value, sub]) => { const k = el("div", "kpi"); k.append(el("span", "kpi-label", label), el("strong", null, String(value)), el("small", null, sub)); return k; }));
  const lists = [...r.asked.map(a => ["Most asked: " + a.label, a.values.map(v => [v.value, v.count, "topic"])]), ["Most shown items", r.top_items.map(i => [i.name, i.count, "topic"])]];
  clear($("report-asked"), ...lists.map(([title, rows]) => { const card = el("div", "card"), bars = el("div", "bars"); card.append(el("h3", null, title), bars); hbars(bars, rows, "Nothing yet."); return card; }));
  clear($("missed-table"), ...(r.missed.length ? r.missed.map(missedRow) : [emptyRow(6, "No missed sales for this setting.")]));
}
function missedRow(m) {
  const tr = el("tr"), who = el("td"), name = displayName(m);
  who.append(el("strong", null, name), el("br"), el("small", "muted", "Last message " + ago(m.last_inbound)));
  const save = async (body, msg) => { try { await api("/api/enquiries/" + m.contact_id, {body}); toast(msg); await renderReports(); } catch (e) { toast(e.message); } };
  const reason = el("input"); reason.maxLength = 200; reason.value = m.reason_known ? m.reason : ""; reason.placeholder = m.reason; reason.setAttribute("aria-label", "Reason for " + name);
  reason.addEventListener("change", () => save({lost_reason: reason.value}, "Reason saved."));
  const day = el("input"); day.type = "date"; day.value = m.follow_up_on; day.setAttribute("aria-label", "Follow-up date for " + name);
  day.addEventListener("change", () => save({follow_up_on: day.value}, "Reminder saved."));
  const reasonTd = el("td"), dayTd = el("td"), act = el("td", "actions"); reasonTd.append(reason); dayTd.append(day);
  if (m.due) dayTd.append(pill("Due", "warn"));
  const copyBtn = el("button", "btn small", "Copy message"); copyBtn.title = m.message;
  copyBtn.addEventListener("click", () => copyText(m.message, "Follow-up message copied."));
  const open = el("button", "btn small ghost", "Chat"); open.addEventListener("click", () => { S.selected = m.contact_id; S.detailSig = ""; S.profileSig = ""; setView("inbox"); });
  act.append(copyBtn, open);
  tr.append(who, el("td", null, m.wants.map(w => w.value).join(", ") || "—"), el("td", null, m.shown.slice(-3).join(", ") || "—"), reasonTd, dayTd, act);
  return tr;
}
async function copyText(text, msg) { try { await navigator.clipboard.writeText(text); toast(msg); } catch (_) { toast("Copying is blocked by the browser."); } }

/* ------------------------------------------------------------ catalogue */
async function renderCatalogue() {
  const c = await api("/api/catalogue");
  $("catalogue-pack").textContent = "Knowledge pack: " + c.pack + ". Edit catalogue.csv, services.md and pricing.json in the pack folder, then press Reload in Settings.";
  clear($("catalogue-items"), ...(c.items.length ? c.items.map(i => { const card = el("div", "card item"); card.append(el("h3", null, i.name), el("p", "muted", i.description || "")); return card; }) : [empty("No catalogue items in this pack.")]));
  $("stock-card").hidden = !c.stock.length;
  clear($("stock-table"), ...c.stock.map(i => { const tr = el("tr"); tr.append(el("td", null, i.id), el("td", null, i.name), el("td", null, i.details || "—"), el("td", "num", i.price), el("td", null, i.availability || "—")); return tr; }));
  clear($("prices-table"), ...(c.prices.length ? c.prices.map(p => { const tr = el("tr"); tr.append(el("td", null, p.name), el("td", "num", p.range), el("td", null, p.includes.join(" · ") || "—"), el("td", null, p.valid_until)); return tr; }) : [emptyRow(4, "No approved prices. The AI agent will offer to connect customers with your team for a quote.")]));
}

/* ------------------------------------------------------------ templates & broadcasts (UI only) */
function templates() { if (!S.templates) S.templates = SAMPLE_TEMPLATES.map(t => ({...t})); return S.templates; }
function templateCard(t) {
  const card = el("div", "card template"), head = el("div", "row between");
  head.append(el("strong", null, t.name), el("span", "row gap"));
  head.lastChild.append(pill(t.category, t.category === "Marketing" ? "stage-booked" : "stage-new"), pill("Draft · not submitted", "subtle"));
  card.append(head, el("p", "tiny muted", t.language), el("div", "bubble-preview", t.body));
  return card;
}
function renderTemplates() { clear($("template-list"), ...templates().map(templateCard)); }
function renderBroadcasts() {
  const stages = $("bc-stages");
  if (!stages.childElementCount) for (const s of STAGES) { const b = el("button", "", STAGE_LABEL[s]); b.type = "button"; b.dataset.stage = s; b.addEventListener("click", () => { b.classList.toggle("on"); broadcastPreview(); }); stages.append(b); }
  const tagSel = $("bc-tag"), keep = tagSel.value; clear(tagSel, el("option", null, "Any tag")); tagSel.firstChild.value = "";
  for (const t of [...new Set(S.contacts.flatMap(c => c.tags))].sort()) { const o = el("option", null, t); o.value = t; o.selected = t === keep; tagSel.append(o); }
  const tpl = $("bc-template"), keepT = tpl.value; clear(tpl);
  for (const t of templates()) { const o = el("option", null, t.name); o.value = t.name; o.selected = t.name === keepT; tpl.append(o); }
  broadcastPreview();
}
function broadcastPreview() {
  const chosen = [...$("bc-stages").querySelectorAll(".on")].map(b => b.dataset.stage), tag = $("bc-tag").value;
  const n = S.contacts.filter(c => (!chosen.length || chosen.includes(c.status)) && (!tag || c.tags.includes(tag))).length;
  $("bc-count").textContent = n + " contact(s) match this audience";
  const t = templates().find(x => x.name === $("bc-template").value) || templates()[0];
  $("bc-preview").textContent = t ? t.body.replace("{{1}}", "Priya").replace("{{2}}", "Saturday").replace("{{3}}", "5 pm") : "";
}

/* ------------------------------------------------------------ quick replies */
async function loadQuick() { S.quick = await api("/api/quick-replies"); renderQuickMenu(); }
async function renderQuick() {
  await loadQuick();
  clear($("quick-list"), ...(S.quick.length ? S.quick.map(q => {
    const card = el("div", "card quick"), head = el("div", "row between"), del = el("button", "btn small ghost", "Delete");
    del.addEventListener("click", async () => { try { await api("/api/quick-replies/" + q.id, {method: "DELETE"}); toast("Quick reply deleted."); await renderQuick(); } catch (e) { toast(e.message); } });
    head.append(el("strong", null, q.title), del); card.append(head, el("p", "muted", q.text)); return card;
  }) : [empty("No quick replies yet.")]));
}

/* ------------------------------------------------------------ settings */
async function reloadDomain(p) {
  try { await api("/api/packs/activate", {body: {id: p.id}}); toast(p.label + " files reloaded."); await refresh(true); } catch (e) { toast(e.message); }
}
async function renderSettings() {
  const w = await api("/api/workspace");
  clear($("packs"), ...w.packs.map(p => {
    const card = el("div", "card pack" + (p.active ? " active" : "")), head = el("div", "row between");
    head.append(el("strong", null, p.label), p.active ? pill("Active", "ok") : pill(p.approved ? "Approved" : "Draft", p.approved ? "subtle" : "warn"));
    card.append(head, el("p", "tiny muted", p.error ? "Could not load: " + p.error : "Folder " + p.id + " · version " + (p.version || "—") + " · " + p.prices + " approved prices"));
    if (!p.error) {
      const btn = el("button", "btn small", p.active ? "Reload" : "Activate");
      btn.addEventListener("click", () => p.active ? reloadDomain(p) : activateDomain(p.id));
      card.append(btn);
    }
    return card;
  }));
  renderDomains(w.packs);
  const o = S.overview;
  clear($("ws-facts"), field("Brand", w.brand), field("WhatsApp", o.mode === "simulator" ? "Rehearsal simulator" : "Meta Cloud API"), field("AI", o.ai === "mock" ? "Offline scripted" : o.model), field("Automatic replies", o.automatic_replies ? "On for new customers" : "After DEMO keyword"), field("Session", o.session_minutes + " min · " + o.reply_cap + " AI replies"), field("Knowledge", o.knowledge_approved ? "Approved" : "Draft"));
  $("mask-toggle").checked = w.mask_business_names;
  S.hours = w.visit_hours;
  $("hours-open").value = w.visit_hours.open; $("hours-close").value = w.visit_hours.close;
  $("auto-confirm").checked = w.visit_auto_confirm; $("visit-capacity").value = w.visit_capacity;
  $("hours-note").textContent = w.visit_auto_confirm
    ? "Customers who ask to visit are offered " + w.visit_hours.text + " and a time inside these hours is booked as Confirmed automatically."
    : "The AI agent notes the customer's preferred time as a request; your team confirms it here.";
  $("api-state").textContent = w.agent_token_configured ? "Agent token set" : "Admin key only";
  $("api-state").className = "pill " + (w.agent_token_configured ? "ok" : "subtle");
}

/* ------------------------------------------------------------ events */
let tick = 0;
async function openWorkspace() {
  await loadOverview(); $("admin-token").value = ""; $("unlock").hidden = true; $("app").hidden = false;
  await loadQuick();
  api("/api/workspace").then(w => { S.hours = w.visit_hours; renderDomains(w.packs); }).catch(() => {});
  await setView("overview");
}
$("unlock-form").addEventListener("submit", async e => {
  e.preventDefault(); S.key = $("admin-token").value.trim(); $("unlock-error").textContent = "";
  try { await openWorkspace(); } catch (err) { S.key = ""; $("unlock-error").textContent = err.message; }
});
$("domain-select").addEventListener("change", e => activateDomain(e.target.value));
$("report-range").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; $("report-range").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); renderReports().catch(err => toast(err.message)); });
$("report-quiet").addEventListener("change", () => renderReports().catch(err => toast(err.message)));
$("report-copy").addEventListener("click", () => copyText(S.reportText || "", "Summary copied. Paste it into WhatsApp."));
$("lock").addEventListener("click", () => { S.key = ""; location.reload(); });
// On this computer the workspace opens straight away; through the tunnel it asks for the key.
fetch("/api/session", {cache: "no-store"}).then(r => r.ok ? r.json() : {}).then(async s => {
  if (!s.no_login) return;
  S.key = "local"; $("lock").hidden = true;
  try { await openWorkspace(); } catch (err) { S.key = ""; $("unlock-error").textContent = err.message; }
}).catch(() => {});
$("hours-form").addEventListener("submit", async e => {
  e.preventDefault();
  try {
    await api("/api/workspace", {body: {visit_open: $("hours-open").value, visit_close: $("hours-close").value, visit_auto_confirm: $("auto-confirm").checked, visit_capacity: +$("visit-capacity").value}});
    toast("Store visit settings saved."); await renderSettings();
  } catch (err) { toast(err.message); }
});
document.querySelectorAll(".nav").forEach(n => n.addEventListener("click", () => setView(n.dataset.view)));
$("global-toggle").addEventListener("click", async () => {
  const on = S.overview.stats.automation_enabled;
  if (on && !confirm("Pause AI replies in every conversation? Your team can still reply.")) return;
  try { await api("/api/automation", {body: {enabled: !on}}); toast(on ? "All AI replies paused." : "AI replies allowed again. Paused chats stay with your team until you hand them back."); await refresh(true); } catch (e) { toast(e.message); }
});
$("range").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; S.days = +b.dataset.days; $("range").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); renderOverview().catch(err => toast(err.message)); });
$("inbox-filters").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; S.filter = b.dataset.filter; $("inbox-filters").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); renderInbox().catch(err => toast(err.message)); });
$("inbox-search").addEventListener("input", e => { S.search = e.target.value; renderInbox().catch(err => toast(err.message)); });
$("new-sim").addEventListener("click", () => { S.selected = null; S.detail = null; S.detailSig = ""; S.draftSender = "sim-customer-" + Date.now().toString(36); $("chat-title").textContent = "New rehearsal customer"; $("chat-sub").textContent = S.draftSender; $("chat-actions").hidden = true; $("chat-state").hidden = true; $("speaker").value = "customer"; clear($("messages"), empty("Send a message as the customer to start.")); clear($("profile"), empty("Contact details appear after the first message.")); });
$("btn-takeover").addEventListener("click", () => control("pause"));
$("btn-handback").addEventListener("click", () => control("resume"));
document.querySelectorAll("[data-control]").forEach(b => b.addEventListener("click", () => control(b.dataset.control)));
$("composer").addEventListener("submit", e => { e.preventDefault(); send($("message-input").value); });
$("message-input").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!$("send").disabled) send($("message-input").value); } });
$("speaker").addEventListener("change", () => { S.detailSig = ""; if (S.selected) renderInbox().catch(err => toast(err.message)); });
$("qr-toggle").addEventListener("click", () => { $("qr-menu").hidden = !$("qr-menu").hidden; });
document.addEventListener("click", e => { if (!e.target.closest(".qr-wrap")) $("qr-menu").hidden = true; });
$("contacts-search").addEventListener("input", renderContacts);
$("leads-search").addEventListener("input", renderLeads);
$("leads-tag").addEventListener("change", renderLeads);
$("booking-filters").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; S.bookingFilter = b.dataset.state; $("booking-filters").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); renderBookings().catch(err => toast(err.message)); });
$("export").addEventListener("click", async () => {
  try { const r = await api("/api/leads.csv", {raw: true}); const url = URL.createObjectURL(await r.blob()); const a = el("a"); a.href = url; a.download = "leads.csv"; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); } catch (e) { toast(e.message); }
});
$("bc-tag").addEventListener("change", broadcastPreview);
$("bc-template").addEventListener("change", broadcastPreview);
$("template-form").addEventListener("submit", e => {
  e.preventDefault();
  templates().unshift({name: $("tp-name").value.trim(), category: $("tp-cat").value, language: $("tp-lang").value, body: $("tp-body").value.trim()});
  e.target.reset(); renderTemplates(); toast("Draft saved in this tab. Submit it in Meta's WhatsApp Manager for approval.");
});
$("quick-form").addEventListener("submit", async e => {
  e.preventDefault();
  try { await api("/api/quick-replies", {body: {title: $("qr-title").value, text: $("qr-text").value}}); e.target.reset(); toast("Quick reply added."); await renderQuick(); } catch (err) { toast(err.message); }
});
$("mask-toggle").addEventListener("change", async e => { try { await api("/api/workspace", {body: {mask_business_names: e.target.checked}}); S.detailSig = ""; toast(e.target.checked ? "Business names are hidden in transcripts." : "Business names are shown in transcripts."); } catch (err) { toast(err.message); } });
$("drawer-close").addEventListener("click", closeDrawer);
$("drawer").addEventListener("click", e => { if (e.target === $("drawer")) closeDrawer(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });
setInterval(() => { tick += 1; if (!document.hidden && S.key) refresh(); }, 2000);
