const el = id => document.getElementById(id);
let mode = "signin", workspace, busy = false, jobLimit = 5;
const modes = {
  signin: ["Sign in", "Open your Replywise workspace.", ["signup", "forgot", "verify"]],
  signup: ["Create account", "Use at least 12 characters with uppercase, lowercase, a number and a symbol.", ["signin"]],
  verify: ["Verify email", "Enter the code sent to your email address.", ["resend","signin"]],
  resend: ["Resend code", "Request a fresh email verification code.", ["verify","signin"]],
  forgot: ["Reset password", "Request a password reset code by email.", ["signin"]],
  reset: ["Set new password", "Enter your reset code and a new password.", ["signin"]]
};
function notice(message) { el("notice").hidden = !message; el("notice").textContent = message; }
async function api(path, method = "GET", body) {
  const r = await fetch(path, {method, headers: {"Content-Type":"application/json","X-Replywise-Action":"1"},
    body: body === undefined ? undefined : JSON.stringify(body)});
  let data;
  try {data = await r.json();} catch {data = {};}
  if (!r.ok) {
    if (r.status === 401 && workspace) { workspace = null; showAuth("signin"); }
    throw Object.assign(new Error(typeof data.detail === "string" ? data.detail : "The service could not finish this request."), {status:r.status});
  }
  return data;
}
function button(text, action) {
  const b = document.createElement("button");
  b.type = "button"; b.textContent = text; b.onclick = action;
  return b;
}
function showAuth(next) {
  mode = next; const [title,help,links] = modes[mode];
  el("dashboard").hidden = true; el("auth").hidden = false; el("logout").hidden = true;
  el("auth-heading").textContent = el("auth-submit").textContent = title;
  el("auth-help").textContent = help; el("password").value = ""; el("code").value = "";
  const pass = ["signin","signup","reset"].includes(mode), code = ["verify","reset"].includes(mode);
  el("pass-label").hidden = !pass; el("password").required = pass;
  el("password").autocomplete = mode === "signin" ? "current-password" : "new-password";
  el("code-label").hidden = !code; el("code").required = code;
  el("auth-links").replaceChildren(...links.map(k => button(modes[k][0], () => {notice(""); showAuth(k);})));
}
async function action(fn) {
  if (busy) return;
  busy = true; notice("");
  try {await fn();} catch(e) {notice(e.message);} finally {busy = false;}
}
el("auth-form").onsubmit = e => {
  e.preventDefault(); action(async () => {
    const data = {email:el("email").value};
    if (el("password").required) data.password = el("password").value;
    if (el("code").required) data.code = el("code").value;
    const result = await api("/api/auth/" + mode, "POST", data);
    el("password").value = "";
    if (result.step === "workspace") await load(); else showAuth(result.step);
  });
};
function entry(title, description) {
  const box = document.createElement("div"); box.className = "entry";
  const name = document.createElement("b"), hint = document.createElement("small");
  name.textContent = title; hint.textContent = description; box.append(name,hint);
  return box;
}
const statusNames = {held:"Needs review",uncertain:"Check your Drafts",drafted:"Draft ready",skipped:"Skipped",queued:"Queued",reviewed:"Reviewed"};
function renderJobs() {
  const filter = el("filter").value;
  const counts = {drafted:0, review:0, skipped:0};
  workspace.jobs.forEach(j => {
    if (j.state === "drafted") counts.drafted++;
    if (["held","uncertain"].includes(j.state)) counts.review++;
    if (j.state === "skipped") counts.skipped++;
  });
  el("activity-summary").replaceChildren(...[["Drafts ready",counts.drafted],["Needs review",counts.review],["Skipped",counts.skipped]].map(([label,count]) => {
    const item = document.createElement("div"), number = document.createElement("strong"), caption = document.createElement("span");
    number.textContent = count; caption.textContent = label; item.append(number,caption); return item;
  }));
  const jobs = workspace.jobs.filter(j => filter === "all" ||
    (filter === "recent" ? ["drafted","held","uncertain"].includes(j.state) :
      filter === "review" ? ["held","uncertain"].includes(j.state) : filter === j.state));
  el("jobs").replaceChildren(...jobs.slice(0,jobLimit).map(j => {
    const box = entry(j.subject, (statusNames[j.state] || j.state) + " · " + j.reason + (j.sources.length ? " Sources: " + j.sources.join(", ") : ""));
    if (["held","uncertain"].includes(j.state)) box.append(button("I checked this in my mailbox", () => action(async () => {
      await api("/api/workspace/jobs/" + j.id + "/review", "POST"); await load();
    })));
    return box;
  }));
  el("more-jobs").hidden = jobs.length <= jobLimit;
  if (!jobs.length) el("jobs").textContent = workspace.active ? "No matching activity yet." : "Activate drafting to see new activity here.";
}
function tab(name) {
  document.querySelectorAll("[data-page]").forEach(p => p.hidden = p.dataset.page !== name);
  document.querySelectorAll("[data-tab]").forEach(b => b.setAttribute("aria-pressed",String(b.dataset.tab === name)));
  if (name === "calendar" && workspace?.calendar_connected) loadCalendar().catch(e => notice(e.message));
}
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>tab(b.dataset.tab));
el("filter").onchange = () => {jobLimit = 5; renderJobs();};
el("more-jobs").onclick = () => {jobLimit = 60; renderJobs();};
async function load() {
  workspace = await api("/api/workspace");
  const w = workspace, p = w.preferences;
  el("auth").hidden = true; el("dashboard").hidden = false; el("logout").hidden = false;
  el("email-display").textContent = w.email;
  el("mailbox").textContent = w.connected ? w.mailbox : w.mailbox ? "Reconnect " + w.mailbox + " to continue." : "Choose your Gmail or Microsoft 365 work mailbox.";
  el("calendar-status").textContent = !w.calendar_available ? "Calendar setup is coming to this pilot." :
    w.calendar_connected ? "Connected to " + w.mailbox :
    w.provider === "outlook" ? "Google Calendar is available with a Gmail mailbox in this pilot." :
    "Calendar is off. Your email drafting works without it.";
  el("calendar-connect").hidden = !w.calendar_available || w.provider !== "gmail" || !w.connected;
  el("calendar-connect").textContent = w.calendar_connected ? "Reconnect Calendar" : "Connect Google Calendar";
  el("calendar-disconnect").hidden = !w.calendar_connected;
  el("calendar-tools").hidden = !w.calendar_available || !w.calendar_connected;
  const chosenJob = el("event-job").value;
  el("event-job").replaceChildren(new Option("Choose an email", ""),
    ...w.jobs.filter(j => j.subject && j.state !== "skipped").slice(0,20).map(j => new Option(j.subject, j.id)));
  el("event-job").value = chosenJob;
  el("monitor-status").textContent = !w.active ? "Drafting is paused. Activate drafts to monitor new messages from now on." :
    !w.connected ? "Reconnect your mailbox. Monitoring will resume automatically." :
    !w.entitled ? "Plan expired. Monitoring will resume when access is restored." :
    w.error || "Monitoring new Inbox mail";
  el("connect").textContent = w.connected ? "Reconnect Outlook" : "Connect Outlook";
  el("connect").hidden = w.provider === "gmail";
  el("connect-gmail").hidden = w.provider === "outlook";
  el("connect-gmail").disabled = !w.gmail_configured;
  el("connect-gmail").textContent = w.provider === "gmail" ? "Reconnect Gmail" : "Connect Gmail";
  el("gmail-setup").hidden = w.gmail_configured || w.provider === "outlook";
  el("activation").hidden = !w.connected && !w.active;
  el("activation").textContent = w.active ? "Pause drafting" : "Activate drafts";
  el("tone").value = p.tone; el("signature").value = p.signature; el("limit").value = p.daily_limit;
  el("exclusions").value = p.excluded_senders.join("\n"); el("start-hour").value = p.start_hour; el("end-hour").value = p.end_hour;
  const date = new Date(Math.max(w.paid_until,w.trial_until)*1000).toLocaleDateString();
  el("subscription").textContent = (w.entitled ? (w.paid_until > Date.now()/1000 ? "Paid access through " : "Trial through ") + date : "Plan expired") + (w.billing_configured ? "" : " · Paid checkout opens after pilot billing setup.");
  el("checkout").hidden = !w.billing_configured || !w.connected || w.paid_until > Date.now()/1000; el("portal").hidden = !w.billing_customer;
  el("disconnect").disabled = !w.connected;
  el("disconnect").textContent = w.calendar_connected ? "Disconnect mailbox and Calendar" : "Disconnect mailbox";
  el("sources").replaceChildren(...w.sources.map(s=>{
    const item = entry(s.title,s.recipient); item.append(button("Revoke access",()=>action(async()=>{
      await api("/api/workspace/sources/" + s.id,"DELETE"); await load();
    }))); return item;
  }));
  if (!w.sources.length) el("sources").textContent = "No sources approved yet.";
  el("audit").replaceChildren(...w.audit.map(e=>entry(e.action,new Date(e.at*1000).toLocaleString())));
  renderJobs();
}
el("refresh").onclick = ()=>action(load);
function localInput(iso) {
  const date = new Date(iso);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0,16);
}
function renderProposals(rows) {
  const root = el("event-proposals");
  root.replaceChildren(...rows.map(p => {
    const item = entry(p.title, new Date(p.start).toLocaleString() + " · Guest: " + p.attendee + " · " +
      (p.state === "pending" ? "Awaiting your approval" : p.state === "created" ? "Created in Google Calendar" : "Check Google Calendar"));
    if (p.state === "pending") {
      const label = document.createElement("label"), check = document.createElement("input");
      check.type = "checkbox"; check.className = "approval-check";
      label.append(check, document.createTextNode("I approve creating this event and sending an invitation to " + p.attendee));
      const approve = button("Create event and send invitation", () => action(async () => {
        const result = await api("/api/calendar/proposals/" + p.id + "/confirm", "POST");
        await loadCalendar();
        notice(result.state === "created" ? "Event created in Google Calendar." : "Creation is uncertain. Check Google Calendar before trying again.");
      }));
      approve.disabled = true; check.onchange = () => {approve.disabled = !check.checked;};
      item.append(label,approve);
    } else if (p.state === "uncertain") {
      item.append(button("Check Calendar result", () => action(async () => {
        const result = await api("/api/calendar/proposals/" + p.id + "/reconcile", "POST");
        await loadCalendar(); notice(result.state === "created" ? "Event confirmed in Calendar." : "Still uncertain. Check your Calendar manually before preparing another event.");
      })));
    }
    return item;
  }));
  if (!rows.length) root.textContent = "No events prepared yet.";
}
async function loadCalendar() {
  if (!workspace?.calendar_connected) return;
  renderProposals((await api("/api/calendar/proposals")).proposals);
}
el("calendar-connect").onclick = () => action(async () => location.assign((await api("/api/calendar/connect", "POST", {
  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"})).url));
el("calendar-disconnect").onclick = () => action(async () => {
  await api("/api/calendar/disconnect", "POST"); await load(); notice("Calendar disconnected. Gmail drafting remains available.");
});
el("availability-date").value = (() => {const d = new Date(); d.setDate(d.getDate()+1); return localInput(d.toISOString()).slice(0,10);})();
el("availability-form").onsubmit = e => {e.preventDefault(); action(async () => {
  const day = el("availability-date").value;
  const result = await api("/api/calendar/availability", "POST", {
    start: new Date(day + "T09:00").toISOString(), end: new Date(day + "T18:00").toISOString(),
    duration_minutes: Number(el("availability-duration").value)});
  const root = el("availability-results"); root.replaceChildren(...result.slots.map(slot => {
    const b = button(new Date(slot.start).toLocaleTimeString([], {hour:"numeric",minute:"2-digit"}), () => {
      el("event-start").value = localInput(slot.start); el("event-end").value = localInput(slot.end);
      el("event-title").focus();
    });
    b.className = "slot"; return b;
  }));
  if (!result.slots.length) root.textContent = "No open times in this window. Try another day.";
});};
el("event-job").onchange = () => {
  const job = workspace?.jobs.find(j => j.id === el("event-job").value);
  if (job && !el("event-title").value) el("event-title").value = job.subject;
};
el("event-form").onsubmit = e => {e.preventDefault(); action(async () => {
  await api("/api/calendar/proposals", "POST", {
    title: el("event-title").value, attendee: el("event-attendee").value,
    start: new Date(el("event-start").value).toISOString(), end: new Date(el("event-end").value).toISOString(),
    source_job_id: el("event-job").value || null});
  el("event-form").reset(); await loadCalendar(); notice("Event prepared. Review it below before creating it.");
});};
el("prefs").onsubmit = e => {e.preventDefault(); action(async()=>{
  await api("/api/workspace/preferences","PUT",{tone:el("tone").value,signature:el("signature").value,
    excluded_senders:el("exclusions").value.split(/\s+/).filter(Boolean), daily_limit:Number(el("limit").value),
    start_hour:Number(el("start-hour").value),end_hour:Number(el("end-hour").value)});
  await load(); notice("Preferences saved.");
});};
el("new-source").onsubmit = e => {e.preventDefault(); action(async()=>{
  await api("/api/workspace/sources","POST",{title:el("source-title").value,recipient:el("recipient").value,text:el("source-text").value});
  e.target.reset(); await load(); notice("Source approved.");
});};
for (const [id,path] of [["connect","/api/outlook/connect"],["connect-gmail","/api/gmail/connect"],["checkout","/api/billing/checkout"],["portal","/api/billing/portal"]])
  el(id).onclick=()=>action(async()=>{location.assign((await api(path,"POST")).url);});
for (const id of ["activation","disconnect"]) el(id).onclick=()=>action(async()=>{
  const route = id === "activation" ? (workspace.active ? "pause" : "activate") : "disconnect";
  const result = await api("/api/workspace/" + route,"POST"); await load();
  if (result.grant_revoked === false) notice("Disconnected locally. Remove Replywise in your Google Account connections to finish revoking access.");
});
el("logout").onclick=()=>action(async()=>{await api("/api/auth/logout","POST"); location.replace("/app");});
el("delete").onclick=()=>action(async()=>{await api("/api/workspace","DELETE",{confirmation:el("confirm-delete").value}); location.replace("/");});
const params = new URLSearchParams(location.search);
tab("overview");
load().then(()=>{
  const outcomes = {
    ready: workspace.active ? (workspace.entitled ? "Mailbox connected. Monitoring new Inbox mail." :
      "Mailbox connected. Monitoring will resume when access is restored.") :
      "Mailbox connected. Drafting is paused until you choose Activate drafts.",
    denied: "Connection canceled. You can try again.",
    permissions: "Grant the requested Gmail permissions to enable background drafting.",
    conflict: "Reconnect the original mailbox for this workspace."
  };
  if (params.has("connection")) notice(outcomes[params.get("connection")] || "Connection could not be completed. Start again from your workspace.");
  if (params.has("calendar")) {
    const calendarOutcomes = {ready:"Calendar connected. You can check availability and prepare an event.",
      denied:"Calendar connection canceled.", permissions:"Calendar permissions were not granted.",
      account:"Connect the same Google account as your Gmail mailbox."};
    notice(calendarOutcomes[params.get("calendar")] || "Calendar connection could not be completed.");
    tab("calendar");
  }
  if (params.has("billing")) notice("Checkout returned. Refresh after your payment is confirmed.");
}).catch(e=>{
  showAuth(params.get("view")==="signup" ? "signup" : "signin");
  if (e.status !== 401) notice(e.message);
  else fetch("/v1/product").then(r=>r.json()).then(p=>{if(!p.account_setup) notice("Pilot sign-in is awaiting configuration. Explore the sample inbox on the home page.");});
});
