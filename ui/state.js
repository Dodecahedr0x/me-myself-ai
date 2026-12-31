"use strict";

// What the dashboard knows, how it asks the service, and how it refreshes.

const state = {tasks:[],activity:[],connections:[],rules:[],skills:[],projects:[],settings:{dry:true}};
let schemas = {}, loaded = false, refreshing = false, running = false, dialogState = null, invoker = null, noticeTimer;
let filter = "open", projectFilter = "", instanceFilter = "", query = "", activeView = "";
let activityProject = "", activityQuery = "", activityConnection = "";
let agentSetup = null, agentsPending = false, agentsChecked = 0;
let setup = null, setupPending = false, setupChecked = 0, hostDraft = "";
function notify(message) {
  // An open ticket window covers the page, so the message shows inside it.
  const host=$("#ticket").open?$("#ticket"):document.body; if ($("#notice").parentElement!==host) host.append($("#notice"));
  clearTimeout(noticeTimer); $("#notice").textContent=message; $("#notice").classList.add("visible");
  noticeTimer=setTimeout(()=>$("#notice").classList.remove("visible"),3600);
}
async function request(path, payload) {
  const headers = payload ? {"Content-Type":"application/json","X-App-Token":$('meta[name="app-token"]').content} : {};
  const response = await fetch(path,{method:payload?"POST":"GET",headers,body:payload?JSON.stringify(payload):undefined,cache:"no-store"});
  let data;
  try { data=await response.json(); } catch { throw new Error("The local service returned an unreadable response."); }
  if (!response.ok || data.error || (payload && !data.ok)) {
    const error=new Error(data.error || "The local service could not complete this request.");
    error.status=response.status;
    throw error;
  }
  return data;
}
let pendingRefresh=false;
async function refresh() {
  if (refreshing) { pendingRefresh=true; return; }
  refreshing=true;
  try {
    const result=await request("/api/state");
    if (!Array.isArray(result.tasks)) throw new Error("The local service returned an incomplete workspace.");
    Object.assign(state,result); loaded=true; $("#network").hidden=true; render();
    followState();
  } catch(e) {
    $("#network").textContent=e.message+" Reconnecting…"; $("#network").hidden=false;
  } finally {
    refreshing=false;
    if (pendingRefresh) { pendingRefresh=false; void refresh(); }
  }
}
// What else follows a new state: the open page's own data, a clicked notification and the open dialog.
function followState() {
  if (activeView==="activity") void loadActivity();
  if (activeView==="inbox" && startStage()) void loadSetup();
  localStorage.setItem("last-here",String(Math.round(Date.now()/1000)));
  if (notifiedTask && findTask(notifiedTask)) { const id=notifiedTask; notifiedTask=""; openTaskFromChat(id); }
  if (vpsActive() || !setup) void loadSetup();
  refreshLog();
  markStaleDialog();
}
// A task that changed while its dialog is open can't be approved from it.
function markStaleDialog() {
  if (!["detail","review_proposal"].includes(dialogState?.type)) return;
  const fresh=findTask(dialogState.task.id), stale=$("#stale");
  if (!stale || fresh && JSON.stringify(fresh)===dialogState.signature) return;
  stale.hidden=false; $("#dialog [data-action=approve]")?.setAttribute("disabled","");
}
async function getSchemas() {
  try { schemas=await request("/api/connectors"); render(); }
  catch { schemas={}; render(); }
}
const findTask=id=>state.tasks.find(t=>String(t.id)===String(id));
// The poll carries a preview of each task's long text (listed in `truncated`); opening a task reads it in full.
// See docs/specs/dashboard.md#responsiveness-with-a-large-activity-log.
const fullTasks=new Map();
const taskSignature=t=>JSON.stringify(findTask(t.id)||t);
function fullTask(t) {
  if (!t?.truncated?.length) return t;
  const hit=fullTasks.get(String(t.id));
  return hit?.task && hit.signature===JSON.stringify(t) ? hit.task : null;
}
function loadFullTask(t) {
  const id=String(t.id), signature=JSON.stringify(t), cached=fullTasks.get(id);
  if (cached?.signature===signature) return cached.task?Promise.resolve(cached.task):cached.promise;
  const promise=request("/api/task?id="+encodeURIComponent(id)).then(
    task=>{ if (fullTasks.get(id)?.promise===promise) fullTasks.set(id,{signature,task}); return task; },
    e=>{ if (fullTasks.get(id)?.promise===promise) fullTasks.delete(id); throw e; });
  fullTasks.set(id,{signature,promise});
  return promise;
}
const messages={trust:"Trusted. Later ones like it go out without asking.",compose:"Started. Each task has its own agent.",instance_checkout:"Checkout added.",instance_join:"Paired. The instances now share work.",instance_rename:"Instance renamed.",instance_remove:"Instance removed and workspace key rotated.",orchestrator_prompt:"Message sent.",close_task:"Task closed.",ignorelist:"Ignore list saved.",app_finding:"Finding tracked.",chat_source_config:"Chat source saved.",suggestion_config:"Activity sources saved.",task:"Task created.",project:"Project saved.",report:"Investigation requested.",style:"Style preference submitted for review.",rule:"Rule saved.",settings:"Settings saved.",connect:"Connection saved.",feedback:"Feedback recorded.",answer:"Answer submitted.",reconcile:"Delivery outcome recorded.",dismiss:"Task dismissed.",disconnect:"Account disconnected.",demo:"Sample workspace loaded.",revert_skill:"Revision reverted."};
// While a change is saved, the open dialog or the pressed button can't be used again.
function holdControls(d,opener) {
  if (d.open) {
    d.setAttribute("aria-busy","true");
    d.querySelectorAll("button:not([disabled])").forEach(b=>{b.disabled=true;b.dataset.busy="1";});
  } else if (opener?.tagName==="BUTTON") opener.disabled=true;
}
function releaseControls(d,opener) {
  d.removeAttribute("aria-busy");
  d.querySelectorAll("[data-busy]").forEach(b=>{b.disabled=false;delete b.dataset.busy;});
  if ($("#stale") && !$("#stale").hidden) $("#dialog [data-action=approve]")?.setAttribute("disabled","");
  if (opener?.isConnected && !d.contains(opener)) opener.disabled=false;
}
const closesTicket=new Set(["approve","trust","retry","answer","feedback","reconcile","dismiss","close_task"]);
async function mutate(payload,message) {
  if (running) return;
  running=true;
  const d=$("#dialog"), ctx=dialogState, opener=document.activeElement;
  holdControls(d,opener);
  try {
    await request("/api/action",payload);
    if (payload.op==="auth_finish") ctx.flow=null;
    if (d.open) { if (ctx) formDrafts.delete(draftKey(ctx.type,ctx)); d.close(); }
    if (ticketId!=null && String(payload.id)===String(ticketId) && closesTicket.has(payload.op)) closeTicket();
    await refresh(); notify(message);
  } catch(e) {
    showError(e.message);
    if (payload.op==="auth_finish" && authOpen(ctx)) $("#form-error").insertAdjacentHTML("beforeend"," "+button("Start sign-in again","restart-signin",null,"secondary"));
    await refresh();
  } finally {
    running=false; releaseControls(d,opener);
  }
}
