"use strict";

// The board and its ticket window. See docs/specs/ticket-board.md.
const boardColumns=[
  {id:"backlog",label:"Backlog",statuses:groups.backlog,empty:"New activity lands here."},
  {id:"todo",label:"Todo",statuses:["queued","scheduled"],empty:"Nothing waiting for an agent."},
  {id:"progress",label:"In progress",statuses:["working","sending"],empty:"No agent is working."},
  {id:"checking",label:"Agent review",statuses:["reviewing"],empty:"Nothing to check."},
  {id:"human",label:"Needs you",statuses:groups.attention,empty:"Nothing needs you."},
  {id:"done",label:"Done",statuses:groups.completed,empty:"Nothing finished in the last 7 days."}
];
const BOARD_DAYS=7, BOARD_LIMIT=100;
let boardColumn=4, boardRow=0, boardQuery="", pickerOpen=false, draggedTask=null;
const columnOf=t=>boardColumns.find(c=>c.statuses.includes(t.status));
// How far a ticket has come, as a filling circle.
function stageMark(id) {
  const fill={progress:.5,checking:.75,human:.75}[id];
  const inner=id==="done"?'<circle cx="8" cy="8" r="7" fill="currentColor"/><path d="m5 8.2 2.1 2.1L11 6.2" fill="none" stroke="#fff" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>':
    '<circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.6"'+(id==="backlog"?' stroke-dasharray="1.9 1.87"':"")+'/>'+
    (fill?'<circle cx="8" cy="8" r="2" fill="none" stroke="currentColor" stroke-width="4" stroke-dasharray="'+(fill*12.57).toFixed(2)+' 12.57" transform="rotate(-90 8 8)"/>':"");
  return '<svg class="stage-mark '+id+'" aria-hidden="true" width="15" height="15" viewBox="0 0 16 16">'+inner+'</svg>';
}
function cardNote(t) {
  const r=lastReview(t), first=text=>plain(text).split("\n").map(s=>s.trim()).find(Boolean)||"";
  switch (t.status) {
    case "backlog": return ["","Waiting for an agent to judge it"];
    case "queued": return t.required_changes?.length?["changes",r?.summary||t.required_changes[0]]:["",""];
    case "scheduled": return ["","Starts "+fullDate(t.due)];
    case "working": return ["live",t.required_changes?.length?"Making the requested changes":"Agent at work"];
    case "sending": return ["live","Sending to "+(t.destination||"its destination")];
    case "reviewing": return ["live","Another agent is checking this"];
    case "review": if (snoozed(t)) return ["","Put off until "+fullDate(t.snoozed_until)]; return r && r.verdict!=="pass"?["changes",r.summary]:["",r?.summary||"Ready for your approval"];
    case "question": return ["",first(t.question)];
    case "failed": return ["bad",errorHead(t)];
    case "uncertain": return ["bad","Check whether it was delivered"];
    default: return ["",""];
  }
}
function boardCard(t,selected) {
  const {name}=taskContext(t).find(([label])=>label==="Source")?.[2]||{name:"Local"};
  const number=prNumber(t), place=taskRepository(t)||t.project, [tone,note]=cardNote(t);
  const pill=t.status==="queued" && t.required_changes?.length?'<span class="pill decision">Changes requested</span>':inboxKind(t)?inboxPill(t):"";
  const kind=t.kind && t.kind!=="task"?'<span class="card-tag">'+esc(titleCase(t.kind))+'</span>':"";
  return '<article class="board-card'+(tone==="live"?" live":"")+(selected?" selected":"")+'" draggable="true" data-card="'+esc(t.id)+'">'+
    '<div class="card-place">'+sourceMark(name,13)+'<span>'+esc(String(place).split("/").slice(-2).join("/"))+(number?" #"+esc(number):"")+'</span>'+(t.owner?'<small title="Instance that owns this task">'+esc(t.owner)+'</small>':"")+'</div>'+
    '<button type="button" class="card-open" data-action="board-open" data-id="'+esc(t.id)+'">'+esc(t.title)+'</button>'+
    (note?'<p class="card-note '+tone+'">'+(tone==="live"?"<i></i>":"")+'<span>'+esc(note.slice(0,180))+'</span></p>':"")+
    '<div class="card-foot">'+priorityMark(priorityOf(t))+pill+kind+'<time title="'+esc(fullDate(t.created))+'">'+esc(relativeDate(t.created))+'</time></div></article>';
}
function boardTasks() {
  const term=boardQuery.trim().toLowerCase(), since=Date.now()/1000-BOARD_DAYS*86400, events=lastEvents();
  const off=offProjects();
  const when=t=>events.get(String(t.id))||Number(t.created||0);
  const found=new Map(boardColumns.map(c=>[c.id,[]]));
  for (const t of state.tasks) {
    const column=columnOf(t);
    if (!column || off.has(t.project) || instanceFilter && t.owner!==instanceFilter) continue;
    if (column.id==="done" && when(t)<since) continue;
    if (term && ![t.title,t.body,t.kind,...taskContext(t).map(([,v])=>v)].some(v=>plain(v).toLowerCase().includes(term))) continue;
    found.get(column.id).push(t);
  }
  for (const [id,list] of found) list.sort(id==="done"?(a,b)=>when(b)-when(a):byImportance);
  return found;
}
const boardSkeleton='<div class="board-page"><div class="filters board-filters"><div id="board-search-slot"></div><div class="active-projects" id="active-projects"></div><div id="board-instance-slot"></div></div><div class="board" id="board">'+boardColumns.map(c=>
  '<section class="board-column" data-column="'+c.id+'" aria-label="'+c.label+'"><header id="board-head-'+c.id+'"></header><div class="board-cards" id="board-cards-'+c.id+'"></div></section>').join("")+'</div></div>';
function renderBoard() {
  if (draggedTask!=null) return; // Replacing the card would cancel the drag.
  const search=$("#board-search-slot"), instance=$("#board-instance-slot"), off=offProjects();
  if (!search.contains(document.activeElement)) setIfChanged(search,searchInput("board-search",boardQuery,"Search tasks"));
  if (!instance.contains(document.activeElement)) setIfChanged(instance,instanceSelect().replace("task-instance","board-instance"));
  setIfChanged($("#active-projects"),projectPicker());
  const declined=state.tasks.filter(t=>t.status==="skipped" && t.declined && !off.has(t.project)).length;
  const cols=boardTasks();
  boardColumn=Math.max(0,Math.min(boardColumns.length-1,boardColumn));
  boardRow=Math.max(0,Math.min(cols.get(boardColumns[boardColumn].id).length-1,boardRow));
  for (const [id,list] of cols) {
    const column=boardColumns.find(c=>c.id===id);
    setIfChanged($("#board-head-"+id),stageMark(id)+'<h2>'+column.label+'</h2><span class="board-count">'+list.length+'</span>'+
      (id==="todo"?'<button type="button" class="iconbtn plain" data-action="task" aria-label="New task" title="New task">'+icon("add",15)+'</button>':""));
    const more=list.length>BOARD_LIMIT?'<p class="board-more">'+(list.length-BOARD_LIMIT)+' more. '+link("Open the list","tasks")+'</p>':"";
    const left=id==="backlog" && declined?'<button type="button" class="board-more" data-action="filter" data-filter="inactive">'+declined+' not promoted</button>':"";
    const none=id==="backlog" && !state.connections.length?'<p class="board-empty">Connect an account and its activity lands here.<br>'+link("Connect an account","connections")+'</p>':'<p class="board-empty">'+(boardQuery||instanceFilter?"No matching tasks.":column.empty)+'</p>';
    setIfChanged($("#board-cards-"+id),(list.length?list.slice(0,BOARD_LIMIT).map((t,i)=>boardCard(t,boardColumns[boardColumn].id===id && boardRow===i)).join(""):none)+more+left);
  }
  renderTicket();
}
// Active projects: the ignore list's projects, the other way round. See docs/specs/ticket-board.md#active-projects.
function offProjects() {
  const off=state.ignorelist?.projects||[];
  return new Set(state.projects.filter(p=>!p.global && off.some(name=>inProject(name,p.name))).map(p=>p.name));
}
function projectPicker() {
  const off=offProjects(), direct=state.ignorelist?.projects||[], repos=(state.ignorelist?.repositories||[]).length;
  const listed=listedProjects().filter(p=>!p.global), on=listed.filter(p=>!off.has(p.name)).map(p=>p.name);
  const names=!listed.length?"None yet":!on.length?"None":on.length===listed.length?"All":on.slice(0,2).join(", ")+(on.length>2?" +"+(on.length-2):"");
  const depth=p=>{let n=0; for (let at=p;n<4 && (at=state.projects.find(x=>x.name===at.parent)) && !at.global;) n++; return n;};
  const rows=listed.map(p=>{
    const open=state.tasks.filter(t=>t.project===p.name && (t.status==="paused" || columnOf(t) && t.status!=="done"));
    const count=open.length?open.length+" ticket"+(open.length===1?"":"s"):"No tickets";
    const paused=open.filter(t=>t.status==="paused").length, needs=open.filter(inboxKind).length;
    const parent=direct.find(name=>name!==p.name && inProject(name,p.name));
    const note=[count+(off.has(p.name) && open.length?" paused":""),!off.has(p.name) && paused?paused+" paused":"",!off.has(p.name) && needs?needs+" need"+(needs===1?"s":"")+" you":"",parent?"off with "+parent:""].filter(Boolean).join(" · ");
    return '<label class="active-project'+(off.has(p.name)?" off":"")+'" style="--depth:'+depth(p)+'"><span><strong>'+esc(p.name)+'</strong><small>'+esc(note)+'</small></span>'+
      '<input type="checkbox" role="switch" id="active-'+esc(p.name)+'" data-active-project="'+esc(p.name)+'" '+(off.has(p.name)?"":"checked")+(parent?" disabled":"")+'><i aria-hidden="true"></i></label>';
  }).join("");
  return '<button type="button" class="active-button" id="active-button" data-action="active-projects" aria-expanded="'+pickerOpen+'" aria-controls="active-panel">'+icon("projects",15)+'<span>Active projects</span><strong>'+esc(names)+'</strong>'+icon("down",14)+'</button>'+
    (pickerOpen?'<div class="active-panel" id="active-panel" role="group" aria-label="Active projects"><header><strong>Active projects</strong><p>Agents work only on these. The board shows only their tickets.</p></header>'+
      '<div class="active-list">'+(rows||empty("No projects yet.",button("Add project","project","add","quiet")))+'</div>'+
      '<div class="active-project fixed"><span><strong>No project yet</strong><small>New items an agent has not sorted</small></span><em>Always on</em></div>'+
      (repos?'<div class="active-repos">'+button(repos+" ignored "+(repos===1?"repository":"repositories"),"ignorelist","ignore","quiet")+'</div>':"")+'</div>':"");
}
function togglePicker(open) {
  pickerOpen=open; if (activeView==="board") renderBoard();
}
async function setProjectActive(el) {
  const name=el.dataset.activeProject, on=el.checked;
  await mutate({op:"set_exclusion",scope:"project",value:name,ignored:!on},on?name+" is active. Its agents pick up again.":name+" is off. Its agents stop and its tickets wait.");
  const box=$("#active-projects"); // A refused change puts the switch back.
  if (box) { box.rendered=null; renderBoard(); }
}
// The ticket window: any card, over the board. See docs/specs/ticket-board.md#the-ticket-window.
let ticketId=null;
function openFromBoard(id) {
  const t=findTask(id), box=$("#ticket"); if (!t || !columnOf(t)) return;
  ticketId=t.id; detailTab="activity";
  boardColumn=boardColumns.indexOf(columnOf(t)); boardRow=Math.max(0,ticketPlace(t).at);
  if (!box.open) box.showModal();
  renderBoard(); $("#ticket-scroll").scrollTop=0; box.focus({preventScroll:true});
}
function closeTicket() { if ($("#ticket").open) $("#ticket").close(); }
function ticketPlace(t) {
  const list=boardTasks().get(columnOf(t)?.id)||[];
  return {list,at:list.findIndex(x=>String(x.id)===String(t.id))};
}
function stepTicket(by) {
  const t=findTask(ticketId); if (!t) return;
  const {list,at}=ticketPlace(t), next=at<0?null:list[at+by]; if (next) openFromBoard(next.id);
}
function renderTicket() {
  if (ticketId==null) return;
  const t=cardTask(ticketId), column=t && columnOf(t);
  if (!column || offProjects().has(t.project)) { closeTicket(); return; }
  if ($("#ticket-side").contains(document.activeElement) && document.activeElement.tagName==="SELECT") return;
  const {list,at}=ticketPlace(t), asks=!!inboxKind(t), number=prNumber(t), review=lastReview(t), [tone,note]=cardNote(t);
  const {name}=taskContext(t).find(([label])=>label==="Source")?.[2]||{name:"Local"};
  const step=(by,glyph,label)=>'<button type="button" class="iconbtn plain" id="ticket-step'+by+'" data-action="ticket-step" data-step="'+by+'" aria-label="'+label+'" title="'+label+'"'+(at>=0 && list[at+by]?"":" disabled")+'>'+icon(glyph,16)+'</button>';
  setIfChanged($("#ticket-head"),'<div class="ticket-place">'+sourceMark(name,15)+'<span>'+esc(taskRepository(t)||t.project)+(number?" #"+esc(number):"")+'</span></div><div class="ticket-nav">'+
    '<span>'+(at<0?"":(at+1)+" of "+list.length+" in ")+esc(column.label)+'</span>'+step(-1,"up","Previous ticket (K)")+step(1,"down","Next ticket (J)")+
    '<button type="button" class="iconbtn plain" id="ticket-close" data-action="ticket-close" aria-label="Back to the board" title="Back to the board (esc)">'+icon("close",17)+'</button></div>');
  // Closing sits with the other actions, so it is not one of the numbered answers.
  const options=t.options||[], close=options.find(o=>o.kind==="close"), offered=new Set(options.map(o=>o.kind));
  const {middle,tabs}=cardContent(t,optionItems(t,options.filter(o=>o!==close)));
  const line=asks?lineOne(t):t.title;
  setIfChanged($("#ticket-main"),'<h2 id="ticket-title">'+esc(line)+'</h2>'+(line!==t.title?'<p class="ticket-sub">'+esc(t.title)+'</p>':"")+
    (note && !asks?'<p class="card-note '+tone+'">'+(tone==="live"?"<i></i>":"")+'<span>'+esc(note)+'</span></p>':"")+'<div class="ticket-ask">'+middle+'</div>'+tabs);
  const id='data-id="'+esc(t.id)+'"', fact=(label,html)=>html?'<div><dt>'+label+'</dt><dd>'+html+'</dd></div>':"";
  const verdicts={pass:"Passed",changes:"Changes requested",unavailable:"Not reviewed"};
  const covered={review_proposal:1,answer:1,feedback:1,"folder-access":offered.has("folder"),reconcile:offered.has("reconcile"),retry:offered.has("retry"),close_task:!!close};
  const actions=(asks?button("Later","later","clock","quiet",id+' aria-keyshortcuts="L" title="Put off until later (L)"'):"")+(t.url?sourceReference(t.url,"Open source"):"")+
    taskActionNames(t).filter(n=>!covered[n]).map(n=>button(taskShortcuts[n][0],n,taskShortcuts[n][1],"quiet",id)).join("")+
    (close?button("Close task","pick-option","close","quiet",id+' data-option="'+esc(close.id)+'" data-kind="close" data-version="'+esc(t.version)+'"'):"");
  const more=runOn(t)+taskExclusions(t);
  setIfChanged($("#ticket-side"),'<dl>'+fact("Status",inboxPill(t))+fact("Priority",priorityPicker(t)||esc(priorityNames[priorityOf(t)]))+fact("Project",esc(t.project))+
    fact("Repository",esc(taskRepository(t)||""))+fact("Runs on",esc(ownerLabel(t)))+fact("Opened",'<time title="'+esc(fullDate(t.created))+'">'+esc(relativeDate(t.created))+'</time>')+
    fact("Agent review",review?'<strong class="'+esc(review.verdict)+'">'+esc(verdicts[review.verdict]||review.verdict)+'</strong><br>'+esc(review.summary):"")+'</dl>'+
    '<div class="ticket-actions">'+actions+(more?'<details><summary>More</summary>'+more+'</details>':"")+'</div>');
  $("#ticket-foot").hidden=!composerState(t).allowed;
  drawComposer($("#ticket-foot"),t);
}
// What dropping a ticket on a column does. Null means the user cannot move it there; no drop approves or sends.
function boardMove(t,column) {
  if (!t || columnOf(t)?.id===column) return null;
  if (column==="todo" && unpromoted(t)) return "promote";
  if (column==="todo" && ["reviewing","review","question","failed"].includes(t.status)) return "feedback";
  if (column==="done" && taskActionNames(t).includes("close_task")) return "close_task";
  return null;
}
function endDrag() {
  draggedTask=null;
  document.querySelectorAll(".board-column,.board-card").forEach(el=>el.classList.remove("can-drop","drop-here","dragging"));
}
document.addEventListener("dragstart",event=>{
  const card=event.target.closest?.(".board-card");
  if (!card) return;
  draggedTask=card.dataset.card; event.dataTransfer.effectAllowed="move"; event.dataTransfer.setData("text/plain",draggedTask);
  card.classList.add("dragging");
  const t=findTask(draggedTask);
  for (const el of document.querySelectorAll(".board-column")) el.classList.toggle("can-drop",!!boardMove(t,el.dataset.column));
});
document.addEventListener("dragover",event=>{
  const column=draggedTask!=null && event.target.closest?.(".board-column");
  document.querySelectorAll(".drop-here").forEach(el=>{ if (el!==column) el.classList.remove("drop-here"); });
  if (!column) return;
  event.preventDefault(); // Accept every column, so a refused drop can say why.
  if (column.classList.contains("can-drop")) column.classList.add("drop-here");
});
document.addEventListener("drop",event=>{
  const column=draggedTask!=null && event.target.closest?.(".board-column");
  if (!column) return;
  event.preventDefault();
  const t=findTask(draggedTask), move=boardMove(t,column.dataset.column), same=t && columnOf(t)?.id===column.dataset.column;
  endDrag();
  if (move) handleAction({dataset:{action:move,id:String(t.id)}});
  else if (!same) notify(t?.status==="review" && column.dataset.column==="progress"?"Open the task to approve its exact version.":"Agents move tasks there. You can promote, send back or close them.");
  renderBoard();
});
document.addEventListener("dragend",()=>{ if (draggedTask!=null) { endDrag(); if (activeView==="board") renderBoard(); } });
