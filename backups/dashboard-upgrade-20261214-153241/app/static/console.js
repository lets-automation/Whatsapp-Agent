"use strict";
const $ = (id) => document.getElementById(id);
let accessKey = "", overview = null, selected = null, draftSender = "sim-owner-01";
let currentDetail = null, refreshing = false, view = "inbox", lastMessages = "", toastTimer;
const labels = {bot:"Assistant active",human:"Human takeover",stopped:"Stopped",idle:"Outside demo",expired:"Expired",capped:"Reply limit"};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function toast(message) {
  $("toast").textContent = message; $("toast").hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => {$("toast").hidden = true;}, 5500);
}
async function api(path, body, raw = false) {
  const response = await fetch(path, {method:body === undefined ? "GET" : "POST",headers:{"Authorization":"Bearer " + accessKey,...(body === undefined ? {} : {"Content-Type":"application/json"})},body:body === undefined ? undefined : JSON.stringify(body),cache:"no-store"});
  if (!response.ok) {
    let detail = "The request could not be completed.";
    try { const data = await response.json(); detail = typeof data.detail === "string" ? data.detail : "Please check the form and try again."; } catch (_) {}
    throw new Error(detail);
  }
  return raw ? response : response.json();
}
function effectiveState(contact) {
  if (contact.state === "bot" && contact.expires_at * 1000 <= Date.now()) return "expired";
  if (contact.state === "bot" && contact.reply_count >= overview.reply_cap) return "capped";
  return contact.state;
}
function displayOverview(data) {
  overview = data;
  const sim = data.mode === "simulator";
  $("mode-badge").textContent = sim ? "Local rehearsal" : "WhatsApp API configured";
  $("mode-badge").className = "badge" + (sim ? " warning" : "");
  $("mode-copy").textContent = (sim ? "WhatsApp delivery is simulated. " : (data.automatic_replies ? "New customers receive automatic replies. " : "Customer demos begin only when they send DEMO. ")) + (data.ai === "mock" ? "The offline assistant uses scripted responses; Gemini is not connected yet." : "AI: " + data.model + ".") + (data.worker_error ? " Processing needs attention: " + data.worker_error : "");
  $("stat-active").textContent = data.stats.active;
  $("stat-leads").textContent = data.stats.leads;
  $("stat-queue").textContent = data.stats.queue;
  $("stat-uncertain").textContent = data.stats.uncertain ? data.stats.uncertain + " uncertain sends need review" : "No uncertain sends";
  $("stat-latency").textContent = data.stats.usage.calls ? (data.stats.usage.latency_ms / 1000).toFixed(1) + "s" : "—";
  $("stat-tokens").textContent = data.stats.usage.calls ? (data.stats.usage.input_tokens + data.stats.usage.output_tokens).toLocaleString() + " tokens · " + data.stats.usage.calls + " model calls" : "No AI calls yet";
  $("global-toggle").textContent = data.stats.automation_enabled ? "Pause all bots" : "Enable new demos";
  $("enrollment-state").textContent = data.stats.automation_enabled ? "Enrollment open · Send DEMO" : "All bots paused";
  $("new-demo").hidden = !sim;
  $("quick-prompts").hidden = !sim;
  $("speaker").querySelector('[value="customer"]').hidden = !sim;
  if (!sim) $("speaker").value = "team";
  $("knowledge-status").textContent = data.knowledge_approved ? "Your company description and approved service information are loaded." : "Company information is still a draft. Review it before going live.";
}
function displayConversations(rows) {
  const container = $("conversation-items"); container.replaceChildren();
  $("conversation-count").textContent = rows.length;
  if (!rows.length) container.append(element("p","empty-list","Your conversations will appear here. Start a local rehearsal to try the full flow."));
  for (const row of rows) {
    const button = element("button","conversation-item" + (row.id === selected ? " selected" : ""));
    const name = row.name || row.business || row.whatsapp_id;
    button.append(element("span","avatar",name.slice(0,2).toUpperCase()));
    const body = element("div","conversation-item-body");
    body.append(element("strong",null,name), element("p",null,row.preview || "A new conversation"), element("small",null,labels[effectiveState(row)] || row.state));
    button.append(body); button.addEventListener("click",() => selectConversation(row.id));
    container.append(button);
  }
}
function displayLead(lead) {
  const fields = $("lead-fields"); fields.replaceChildren();
  for (const [key, label] of Object.entries({name:"Name",business:"Business",industry:"Industry",problem:"Main challenge",service_interest:"Service interest",budget:"Budget",timeline:"Timeline",email:"Email"})) {
    const field = element("dl","lead-field"); field.append(element("dt",null,label), element("dd",lead?.[key] ? "" : "empty",lead?.[key] || "Not shared yet")); fields.append(field);
  }
  $("next-step").textContent = lead?.next_step || "No next step requested yet.";
}
function emptyChat() {
  const container = $("messages"); container.replaceChildren();
  const empty = element("div","chat-empty");
  empty.append(element("div","empty-symbol","↗"),element("h3",null,"Meet your business assistant."),element("p",null,"Start with DEMO, describe a business problem, switch languages, and ask for a person. Your enquiry details will appear alongside the chat.")); container.append(empty);
}
function displayMessages(messages) {
  const signature = JSON.stringify(messages);
  if (signature === lastMessages) return;
  lastMessages = signature;
  if (!messages.length) return emptyChat();
  const container = $("messages");
  const nearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 100;
  container.replaceChildren();
  for (const message of messages) {
    const node = element("div","message " + message.direction);
    node.append(element("div","bubble",message.message_type === "text" ? message.text : "[" + message.message_type + " attachment]"));
    const meta = element("div","message-meta");
    const time = new Date(message.created_at * 1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});
    meta.append(element("span",null,(message.direction === "incoming" ? "Customer" : message.direction === "manual" ? "Your team" : "Assistant") + " · " + time));
    if (message.delivery) meta.append(element("span",null,message.delivery + (message.error ? " · " + message.error.replaceAll("_"," ") : "")));
    node.append(meta);
    if (message.delivery === "unknown") {
      node.append(element("small","muted","Check the actual chat or provider record before choosing an outcome."));
      const actions = element("div","resolve-actions");
      for (const [outcome, text] of [["sent","Mark as sent"],["not_sent","Mark as not sent"]]) {
        const button = element("button","text-button",text);
        button.addEventListener("click",async () => {try {await api("/api/outbox/" + message.outbox_id + "/resolve",{outcome}); await refresh(); toast("Send reconciled. The conversation remains paused.");} catch (e) {toast(e.message);}});
        actions.append(button);
      }
      node.append(actions);
    }
    container.append(node);
  }
  if (nearBottom) container.scrollTop = container.scrollHeight;
}
function displayDetail(detail) {
  currentDetail = detail;
  const contact = detail.contact;
  const name = detail.lead?.name || detail.lead?.business || contact.whatsapp_id;
  $("chat-title").textContent = name;
  $("chat-avatar").textContent = name.slice(0,2).toUpperCase();
  $("chat-subtitle").textContent = contact.whatsapp_id + " · " + ({en:"English",hi:"Hindi",gu:"Gujarati"}[contact.language] || contact.language);
  const state = effectiveState(contact);
  $("chat-state").textContent = labels[state] || state;
  $("chat-state").className = "badge" + (state === "human" ? " warning" : state === "bot" ? "" : " subtle");
  $("chat-controls").hidden = false;
  $("session-budget").textContent = contact.reply_count + " / " + overview.reply_cap + " replies";
  $("participant-label").textContent = overview.mode === "simulator" ? contact.whatsapp_id : "";
  displayMessages(detail.messages); displayLead(detail.lead);
  $("audit-items").replaceChildren();
  for (const entry of detail.audit) $("audit-items").append(element("p",null,entry.action.replaceAll("_"," ")));
  updateComposer();
}
function updateComposer() {
  const team = $("speaker").value === "team";
  $("composer-hint").textContent = team ? "Pause the conversation first. This sends a reply from your business." : "Enter to send · Shift + Enter for a new line";
  $("message-input").placeholder = team ? "Write a reply as your team…" : "Write a message as the customer…";
  $("message-input").maxLength = team ? 2000 : 4000;
}
async function selectConversation(id) {selected = id;lastMessages="";await refresh();$("messages").scrollTop = $("messages").scrollHeight;}
async function refresh() {
  if (!accessKey || refreshing) return;
  refreshing = true;
  try {
    const [data, conversations] = await Promise.all([api("/api/overview"),api("/api/conversations")]);
    displayOverview(data); displayConversations(conversations);
    if (selected) displayDetail(await api("/api/conversations/" + selected));
    if (view === "leads") displayLeads(await api("/api/leads"));
  } catch (e) {toast(e.message);} finally {refreshing = false;}
}
function displayLeads(rows) {
  $("leads-table").replaceChildren();
  if (!rows.length) {const row=element("tr"),cell=element("td","muted","No enquiries yet. Share a business name or request a discussion in the rehearsal.");cell.colSpan=5;row.append(cell);$("leads-table").append(row);return;}
  for (const lead of rows) {
    const row = element("tr");
    for (const value of [[lead.name,lead.business].filter(Boolean).join(" · ") || "Unnamed enquiry",lead.problem || "—",lead.service_interest || "—",lead.next_step || "—",lead.email || lead.whatsapp_id]) row.append(element("td",null,value));
    $("leads-table").append(row);
  }
}
async function setView(next) {
  view=next;
  document.querySelectorAll(".view").forEach(node => {node.hidden = node.id !== "view-" + next;});
  document.querySelectorAll(".nav-item").forEach(node => node.classList.toggle("active",node.dataset.view === next));
  $("page-title").textContent = {inbox:"A good conversation starts here.",leads:"Every enquiry, a next step.",setup:"Ready when your business is."}[next];
  await refresh();
  if (next === "setup" && overview?.demo_link) {
    try {
      const response = await api("/api/demo-qr",undefined,true);
      if ($("demo-qr").src.startsWith("blob:")) URL.revokeObjectURL($("demo-qr").src);
      $("demo-qr").src = URL.createObjectURL(await response.blob());$("demo-qr").hidden=false;$("qr-placeholder").hidden=true;
      $("demo-link").href=overview.demo_link;$("demo-link").hidden=false;
    } catch(e) {toast(e.message);}
  }
}
async function send(text) {
  if (!text.trim()) return;
  $("send-message").disabled=true;
  try {
    if ($("speaker").value === "team") {
      if (!selected) throw new Error("Select and pause a conversation first.");
      await api("/api/conversations/" + selected + "/reply",{text});
    } else {
      const sender = currentDetail?.contact?.whatsapp_id || draftSender;
      const result = await api("/api/simulate",{sender,text});selected=result.contact_id;
    }
    $("message-input").value="";
    await refresh();
  } catch(e) {toast(e.message);} finally {$("send-message").disabled=false;$("message-input").focus();}
}
$("unlock-form").addEventListener("submit",async event => {
  event.preventDefault();accessKey=$("admin-token").value.trim();$("unlock-error").textContent="";
  try {
    displayOverview(await api("/api/overview"));$("unlock").hidden=true;$("workspace").hidden=false;$("admin-token").value="";
    emptyChat();displayLead(null);await refresh();
  } catch(e) {accessKey="";$("unlock-error").textContent=e.message;}
});
$("lock").addEventListener("click",() => {accessKey="";location.reload();});
document.querySelectorAll("[data-view]").forEach(button => button.addEventListener("click",() => setView(button.dataset.view)));
$("global-toggle").addEventListener("click",async () => {try {await api("/api/automation",{enabled:!overview.stats.automation_enabled});await refresh();toast(overview.stats.automation_enabled ? "New demos are allowed. Paused conversations remain paused." : "All bots paused. New demo enrollment is disabled.");} catch(e) {toast(e.message);}});
$("new-demo").addEventListener("click",() => {selected=null;currentDetail=null;lastMessages="";draftSender="sim-owner-" + Date.now().toString(36);$("chat-title").textContent="New rehearsal customer";$("chat-subtitle").textContent=draftSender;$("chat-state").textContent="Ready";$("chat-controls").hidden=true;$("participant-label").textContent=draftSender;$("speaker").value="customer";$("audit-items").replaceChildren();emptyChat();displayLead(null);updateComposer();$("message-input").focus();});
document.querySelectorAll("[data-control]").forEach(button => button.addEventListener("click",async () => {if (!selected) return;try {await api("/api/conversations/" + selected + "/control",{action:button.dataset.control});await refresh();toast("Conversation updated.");} catch(e) {toast(e.message);}}));
document.querySelectorAll("[data-message]").forEach(button => button.addEventListener("click",() => {$("speaker").value="customer";updateComposer();send(button.dataset.message);}));
$("message-form").addEventListener("submit",event => {event.preventDefault();send($("message-input").value.trim());});
$("message-input").addEventListener("keydown",event => {if(event.key==="Enter"&&!event.shiftKey&&!event.isComposing){event.preventDefault();if(!$("send-message").disabled) send($("message-input").value.trim());}});
$("speaker").addEventListener("change",updateComposer);
$("export-leads").addEventListener("click",async () => {try {const response=await api("/api/leads.csv",undefined,true);const url=URL.createObjectURL(await response.blob());const link=element("a");link.href=url;link.download="lets-automation-leads.csv";document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);} catch(e) {toast(e.message);}});
setInterval(() => {if(!document.hidden) refresh();},1500);
