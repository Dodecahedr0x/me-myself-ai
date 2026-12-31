"use strict";

// The inbox. See docs/specs/inbox-experience.md.
let selectedTask=null, detailTab="activity", inboxNarrowOpen=false, lastOrder=[];
let inboxProject=localStorage.getItem("inbox-project")||"", summaryHidden=localStorage.getItem("inbox-summary")==="hidden";
const kindGlyph={failed:"alert",decision:"question",blocked:"pause",result:"done"};
// The project filter keeps a named group's child projects, like the Tasks filter.
const inboxScoped=t=>inProject(state.projects.some(p=>p.name===inboxProject)?inboxProject:"",t.project);
function inboxTasks() {
  const all=state.tasks.filter(t=>inboxKind(t) && inboxScoped(t)).sort(byImportance);
  return {all,shown:all};
}
function inboxScope(t) {
  const repo=taskRepository(t), value=repo||t.project;
  const on=ownerLabel(t)?'<span class="muted inbox-owner" title="Instance that owns this task">'+icon("stack",13)+' On '+esc(ownerLabel(t))+'</span>':"";
  if (!value) return on?'<span class="inbox-scope">'+on+'</span>':"";
  const scope=repo?"repository":"project";
  const {name,identity}=taskContext(t).find(([label])=>label==="Source")?.[2]||{name:"Local"};
  return '<span class="inbox-scope">'+sourceMark(name,14)+(identity?'<span class="muted">'+esc(identity)+' ·</span>':"")+'<button type="button" class="scope-link" data-action="'+scope+'-details" data-value="'+esc(value)+'" data-id="'+esc(t.id)+'" aria-haspopup="dialog" title="Open '+scope+'">'+esc(value)+'</button>'+
    (repo && t.project?'<span class="muted">· '+esc(t.project)+'</span>':"")+on+'</span>';
}
// The orchestrator thread is pinned above the rows. See inbox-experience.md#inbox.
const HERMES="@hermes";
const hermesLast=()=>[...(state.orchestrator?.messages||[])].reverse().find(m=>m.role!=="user");
const hermesFresh=()=>{const m=hermesLast(); return !!m && Number(m.at)>Number(localStorage.getItem("hermes-seen")||0);};
function chatLine(text) {
  // The first line of substance: headings and lone bold labels are skipped.
  const lines=plain(text).split("\n").filter(l=>l.trim() && !/^\s*(#|\*\*[^*]+\*\*:?\s*$)/.test(l));
  const line=(lines[0]||plain(text)).replace(/^[>*\-\s]+|\*\*|`/g,"").trim();
  return line.length<=110?line:line.slice(0,109).replace(/\s+\S*$/,"")+"…";
}
function hermesRow() {
  const o=state.orchestrator;
  if (!o) return "";
  const selected=selectedTask===HERMES, last=hermesLast(), fresh=hermesFresh(), busy=o.pending||chatSending;
  const line=busy?"Your assistant is answering…":last?chatLine(last.text):"Ask your assistant what is on your plate.";
  const status=!o.enabled?"Paused":o.error?"Needs attention":o.last_sweep?"Last sweep "+relativeDate(o.last_sweep):"No sweep yet";
  return '<div class="task-entry inbox-row hermes-row'+(selected?" selected":"")+'" data-row="'+HERMES+'">'+
    '<span class="row-icon">'+icon("review",18)+'</span><div class="row-main"><button type="button" class="task-open" data-action="inbox-select" data-id="'+HERMES+'" aria-current="'+selected+'" title="Chat with your assistant, the agent that finds and plans your work"><strong>'+esc(line)+'</strong></button>'+
    '<span class="row-two"><strong class="hermes-name">Your assistant</strong>· '+esc(status)+'</span></div>'+
    '<div class="row-side">'+(fresh?'<span class="pill decision">New</span>':'<span class="pill neutral">Pinned</span>')+(last?'<time title="'+esc(fullDate(last.at))+'">'+esc(relativeDate(last.at))+'</time>':"")+'</div></div>';
}
function inboxRow(t) {
  const kind=inboxKind(t), selected=String(selectedTask)===String(t.id);
  return '<div class="task-entry inbox-row '+kind+(selected?" selected":"")+'" data-row="'+esc(t.id)+'">'+
    '<span class="row-icon">'+icon(kindGlyph[kind],18)+'</span>'+
    '<div class="row-main"><button type="button" class="task-open" data-action="inbox-select" data-id="'+esc(t.id)+'" aria-current="'+selected+'" title="'+esc(t.title)+'"><strong>'+esc(lineOne(t))+'</strong></button>'+
    '<span class="row-two">'+inboxScope(t)+priorityTag(t)+'</span></div>'+
    '<div class="row-side">'+inboxPill(t)+'<time title="'+esc(fullDate(t.created))+'">'+esc(relativeDate(t.created))+'</time></div></div>';
}
function inboxList(shown) {
  return startStage()?startCard():setupCard()+hermesRow()+inboxRows(shown);
}
// First run: one card that asks for one account. See docs/specs/simpler-workspace.md#first-run.
function startStage() {
  if (localStorage.getItem("start-dismissed")) return "";
  const mine=state.tasks.filter(t=>!t.sample);
  if (state.tasks.some(t=>inboxKind(t)) || mine.some(t=>["done","closed",...groups.attention].includes(t.status) || !t.event && !["skipped","backlog"].includes(t.status))) return "";
  if (state.connections.length) return "reading";
  if (!setup) return mine.length?"":"checking";
  return setup.first_run?"connect":"";
}
function startCard() {
  const stage=startStage(), agent=setup?.steps.find(s=>s.id==="agent");
  const later=button("Skip for now","start-dismiss",null,"quiet");
  if (stage==="checking") return '<div class="start-card"><p class="muted">Checking your setup…</p></div>';
  const agentLine=agent?'<p class="start-agent'+(agent.ready?" ready":"")+'">'+icon(agent.ready?"check":"alert",15)+'<span>'+esc(agent.ready?(providerNames[agent.agent]||agent.label)+" is ready to do the work.":stepSummary(agent))+'</span>'+(agent.ready?"":stepActions(agent)+button("Check again","setup-refresh",null,"quiet"))+'</p>':"";
  if (stage==="connect") {
    const login=setup.steps.find(s=>s.id==="accounts")?.github_login;
    const pick=(kind,name,what,primary)=>'<button type="button" class="start-pick'+(primary?" primary":"")+'" data-action="'+(primary?"setup-github":"connect")+'" data-kind="'+kind+'">'+sourceMark(kind==="email"?"google":kind,20)+'<span><strong>'+esc(name)+'</strong><small>'+esc(what)+'</small></span>'+icon("chevron",14)+'</button>';
    return '<div class="start-card"><h2>Connect one account to start</h2><p>Your agents read it, find what needs doing and prepare it. Nothing is sent until you approve it.</p><div class="start-picks">'+
      (login?pick("github","GitHub as @"+login,"Already signed in on this computer. One click.",true):pick("github","GitHub","Issues and pull requests"))+
      pick("email","Google","Gmail, Calendar and Drive")+pick("slack","Slack","Your workspace's channels")+'</div>'+agentLine+'<div class="entry-actions">'+later+'</div></div>';
  }
  const found=state.tasks.filter(t=>t.event), waiting=found.filter(t=>t.status==="backlog").length, started=found.filter(t=>!["backlog","skipped"].includes(t.status)).length;
  const names=state.connections.map(c=>c.identity||c.label).filter(Boolean).join(", "), broken=state.connections.find(c=>/^Needs attention/.test(c.status||""));
  const count=(n,one,many)=>n+" "+(n===1?one:many), quiet=!waiting && !started && state.connections.some(c=>c.cursor);
  const head=started?"Preparing your first draft":quiet?"Nothing needs you yet":"Reading "+names;
  const text=started?count(found.length,"item","items")+" read, "+count(started,"became a task","became tasks")+". The first one that needs you appears here."+(waiting?" "+waiting+" still to look at.":""):
    waiting?count(found.length,"item","items")+" read so far. An agent is deciding which ones need work.":
    quiet?"Nothing recent in "+names+" needs work. New requests are picked up on their own, or you can give your agents something now.":"This takes a minute or two. You can leave the app closed.";
  return '<div class="start-card"><h2>'+esc(head)+'</h2><p>'+esc(text)+'</p>'+(quiet?"":'<div class="start-pulse" aria-hidden="true"><i></i></div>')+
    (broken?'<p class="start-agent">'+icon("alert",15)+'<span>'+esc((broken.label||titleCase(broken.kind))+": "+broken.status)+'</span><a class="btn secondary" href="#connections">Fix it</a></p>':"")+agentLine+
    '<div class="entry-actions">'+button("New task","task","add","secondary")+'<a class="btn quiet" href="#connections">Connect another</a>'+later+'</div></div>';
}
// What finished without you since you were last here. See docs/specs/simpler-workspace.md#nothing-needs-you.
let handledSince=0, wasAway=false;
function markReturn() {
  const now=Date.now()/1000, last=Number(localStorage.getItem("last-here")||0);
  wasAway=last>0 && now-last>1800;
  if (wasAway || !handledSince) handledSince=wasAway?last:now-86400;
}
markReturn();
function handledList() {
  const events=lastEvents(), when=t=>events.get(String(t.id))||Number(t.created||0);
  const done=state.tasks.filter(t=>t.status==="done" && !t.unread && when(t)>=handledSince && inboxScoped(t)).sort((a,b)=>when(b)-when(a));
  if (!done.length) return "";
  return '<section class="handled"><h2 class="inbox-heading">'+(wasAway?"Handled while you were away":"Handled in the last day")+'</h2><ul>'+done.slice(0,5).map(t=>
    '<li>'+icon("check",14)+'<button type="button" class="handled-open" data-action="detail" data-id="'+esc(t.id)+'">'+esc(t.title)+'</button><time title="'+esc(fullDate(when(t)))+'">'+esc(relativeDate(when(t)))+'</time></li>').join("")+'</ul>'+
    (done.length>5?'<button type="button" class="text-link" data-action="filter" data-filter="completed">'+(done.length-5)+' more</button>':"")+'</section>';
}
function inboxRows(shown) {
  if (!shown.length) return '<div class="inbox-empty">'+icon("done",28)+'<strong>Nothing needs you</strong><p>Agents keep working. A task appears here when its agent needs a decision, finishes, fails or is blocked.</p>'+button("Open the board","go-board","board","secondary")+'</div>'+handledList();
  const urgent=shown.filter(t=>t.urgent), rest=shown.filter(t=>!t.urgent);
  return (urgent.length?'<h2 class="inbox-heading urgent">'+icon("flag",15)+'Urgent</h2>'+urgent.map(inboxRow).join("")+(rest.length?'<h2 class="inbox-heading">Needs you</h2>':""):"")+rest.map(inboxRow).join("");
}
function inboxHead(all) {
  const later=state.tasks.filter(t=>t.needs_you && snoozed(t) && inboxScoped(t)).length;
  return '<div class="inbox-title"><div><h1>Inbox</h1><p>'+(all.length?all.length+(all.length===1?" task needs":" tasks need")+" you.":"Nothing needs you.")+(later?" "+later+" put off until later.":"")+'</p></div><div class="inbox-tools">'+
    button("New task","task","add","secondary",'aria-keyshortcuts="N" title="New task (N)"')+button("Board","go-board","board","quiet",'aria-keyshortcuts="B" title="Board (B)"')+
    '<details class="more-menu"><summary class="iconbtn plain" aria-label="More inbox actions">'+icon("more",18)+'</summary><div class="menu">'+
    button("Command palette (⌘K)","palette","search","quiet")+button("Manage ignore list","ignorelist","ignore","quiet")+'<a class="btn quiet" href="#tasks">'+icon("tasks",16)+'All tasks</a></div></details></div></div>'+
    '<div class="inbox-filters">'+'<label class="sort">Project: '+projectSelect("inbox-project",state.projects.some(p=>p.name===inboxProject)?inboxProject:"")+'</label></div>';
}
function optionList(t) {
  const extras=button("Reply","inbox-instruct","reply","quiet",'data-id="'+esc(t.id)+'" aria-keyshortcuts="R" title="Reply in your own words (R)"')+
    button("Later","later","clock","quiet",'data-id="'+esc(t.id)+'" aria-keyshortcuts="L" title="Put off until later (L)"');
  const more=button("Open full details","detail","inspect","quiet",'data-id="'+esc(t.id)+'"')+
    Object.entries(priorityNames).map(([k,label])=>button("Priority: "+label,"set-priority",null,"quiet",'data-id="'+esc(t.id)+'" data-priority="'+k+'"')).join("")+
    runOn(t)+(taskExclusions(t)||button("Manage ignore list","ignorelist","ignore","quiet"));
  return optionItems(t)+'<div class="detail-bar">'+extras+'<details class="more-menu"><summary class="iconbtn" aria-label="More task actions">'+icon("more",18)+'</summary><div class="menu">'+more+'</div></details></div>';
}
function inboxDetail(t) {
  if (!t) return '<div class="inbox-empty">'+icon("inbox",28)+'<strong>Nothing to open</strong><p>When an agent needs you, its card opens here.</p></div>';
  const repo=taskRepository(t), number=prNumber(t);
  const {name}=taskContext(t).find(([label])=>label==="Source")?.[2]||{name:"Local"};
  const chips='<div class="detail-chips"><span class="tag">'+sourceMark(name,15)+esc(repo||t.project||name)+'</span>'+(number?'<span class="tag">#'+esc(number)+'</span>':"")+(t.owner?'<span class="tag" title="Instance that owns this task">'+icon("stack",15)+'On '+esc(ownerLabel(t))+'</span>':"")+'</div>';
  const top='<div class="detail-top"><button type="button" class="btn quiet back" data-action="inbox-back">'+icon("back",16)+'Back to inbox</button>'+chips+
    '<div class="detail-icons">'+(t.worktree?'<button type="button" class="iconbtn plain" data-action="toggle-diff" data-id="'+esc(t.id)+'" aria-label="Show changes" title="Show changes">'+icon("git",17)+'</button>':"")+(t.url?sourceReference(t.url,"Open source"):"")+'<button type="button" class="iconbtn plain" data-action="detail" '+'data-id="'+esc(t.id)+'" aria-label="Open full details" title="Open full details">'+icon("expand",17)+'</button></div></div>';
  const {tabs,middle}=cardContent(t,optionList(t));
  return top+'<h2 class="detail-title card-ask">'+esc(lineOne(t))+'</h2>'+
    '<div class="detail-status">'+inboxPill(t)+priorityTag(t)+'<span class="muted card-title">'+esc(t.title)+'</span><time title="'+esc(fullDate(t.created))+'">'+esc(relativeDate(t.created))+'</time></div>'+
    middle+tabs;
}
const inboxSkeleton='<div class="inbox" id="inbox"><section class="inbox-list" aria-label="Tasks that need you"><div id="inbox-head"></div><div id="inbox-rows"></div></section>'+
  '<aside class="inbox-detail" aria-label="Open task"><div id="inbox-detail"></div><div id="inbox-composer"></div></aside><aside class="inbox-diff" id="inbox-diff" aria-label="Code changes" hidden></aside></div>';
function renderInbox() {
  const {all,shown}=inboxTasks(), starting=!!startStage();
  // The first draft takes the start card's place, open.
  if ($("#inbox").classList.contains("starting") && !starting) selectedTask=null;
  // After you answer a card, the next one is already on screen.
  if (selectedTask===HERMES && !state.orchestrator) selectedTask=null;
  if (selectedTask!==HERMES && (selectedTask==null || !shown.some(t=>String(t.id)===String(selectedTask)))) {
    const was=lastOrder.indexOf(String(selectedTask));
    const keep=selectedTask!=null && findTask(selectedTask) && was<0 && inboxNarrowOpen;
    if (!keep) selectedTask=(was>=0?shown[Math.min(was,shown.length-1)]:shown[0])?.id ?? (state.orchestrator?HERMES:null);
  }
  lastOrder=shown.map(t=>String(t.id));
  const chat=selectedTask===HERMES, t=!chat && selectedTask!=null?cardTask(selectedTask):null;
  $("#inbox").classList.toggle("detail-open",inboxNarrowOpen && (!!t || chat));
  $("#inbox").classList.toggle("chat-open",chat);
  $("#inbox").classList.toggle("starting",starting);
  if (chat) { const last=hermesLast(); if (last) localStorage.setItem("hermes-seen",String(last.at)); }
  setIfChanged($("#inbox-head"),inboxHead(all));
  setIfChanged($("#inbox-rows"),inboxList(shown));
  if (chat) {
    const detail=$("#inbox-detail");
    if (!$("#ib-thread")) {
      setIfChanged(detail,'<div class="inbox-chat"><div class="detail-top"><button type="button" class="btn quiet back" data-action="inbox-back">'+icon("back",16)+'Back to inbox</button></div>'+
        '<div id="ib-chat-head"></div><div class="chat-thread" id="ib-thread" aria-live="polite"></div><div id="ib-composer"></div></div>');
    }
    renderChat($("#ib-chat-head"),$("#ib-thread"),$("#ib-composer"));
    renderDiff(null);
    const box=$("#inbox-composer"); if (box.dataset.signature!=="chat") { box.innerHTML=""; box.dataset.signature="chat"; }
    return;
  }
  setIfChanged($("#inbox-detail"),inboxDetail(t));
  renderDiff(t);
  drawComposer($("#inbox-composer"),t);
}
// Code changes open beside the card for a task with a worktree.
const diffClosed=new Set();
function renderDiff(t) {
  const pane=$("#inbox-diff");
  if (!pane) return;
  const show=t && t.worktree && !diffClosed.has(String(t.id));
  pane.hidden=!show; $("#inbox").classList.toggle("diff-open",!!show);
  if (!show) return;
  setIfChanged(pane,'<div class="pane-head"><strong>Changes</strong><button type="button" class="iconbtn plain" data-action="toggle-diff" data-id="'+esc(t.id)+'" aria-label="Hide changes">'+icon("close",16)+'</button></div>'+diffBody(t));
}
function selectInboxTask(id,{focusRow=false,open=true}={}) {
  selectedTask=id; detailTab="activity"; if (open) inboxNarrowOpen=true;
  renderInbox();
  if (focusRow) document.querySelector('.inbox-row[data-row="'+CSS.escape(String(id))+'"] .task-open')?.focus();
}
