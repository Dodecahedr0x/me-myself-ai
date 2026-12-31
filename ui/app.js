"use strict";

// Page events, keyboard and startup. Loads last.
window.openTaskFromNotification=id=>{
  if (loaded && findTask(id)) { notifiedTask=""; openTaskFromChat(id); return; }
  notifiedTask=String(id); void refresh();
};
document.addEventListener("click",event=>{
  const el=event.target.closest("[data-action]");
  for (const menu of document.querySelectorAll("details.more-menu[open]")) if (!menu.contains(event.target) || el && menu.querySelector(".menu").contains(el)) menu.open=false;
  if (el&&!el.disabled) {
    if (event.detail && el.closest(".row-shortcuts,.scope-link")) el.focus({preventScroll:true});
    handleAction(el);
  }
  if (event.target.closest("#sidebar a")) closeMenu();
  if (pickerOpen && !el && event.target.isConnected && !event.target.closest("#active-projects")) togglePicker(false);
});
document.addEventListener("input",event=>{
  if (event.target.name==="refresh_token" && dialogState?.stage==="slack_token") {
    const rotating=Boolean(event.target.value.trim());
    $("#slack-issuer").hidden=!rotating;
    event.target.form.elements.client_id.required=rotating && !dialogState.registration.configured;
  }
  const el=event.target;
  if (el.id==="vps-host") hostDraft=el.value;
  if (el.id==="chat-text") chatDraft=el.value;
  if (el.id==="instruct-text") inboxDrafts.set(el.form.dataset.id,el.value);
  if (el.id==="board-search") {boardQuery=el.value;renderBoard();}
  if (el.id==="task-search") {query=el.value;setIfChanged($("#task-list"),taskList());}
  if (el.id==="activity-search") {activityQuery=el.value;clearTimeout(activityTimer);activityTimer=setTimeout(drawActivity,250);}
  if (el.closest("#editor")) rememberForm();
});
document.addEventListener("change",event=>{
  if (event.target.name==="github-view" && dialogState?.type==="github-work") void browseGitHub(dialogState.connection,event.target.value);
  if (event.target.name==="mailPreset") {
    const [imap,smtp,port]=mailPresets[event.target.value]||["","","465"];
    const fields=event.target.form.elements;
    for (const [key,value] of Object.entries({imap_host:imap,imap_port:"993",smtp_host:smtp,smtp_port:port})) fields.namedItem("cfg."+key).value=value;
  }
  if (event.target.dataset.activeProject) {void setProjectActive(event.target);return;}
  if (event.target.id==="board-instance") {instanceFilter=event.target.value;renderBoard();}
  if (event.target.dataset.priorityFor) {void setPriority(event.target.dataset.priorityFor,event.target.value);return;}
  if (event.target.id==="inbox-project") {inboxProject=event.target.value;localStorage.setItem("inbox-project",inboxProject);selectedTask=null;inboxNarrowOpen=false;renderInbox();}
  if (event.target.id==="task-project") {projectFilter=event.target.value;setIfChanged($("#task-list"),taskList());}
  if (event.target.id==="task-instance") {instanceFilter=event.target.value;setIfChanged($("#task-list"),taskList());}
  if (event.target.id==="activity-connection") location.hash = event.target.value?"activity?connection="+encodeURIComponent(event.target.value):"activity";
  if (event.target.id==="learned-author") {learnedAuthor=event.target.value;setIfChanged($("#learned-list"),learnedList());}
  if (event.target.id==="activity-project") {activityProject=event.target.value;setIfChanged($("#activity-list"),activityList());}
  if (event.target.closest("#editor")) rememberForm();
  if (event.target.name?.startsWith("set-")) settingChanged(event.target);
});
document.addEventListener("submit",event=>{
  if (event.target.id==="instruct-form") {event.preventDefault();void sendInstruction(event.target);return;}
  if (event.target.id==="chat-form") {event.preventDefault();void sendChat(event.target.elements.text.value);return;}
  if (event.target.id==="auth-form") {event.preventDefault();void submitSignIn(event.target);return;}
  if (event.target.id==="vps-form") {event.preventDefault();void vpsStart($("#vps-host").value.trim());return;}
  if (event.target.id==="vps-password-form") {
    event.preventDefault();
    const field=$("#vps-password"), password=field.value; field.value="";
    void setupMutate({op:"vps_password",password});
    return;
  }
  if (event.target.id!=="editor") return;
  event.preventDefault();
  const form=event.target, ctx=dialogState, fields=Object.fromEntries(new FormData(form)), op=ctx.type;
  let payload={op,...fields};
  if (ctx.id!=null) payload.id=ctx.id;
  if (op==="answer") payload.version=ctx.version;
  if (op==="trust") payload={op,end_dry:ctx.dry,...(ctx.id!=null?{id:ctx.id,version:ctx.version}:{project:ctx.project,kind:ctx.kind})};
  if (op==="task") payload.priority=Number(fields.priority);
  if (op==="set_exclusion") payload={op,scope:ctx.scope,value:ctx.value,ignored:ctx.ignored};
  if (op==="ignorelist") payload={op,projects:new FormData(form).getAll("ignored_project"),repositories:fields.repositories.split(/\r?\n/).map(v=>v.trim()).filter(Boolean)};
  if (op==="project") {delete payload.repo;payload.repos=new FormData(form).getAll("repo").map(p=>p.trim()).filter(Boolean);}
  if (op==="chat_source_config") payload={op,provider:dialogState.kind,enabled:true,folder:fields.folder||""};
  if (op==="suggestion_config") payload={op,foreground:fields.foreground==="true",folders:new FormData(form).getAll("repo").map(p=>p.trim()).filter(Boolean)};
  if (op==="settings") { payload.dry=fields.dry==="true"; if ("slots" in fields) payload.slots=Number(fields.slots||0); }
  if (ctx.peer) payload.peer=ctx.peer;
  if (ctx.items) payload.items=ctx.items;
  if (op==="connect") {
    payload={op,kind:ctx.kind,label:fields.label,secret:fields.secret,config:{}};
    if (ctx.id) payload.id=ctx.id;
    for (const [key,val] of Object.entries(fields)) if (key.startsWith("cfg.")) payload.config[key.slice(4)]=val;
  }
  if (op==="reconcile") {
    if (!fields.outcome) {showError("Choose the outcome verified at the provider.");return;}
    payload={op,id:ctx.id,version:ctx.version,delivered:fields.outcome==="yes"};
    if (payload.delivered && fields.number!==undefined) {
      if (!Number.isSafeInteger(Number(fields.number)) || Number(fields.number)<1) {showError("Enter the verified GitHub number.");return;}
      payload.number=Number(fields.number);
    }
  }
  void mutate(payload,op==="set_exclusion"?ctx.value+(ctx.ignored?" added to the ignore list.":" removed from the ignore list."):messages[op]);
});
$("#dialog").addEventListener("cancel",e=>{if(running)e.preventDefault();});
$("#dialog").addEventListener("close",()=>{
  if ($("#dialog").open) return;
  cancelSignIn(dialogState);dialogState=null;$("#dialog-body").replaceChildren();
  if (document.activeElement===document.body) {
    const sameTask=invoker?.dataset.id ? [...document.querySelectorAll(".task-entry button")].filter(b=>b.dataset.id===invoker.dataset.id) : [];
    const target=invoker?.isConnected?invoker:sameTask.find(b=>b.dataset.action===invoker.dataset.action) || sameTask[0] || $("#main");
    target.focus({preventScroll:true});
  }
  invoker=null;
});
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
  const press=option=>{
    if (!option || option.disabled) return false;
    if (option.dataset.kind==="approve" && !card.querySelector(".proposal")) return false;
    option.click(); return true;
  };
  if (t && visible && /^[1-9]$/.test(e.key)) press(card.querySelectorAll('[data-action="pick-option"]')[Number(e.key)-1]);
  else if (t && visible && key==="e") { if (!press(card.querySelector(".option.recommended"))) notify("No recommended option here. Pick a number or press R to reply."); }
  else if (t && key==="r") handleAction({dataset:{action:"inbox-instruct",id:t.id}});
  else if (t && key==="l") openLater(t.id);
  else if (key==="s") {
    summaryHidden=!summaryHidden; localStorage.setItem("inbox-summary",summaryHidden?"hidden":"shown");
    card.querySelector(".card-summary")?.toggleAttribute("hidden",summaryHidden);
  } else return false;
  e.preventDefault(); return true;
}
document.addEventListener("keydown",e=>{
  if ((e.target.id==="instruct-text" || e.target.id==="chat-text") && e.key==="Enter" && (e.metaKey||e.ctrlKey)) {e.preventDefault();e.target.form.requestSubmit();return;}
  if (e.target.matches?.("a.task-ref[role=button]") && (e.key==="Enter" || e.key===" ")) {e.preventDefault();e.target.click();return;}
  const plainKey=!e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && !e.repeat && !e.isComposing;
  if ($("#dialog").open && dialogState?.type==="palette") {
    if (["ArrowDown","ArrowUp"].includes(e.key) && paletteItems.length) {
      e.preventDefault(); paletteIndex=(paletteIndex+(e.key==="ArrowDown"?1:-1)+paletteItems.length)%paletteItems.length; renderPalette($("#palette-input").value); return;
    }
    if (e.key==="Enter") {e.preventDefault(); runPalette(paletteIndex); return;}
    return;
  }
  if ((e.metaKey||e.ctrlKey) && e.key.toLowerCase()==="k" && !$("#dialog").open) {e.preventDefault(); openPalette(); return;}
  const free=plainKey && !typing(e.target) && !$("#dialog").open;
  const key=e.key.toLowerCase();
  // Esc closes the ticket window by itself; the page behind it must not move.
  if (ticketId!=null && !$("#dialog").open) {
    if (e.key==="Escape" || !free || running) return;
    if (key==="z") {e.preventDefault(); void undoLast(); return;}
    if (key==="j" || key==="k") {e.preventDefault(); stepTicket(key==="j"?1:-1); return;}
    if (cardKey(e,findTask(ticketId),$("#ticket-main"))) return;
    if (!e.target.closest(".detail-tabs") || !["ArrowLeft","ArrowRight"].includes(e.key)) return;
  }
  if (e.key==="Escape" && pickerOpen && !$("#dialog").open) {togglePicker(false); $("#active-button")?.focus(); return;}
  if (e.key==="Escape" && !$("#dialog").open && !document.body.classList.contains("menu-open")) {
    if (e.target.id==="instruct-text") {e.target.blur(); document.querySelector('.inbox-row.selected .task-open')?.focus(); return;}
    if (activeView==="inbox" && inboxNarrowOpen) {handleAction({dataset:{action:"inbox-back"}}); return;}
    if (activeView==="board") {location.hash="inbox"; return;}
  }
  if (free && !running) {
    if (key==="n") {e.preventDefault(); handleAction({dataset:{action:"task"}}); return;}
    if (key==="b" && ["inbox","board"].includes(activeView)) {e.preventDefault(); location.hash=activeView==="board"?"inbox":"board"; return;}
    if (key==="z") {e.preventDefault(); void undoLast(); return;}
  }
  if (activeView==="inbox" && free && !running) {
    if (key==="j" || key==="k" || e.key==="ArrowDown" && !e.target.closest(".detail-tabs") || e.key==="ArrowUp" && !e.target.closest(".detail-tabs")) {
      const ids=[...document.querySelectorAll(".inbox-row")].map(r=>r.dataset.row);
      if (ids.length) {
        const at=ids.indexOf(String(selectedTask)), down=key==="j"||e.key==="ArrowDown";
        const next=at<0?0:Math.min(ids.length-1,Math.max(0,at+(down?1:-1)));
        e.preventDefault(); selectInboxTask(ids[next],{focusRow:true,open:false}); return;
      }
    }
    const t=selectedTask!=null?findTask(selectedTask):null;
    // Option keys act only on a card that is on screen, so E never approves a proposal you cannot see.
    const card=$("#inbox-detail"), visible=card && card.getClientRects().length>0 && getComputedStyle(card.closest(".inbox-detail")).display!=="none";
    if (selectedTask===HERMES && key==="r") {e.preventDefault(); $("#chat-text")?.focus(); return;}
    if (cardKey(e,t,card,visible)) return;
    if (e.key==="Enter" && e.target.closest(".inbox-row") && !e.target.matches("button,a")) {selectInboxTask(e.target.closest(".inbox-row").dataset.row);return;}
  }
  if (activeView==="board" && free && ticketId==null) {
    const cols=boardTasks();
    if (["ArrowLeft","ArrowRight"].includes(e.key)) {e.preventDefault(); boardColumn+=e.key==="ArrowRight"?1:-1; boardRow=0; renderBoard(); $("#board .board-card.selected .card-open")?.focus(); return;}
    if (key==="j" || key==="k" || ["ArrowDown","ArrowUp"].includes(e.key)) {e.preventDefault(); boardRow+=key==="j"||e.key==="ArrowDown"?1:-1; renderBoard(); $("#board .board-card.selected .card-open")?.focus(); return;}
    if (e.key==="Enter" && !e.target.matches("button,a")) {const t=cols.get(boardColumns[Math.max(0,Math.min(boardColumns.length-1,boardColumn))].id)[boardRow]; if (t) openFromBoard(t.id); return;}
  }
  const row=activeView==="inbox"?null:e.target.closest(".task-entry");
  if (row && !$("#dialog").open && !running && !e.repeat && !e.isComposing &&
      !e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && /^[a-z]$/i.test(e.key)) {
    const shortcut=row.querySelector('[aria-keyshortcuts="'+e.key.toUpperCase()+'"]');
    if (shortcut) {e.preventDefault(); shortcut.click(); return;}
  }
  if (e.target.matches('.detail-tabs [role="tab"]') && ["ArrowLeft","ArrowRight"].includes(e.key)) {
    const tabs=[...e.target.parentElement.children], index=tabs.indexOf(e.target);
    e.preventDefault(); tabs[(index+(e.key==="ArrowRight"?1:-1)+tabs.length)%tabs.length].click(); return;
  }
  if (e.target.matches('.task-tabs [role="tab"]') && ["ArrowLeft","ArrowRight","Home","End"].includes(e.key)) {
    const tabs=[...e.target.parentElement.children], index=tabs.indexOf(e.target);
    const next=e.key==="Home"?0:e.key==="End"?tabs.length-1:(index+(e.key==="ArrowRight"?1:-1)+tabs.length)%tabs.length;
    e.preventDefault(); selectTaskTab(tabs[next]); return;
  }
  if (e.key==="Escape" && document.body.classList.contains("menu-open")) {closeMenu();$(".menu-toggle")?.focus();}
});
document.addEventListener("input",event=>{ if (event.target.id==="palette-input") {paletteIndex=0; renderPalette(event.target.value);} });
window.addEventListener("hashchange",()=>{if($("#dialog").open)$("#dialog").close();closeTicket();pickerOpen=false;render();$("#main").focus({preventScroll:true});});
document.addEventListener("visibilitychange",()=>{if(!document.hidden){markReturn();void refresh();}});
render(); void getSchemas(); void refresh();
setInterval(()=>{if(!document.hidden)void refresh();},5000);
