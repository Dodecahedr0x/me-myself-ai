"use strict";

// Page events, keyboard and startup. Loads last.

// The desktop app calls this when a notification is clicked. A task not loaded yet opens after the next refresh.
// See docs/specs/dashboard.md#notifications.
window.openTaskFromNotification=id=>{
  if (loaded && findTask(id)) { notifiedTask=""; openTaskFromChat(id); return; }
  notifiedTask=String(id); void refresh();
};
document.addEventListener("click",event=>{
  const el=event.target.closest("[data-action]");
  closeOtherMenus(event.target,el);
  if (el&&!el.disabled) {
    if (event.detail && el.closest(".row-shortcuts,.scope-link")) el.focus({preventScroll:true});
    handleAction(el);
  }
  if (event.target.closest("#sidebar a")) closeMenu();
  if (pickerOpen && !el && event.target.isConnected && !event.target.closest("#active-projects")) togglePicker(false);
});
// An open menu closes on a press outside it or on one of its actions.
function closeOtherMenus(target,action) {
  for (const menu of document.querySelectorAll("details.more-menu[open]")) if (!menu.contains(target) || action && menu.querySelector(".menu").contains(action)) menu.open=false;
}
// What typing in a field changes, by the field's id.
const typedFields={
  "vps-host":value=>{hostDraft=value;},
  "chat-text":value=>{chatDraft=value;},
  "instruct-text":(value,el)=>{inboxDrafts.set(el.form.dataset.id,value);},
  "board-search":value=>{boardQuery=value;renderBoard();},
  "task-search":value=>{query=value;drawTaskList();},
  "activity-search":value=>{activityQuery=value;clearTimeout(activityTimer);activityTimer=setTimeout(drawActivity,250);},
  "palette-input":value=>{paletteIndex=0;renderPalette(value);}
};
document.addEventListener("input",event=>{
  const el=event.target;
  if (el.name==="refresh_token" && dialogState?.stage==="slack_token") askForIssuer(el);
  typedFields[el.id]?.(el.value,el);
  if (el.closest("#editor")) rememberForm();
});
// A Slack token that renews itself also needs the app that issued it.
function askForIssuer(el) {
  const rotating=Boolean(el.value.trim());
  $("#slack-issuer").hidden=!rotating;
  el.form.elements.client_id.required=rotating && !dialogState.registration.configured;
}
// What choosing a filter changes, by its id.
const chosenFilters={
  "board-instance":value=>{instanceFilter=value;renderBoard();},
  "inbox-project":value=>{inboxProject=value;localStorage.setItem("inbox-project",inboxProject);selectedTask=null;inboxNarrowOpen=false;renderInbox();},
  "task-project":value=>{projectFilter=value;drawTaskList();},
  "task-instance":value=>{instanceFilter=value;drawTaskList();},
  "activity-connection":value=>{location.hash=value?"activity?connection="+encodeURIComponent(value):"activity";},
  "learned-author":value=>{learnedAuthor=value;setIfChanged($("#learned-list"),learnedList());},
  "activity-project":value=>{activityProject=value;drawActivity();}
};
document.addEventListener("change",event=>{
  const el=event.target, {activeProject,priorityFor}=el.dataset;
  if (activeProject) { void setProjectActive(el); return; }
  if (priorityFor) { void setPriority(priorityFor,el.value); return; }
  if (el.name==="github-view") changeGitHubView(el.value);
  if (el.name==="mailPreset") applyMailPreset(el);
  chosenFilters[el.id]?.(el.value);
  if (el.closest("#editor")) rememberForm();
  if (el.name?.startsWith("set-")) settingChanged(el);
});
function changeGitHubView(view) {
  if (dialogState?.type==="github-work") void browseGitHub(dialogState.connection,view);
}
function applyMailPreset(el) {
  const [imap,smtp,port]=mailPresets[el.value]||["","","465"];
  for (const [key,value] of Object.entries({imap_host:imap,imap_port:"993",smtp_host:smtp,smtp_port:port})) el.form.elements.namedItem("cfg."+key).value=value;
}
const submittedForms={
  "instruct-form":form=>void sendInstruction(form),
  "chat-form":form=>void sendChat(form.elements.text.value),
  "auth-form":form=>void submitSignIn(form),
  "vps-form":()=>void vpsStart($("#vps-host").value.trim()),
  "vps-password-form"() {
    const field=$("#vps-password"), password=field.value; field.value="";
    void setupMutate({op:"vps_password",password});
  },
  editor:submitEditor
};
document.addEventListener("submit",event=>{
  const submit=submittedForms[event.target.id];
  if (submit) { event.preventDefault(); submit(event.target); }
});
const chosenFolders=form=>new FormData(form).getAll("repo").map(p=>p.trim()).filter(Boolean);
// Forms whose request is more than their fields and the id they were opened with. Null when the form says what is missing.
const editorPayloads={
  answer:(payload,ctx)=>({...payload,version:ctx.version}),
  trust:({op},ctx)=>({op,end_dry:ctx.dry,...(ctx.id!=null?{id:ctx.id,version:ctx.version}:{project:ctx.project,kind:ctx.kind})}),
  set_exclusion:({op},{scope,value,ignored})=>({op,scope,value,ignored}),
  ignorelist:({op,repositories},ctx,form)=>({op,projects:new FormData(form).getAll("ignored_project"),repositories:repositories.split(/\r?\n/).map(v=>v.trim()).filter(Boolean)}),
  project:({repo,...payload},ctx,form)=>({...payload,repos:chosenFolders(form)}),
  chat_source_config:({op,folder},ctx)=>({op,provider:ctx.kind,enabled:true,folder:folder||""}),
  suggestion_config:({op,foreground},ctx,form)=>({op,foreground:foreground==="true",folders:chosenFolders(form)}),
  settings:payload=>({...payload,dry:payload.dry==="true"}),
  instance_remove:(payload,ctx)=>({...payload,peer:ctx.peer}),
  connect({op,label,secret,...fields},ctx) {
    const config=Object.fromEntries(Object.entries(fields).filter(([key])=>key.startsWith("cfg.")).map(([key,value])=>[key.slice(4),value]));
    return {op,kind:ctx.kind,label,secret,config,...(ctx.id?{id:ctx.id}:{})};
  },
  reconcile({op,outcome,number},{id,version}) {
    if (!outcome) { showError("Choose the outcome verified at the provider."); return null; }
    const payload={op,id,version,delivered:outcome==="yes"};
    if (!payload.delivered || number===undefined) return payload;
    if (!Number.isSafeInteger(Number(number)) || Number(number)<1) { showError("Enter the verified GitHub number."); return null; }
    return {...payload,number:Number(number)};
  }
};
function submitEditor(form) {
  const ctx=dialogState, op=ctx.type, fields={op,...Object.fromEntries(new FormData(form)),...(ctx.id!=null?{id:ctx.id}:{})};
  const payload=Object.hasOwn(editorPayloads,op)?editorPayloads[op](fields,ctx,form):fields;
  if (payload) void mutate(payload,op==="set_exclusion"?ctx.value+(ctx.ignored?" added to the ignore list.":" removed from the ignore list."):messages[op]);
}
$("#dialog").addEventListener("cancel",e=>{if(running)e.preventDefault();});
$("#dialog").addEventListener("close",()=>{
  if ($("#dialog").open) return;
  cancelSignIn(dialogState);dialogState=null;$("#dialog-body").replaceChildren();
  if (document.activeElement===document.body) returnFocus();
  invoker=null;
});
// Back to what opened the dialog, or to the same task's button when the page was redrawn.
function returnFocus() {
  const sameTask=invoker?.dataset.id ? [...document.querySelectorAll(".task-entry button")].filter(b=>b.dataset.id===invoker.dataset.id) : [];
  const target=invoker?.isConnected?invoker:sameTask.find(b=>b.dataset.action===invoker.dataset.action) || sameTask[0] || $("#main");
  target.focus({preventScroll:true});
}
// A press that starts inside, such as selecting text, never closes the ticket window.
let pressedOutside=false;
$("#ticket").addEventListener("pointerdown",e=>{pressedOutside=e.target===e.currentTarget;});
$("#ticket").addEventListener("click",e=>{if(pressedOutside && e.target===e.currentTarget)closeTicket();});
$("#ticket").addEventListener("close",()=>{
  const id=String(ticketId); ticketId=null; document.body.append($("#notice"));
  $("#ticket-foot").innerHTML=""; delete $("#ticket-foot").dataset.signature;
  if (activeView==="board") (document.querySelector('.board-card[data-card="'+CSS.escape(id)+'"] .card-open')||$("#main")).focus({preventScroll:true});
});
$("#scrim").addEventListener("click",closeMenu);
// Keys that act on the open card, in the inbox and in the ticket window. True when the key was used.
function cardKey(e,t,card,visible=true) {
  const key=e.key.toLowerCase();
  if (key==="s") toggleSummary(card);
  else if (!t) return false;
  else if (visible && /^[1-9]$/.test(e.key)) pressOption(card,card.querySelectorAll('[data-action="pick-option"]')[Number(e.key)-1]);
  else if (visible && key==="e") { if (!pressOption(card,card.querySelector(".option.recommended"))) notify("No recommended option here. Pick a number or press R to reply."); }
  else if (key==="r") handleAction({dataset:{action:"inbox-instruct",id:t.id}});
  else if (key==="l") openLater(t.id);
  else return false;
  e.preventDefault(); return true;
}
// An approval is pressed only while the proposal it approves is on the card.
function pressOption(card,option) {
  if (!option || option.disabled) return false;
  if (option.dataset.kind==="approve" && !card.querySelector(".proposal")) return false;
  option.click(); return true;
}
function toggleSummary(card) {
  summaryHidden=!summaryHidden; localStorage.setItem("inbox-summary",summaryHidden?"hidden":"shown");
  card.querySelector(".card-summary")?.toggleAttribute("hidden",summaryHidden);
}
// Each step returns true when the key is its own, which ends the search. The order matters: what is on top comes first.
const keySteps=[submitKey,taskLinkKey,paletteKey,ticketKey,escapeKey,anywhereKey,inboxKey,boardKey,rowKey,tabKey,menuKey];
document.addEventListener("keydown",e=>{ keySteps.some(step=>step(e)); });
const plainKey=e=>!e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && !e.repeat && !e.isComposing;
const freeKey=e=>plainKey(e) && !typing(e.target) && !$("#dialog").open;
const listSteps={j:1,k:-1,arrowdown:1,arrowup:-1};
const sideSteps={ArrowLeft:-1,ArrowRight:1};
function submitKey(e) {
  if (!["instruct-text","chat-text"].includes(e.target.id) || e.key!=="Enter" || !(e.metaKey||e.ctrlKey)) return false;
  e.preventDefault(); e.target.form.requestSubmit(); return true;
}
function taskLinkKey(e) {
  if (!e.target.matches?.("a.task-ref[role=button]") || !["Enter"," "].includes(e.key)) return false;
  e.preventDefault(); e.target.click(); return true;
}
function paletteKey(e) {
  if (!$("#dialog").open) {
    if (!(e.metaKey||e.ctrlKey) || e.key.toLowerCase()!=="k") return false;
    e.preventDefault(); openPalette(); return true;
  }
  if (dialogState?.type!=="palette") return false;
  const by={ArrowDown:1,ArrowUp:-1}[e.key];
  if (by && paletteItems.length) {
    e.preventDefault(); paletteIndex=(paletteIndex+by+paletteItems.length)%paletteItems.length; renderPalette($("#palette-input").value);
  } else if (e.key==="Enter") { e.preventDefault(); runPalette(paletteIndex); }
  return true;
}
// Esc closes the ticket window by itself; the page behind it must not move.
function ticketKey(e) {
  if (ticketId==null || $("#dialog").open) return false;
  if (e.key==="Escape" || !freeKey(e) || running) return true;
  const key=e.key.toLowerCase();
  if (key==="z") { e.preventDefault(); void undoLast(); return true; }
  if (key==="j" || key==="k") { e.preventDefault(); stepTicket(listSteps[key]); return true; }
  if (cardKey(e,findTask(ticketId),$("#ticket-main"))) return true;
  return !(e.target.closest(".detail-tabs") && sideSteps[e.key]);
}
function escapeKey(e) {
  if (e.key!=="Escape" || $("#dialog").open) return false;
  if (pickerOpen) { togglePicker(false); $("#active-button")?.focus(); return true; }
  if (document.body.classList.contains("menu-open")) return false;
  if (e.target.id==="instruct-text") { e.target.blur(); document.querySelector('.inbox-row.selected .task-open')?.focus(); return true; }
  if (activeView==="inbox" && inboxNarrowOpen) { handleAction({dataset:{action:"inbox-back"}}); return true; }
  if (activeView==="board") { location.hash="inbox"; return true; }
  return false;
}
function anywhereKey(e) {
  if (!freeKey(e) || running) return false;
  const key=e.key.toLowerCase();
  if (key==="n") handleAction({dataset:{action:"task"}});
  else if (key==="b" && ["inbox","board"].includes(activeView)) location.hash=activeView==="board"?"inbox":"board";
  else if (key==="z") void undoLast();
  else return false;
  e.preventDefault(); return true;
}
// Option keys act only on a card that is on screen, so E never approves a proposal you cannot see.
const cardOnScreen=card=>card && card.getClientRects().length>0 && getComputedStyle(card.closest(".inbox-detail")).display!=="none";
function inboxKey(e) {
  if (activeView!=="inbox" || !freeKey(e) || running) return false;
  const key=e.key.toLowerCase(), card=$("#inbox-detail");
  if (inboxStep(e,key)) return true;
  if (selectedTask===HERMES && key==="r") { e.preventDefault(); $("#chat-text")?.focus(); return true; }
  if (cardKey(e,findTask(selectedTask),card,cardOnScreen(card))) return true;
  const row=e.key==="Enter" && !e.target.matches("button,a") && e.target.closest(".inbox-row");
  if (row) selectInboxTask(row.dataset.row);
  return !!row;
}
// J, K and the arrows move the selection, except where the arrows belong to the card's tabs.
function inboxStep(e,key) {
  const by=listSteps[key], ids=[...document.querySelectorAll(".inbox-row")].map(r=>r.dataset.row);
  if (!by || !ids.length || key.startsWith("arrow") && e.target.closest(".detail-tabs")) return false;
  const at=ids.indexOf(String(selectedTask)), next=at<0?0:Math.min(ids.length-1,Math.max(0,at+by));
  e.preventDefault(); selectInboxTask(ids[next],{focus:true,open:false}); return true;
}
function boardKey(e) {
  if (activeView!=="board" || !freeKey(e) || ticketId!=null) return false;
  const across=sideSteps[e.key], down=listSteps[e.key.toLowerCase()];
  if (across || down) {
    e.preventDefault();
    if (across) { boardColumn+=across; boardRow=0; } else boardRow+=down;
    renderBoard(); $("#board .board-card.selected .card-open")?.focus(); return true;
  }
  if (e.key!=="Enter" || e.target.matches("button,a")) return false;
  const t=boardTasks().get(boardColumns[Math.max(0,Math.min(boardColumns.length-1,boardColumn))].id)[boardRow];
  if (t) openFromBoard(t.id);
  return true;
}
// A letter presses the matching shortcut of the focused row in the task list.
function rowKey(e) {
  const row=activeView==="inbox"?null:e.target.closest(".task-entry");
  if (!row || $("#dialog").open || running || !plainKey(e) || !/^[a-z]$/i.test(e.key)) return false;
  const shortcut=row.querySelector('[aria-keyshortcuts="'+e.key.toUpperCase()+'"]');
  if (!shortcut) return false;
  e.preventDefault(); shortcut.click(); return true;
}
function tabKey(e) {
  const inCard=e.target.matches('.detail-tabs [role="tab"]'), by=sideSteps[e.key];
  if (!inCard && !e.target.matches('.task-tabs [role="tab"]')) return false;
  const tabs=[...e.target.parentElement.children], ends=inCard?{}:{Home:0,End:tabs.length-1};
  const next=by?(tabs.indexOf(e.target)+by+tabs.length)%tabs.length:ends[e.key];
  if (next===undefined) return false;
  e.preventDefault();
  if (inCard) tabs[next].click(); else selectTaskTab(tabs[next]);
  return true;
}
function menuKey(e) {
  if (e.key!=="Escape" || !document.body.classList.contains("menu-open")) return false;
  closeMenu(); $(".menu-toggle")?.focus(); return true;
}
window.addEventListener("hashchange",()=>{if($("#dialog").open)$("#dialog").close();closeTicket();pickerOpen=false;render();$("#main").focus({preventScroll:true});});
document.addEventListener("visibilitychange",()=>{if(!document.hidden){markReturn();void refresh();}});
render(); void getSchemas(); void refresh();
setInterval(()=>{if(!document.hidden)void refresh();},5000);
