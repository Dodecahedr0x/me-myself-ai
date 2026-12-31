"use strict";

// What every view says about a task, and the task list.

const filters = {open:"Open",all:"All tasks",attention:"Needs you",backlog:"Backlog",progress:"In progress",completed:"Done",closed:"Closed",inactive:"Not promoted, skipped & dismissed"};
function taskRepository(t) {
  const evidence=t.evidence?.[0];
  return t.origin?.repository || t.github_repository || t.repository || evidence?.repository || (evidence?.source==="Git" && evidence.folder);
}
function taskSource(t) {
  const origin = t.origin || {};
  const provider = origin.source || t.evidence?.[0]?.source || t.source || "Local";
  const name = provider.toLowerCase() === "github" ? "GitHub" : titleCase(provider);
  const identity = [origin.workspace, origin.channel || origin.account].filter(Boolean).join(" · ");
  return {name,identity};
}
function taskContext(t) {
  const from = taskSource(t);
  const source = [from.name, from.identity].filter(Boolean).join(" · ");
  return [["Project", t.project], ["Repository", taskRepository(t)], ["Source", source, from], ["On", ownerLabel(t)]].filter(([, value])=>value);
}
function ownerLabel(t) { return t.owner?t.owner+(t.owner_here?" (here)":""):""; }
function sourceIdentity({name,identity}) { return sourceMark(name)+(identity?" "+esc(identity):""); }
function contextLine(t,inQueue=false) {
  const namedProject=state.projects.some(p=>p.name===t.project && !p.global);
  const fields = taskContext(t).map(([label,value,source])=>{
    if (source) return '<span class="context-field">'+sourceIdentity(source)+'</span>';
    if (label==="On") return '<span class="context-field instance-field" title="Instance that owns this task">'+icon("stack",14)+' On '+esc(value)+'</span>';
    const project=label==="Project", scope=project?"project":"repository";
    const shortcut=inQueue && project===namedProject?' aria-keyshortcuts="I"':"";
    return '<button type="button" class="context-field scope-link" data-action="'+scope+'-details" data-value="'+esc(value)+'" data-id="'+esc(t.id)+'"'+shortcut+' aria-haspopup="dialog" title="Open '+scope+'">'+
      icon(project?"projects":"repository",14)+' '+esc(value)+'</button>';
  });
  return '<span class="task-context">'+fields.join("")+'</span>';
}
const taskShortcuts = {
  "folder-access":["Allow folder access","projects","A"],
  review_proposal:["Review proposal","inspect","V"], answer:["Answer question","reply","A"],
  retry:["Retry preparation","sync","R"], feedback:["Give feedback","review","F"],
  promote:["Move to Todo","arrow","P"],
  reconcile:["Record delivery outcome","check","O"], close_task:["Close task","close","C"]
};
const unpromoted=t=>t.status==="backlog" || t.status==="skipped" && !!t.declined;
function taskActionNames(t) {
  const actions=[];
  if (unpromoted(t)) actions.push("promote");
  if (t.status==="review") actions.push("review_proposal");
  if (t.status==="question") actions.push(t.checkout_inaccessible?"folder-access":"answer");
  if (t.status==="uncertain") actions.push("reconcile");
  if (["failed","question"].includes(t.status)) actions.push("retry");
  if (["queued","reviewing","review","question","failed","working","scheduled","done"].includes(t.status)) actions.push("feedback");
  if (!["closed","sending","uncertain"].includes(t.status)) actions.push("close_task");
  return actions;
}
function answerChoices(t, detailed=false) {
  if (t.status!=="question") return "";
  if (!t.answer_choices?.length || t.checkout_inaccessible) return detailed?"":answerControl(t);
  const choices=t.answer_choices.map((choice,index)=>{
    const attrs=dataId(t.id)+' data-choice="'+index+'" data-version="'+esc(t.version)+'"';
    const pick=button(choice.label,"pick-answer",null,"secondary",attrs);
    return detailed?'<div>'+pick+'<p>'+esc(choice.detail)+'</p></div>':pick;
  }).join("");
  return '<div class="'+(detailed?"answer-details":"queue-answers")+'" role="group" aria-label="Suggested answers">'+choices+'</div>';
}
// The one way to answer a question that has no usable suggestions.
function answerControl(t) {
  if (!t.answer_choices && !t.checkout_inaccessible) return "";
  const control=t.checkout_inaccessible?button("Allow folder access","folder-access","projects","secondary",dataId(t.id)):
    t.repository_question?button("Choose checkout…","pick-checkout","projects","secondary",dataId(t.id)+' data-version="'+esc(t.version)+'"'):
    button("Write an answer…","answer","reply","secondary",dataId(t.id));
  return '<div class="queue-answers">'+control+'</div>';
}
function proposalPreviewText(t) {
  if (!["publish branch","open pull request"].includes(t.operation)) return t.draft;
  const branch=structuredDraft(t), outline=t.draft_outline;
  if (Array.isArray(branch?.files)) return "Publish "+branch.files.length+" changed files: "+branch.message;
  return outline?"Publish "+outline.files+" changed files: "+outline.message:t.draft;
}
function taskPreview(t) {
  const asked=t.status==="review"?proposalPreviewText(t):t.status==="question"?t.question:"";
  return plain(asked || t.result || t.reason || t.body || "").slice(0,200);
}
function rowShortcuts(t) {
  return taskActionNames(t).map(action=>{
    const [label,glyph,key]=taskShortcuts[action];
    return '<button type="button" class="iconbtn" data-action="'+action+'" '+dataId(t.id)+' aria-label="'+esc(label+" · "+t.title)+'" aria-keyshortcuts="'+key+'" title="'+label+' ('+key+')">'+icon(glyph,16)+'</button>';
  }).join("");
}
function taskRow(t) {
  return '<div class="task-entry"><div class="task-row'+(groups.attention.includes(t.status)?' needs-attention':'')+'">'+
    '<div class="row-title"><button type="button" class="task-open" data-action="detail" '+dataId(t.id)+'><strong>'+esc(t.title)+'</strong></button>'+contextLine(t,true)+'<small'+(t.status==="question" && t.answer_choices?' class="queue-question"':"")+'>'+esc(taskPreview(t))+'</small>'+answerChoices(t)+'<span class="row-mobile">'+esc(relativeDate(t.created))+'</span></div>'+
    status(t.status)+'<time class="task-age" title="'+esc(fullDate(t.created))+'">'+esc(relativeDate(t.created))+'</time></div><div class="row-shortcuts">'+rowShortcuts(t)+'</div></div>';
}
function taskTable(tasks) {
  return '<div class="task-heading" aria-hidden="true"><div class="task-columns"><span>Task</span><span>Status</span><span>Created</span></div><span>Actions</span></div>'+tasks.map(taskRow).join("");
}
function evidenceList(records) {
  return '<ul class="suggestion-evidence">'+records.map(r=>'<li>'+sourceMark(r.source)+' '+
    (sourceReference(r.url,r.title)||esc(r.title))+' <small>'+esc([r.authored_by_user?"Written by you":"",r.destination,fullDate(r.at)].filter(Boolean).join(" · "))+'</small>'+
    (r.detail?'<p>'+esc(r.detail)+'</p>':'')+'</li>').join("")+'</ul>';
}
function taskSuggestions(showSources = true) {
  const data=state.suggestions;
  if (!data) return "";
  const items=data.pending.map(s=>'<div class="suggested-task"><div><strong>'+esc(s.title)+'</strong>'+contextLine(s)+'<p>'+esc(s.reason)+'</p>'+
    '<details><summary>Supporting activity ('+s.evidence.length+')</summary><p>'+esc(s.body)+'</p>'+evidenceList(s.evidence)+'</details></div><div class="entry-actions">'+
    button("Start task","suggestion_start",null,"secondary",dataId(s.id))+
    button("Dismiss","suggestion_dismiss",null,"quiet",dataId(s.id))+'</div></div>').join("");
  const gaps=(data.scan.gaps||[]).map(g=>'<p class="form-error">'+esc(g)+'</p>').join("");
  return section("Suggested tasks",button("Check activity","suggestion_scan","sync","quiet"),items+gaps||
    empty(data.scan.at?"No new suggestions · "+relativeDate(data.scan.at):"No suggestions yet.",showSources?link("Activity sources","connections"):""));
}
const filterStatuses = {...groups,open:[...groups.attention,...groups.progress],closed:["closed"],inactive:["skipped","dismissed"]};
function taskList() {
  const statuses = filterStatuses[filter];
  const term = query.trim().toLowerCase();
  const items = recent(state.tasks.filter(t=>{
    if ((statuses && !statuses.includes(t.status)) || !inProject(projectFilter,t.project)) return false;
    if (instanceFilter && t.owner!==instanceFilter) return false;
    if (!term) return true;
    const context = taskContext(t).map(([,value])=>value);
    return matchesTerm([t.title,t.source,t.body,t.status,t.kind,t.repository,...context],term);
  }),"created");
  return items.length?taskTable(items):empty(state.tasks.length?"No matching tasks.":"No tasks yet.");
}
const drawTaskList = () => setIfChanged($("#task-list"),taskList());
function tasksPage() {
  return '<div class="filters">'+searchInput("task-search",query,"Search tasks")+projectSelect("task-project",projectFilter)+instanceSelect()+button("Manage ignore list","ignorelist",null,"quiet")+'</div><div class="tabs">'+Object.entries(filters).map(([key,label])=>'<button type="button" data-action="filter" data-filter="'+key+'" aria-pressed="'+(filter===key)+'">'+label+'</button>').join("")+'</div><div id="task-list">'+taskList()+'</div>'+taskSuggestions();
}
function runOn(t) {
  const inst=state.instances;
  if (!inst?.peers.length || ["done","dismissed","skipped","sending","uncertain"].includes(t.status)) return "";
  const targets=[...(t.owner && !t.owner_here?[{id:inst.id,name:inst.name+" (here)"}]:[]),...inst.peers.filter(p=>p.trusted&&p.name!==t.owner)];
  return targets.map(p=>button("Run on "+p.name,"run-on",null,"quiet",dataId(t.id)+' data-peer="'+esc(p.id)+'"')).join("");
}
const priorityOf=t=>priorityNames[t.priority]?t.priority:"medium";
function priorityMark(value) {
  const name=priorityNames[value], level=Object.keys(priorityNames).indexOf(value)+1;
  const inner=level===1?'<rect x="1" y="1" width="14" height="14" rx="3.5" fill="currentColor"/><path d="M8 4.2v4.6m0 2.7v.1" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>':
    [[2,9,5],[6.5,6,8],[11,3,11]].map(([x,y,h],i)=>'<rect x="'+x+'" y="'+y+'" width="3" height="'+h+'" rx="1" fill="currentColor"'+(i<5-level?"":' opacity=".25"')+'/>').join("");
  return '<span class="priority-mark p'+level+'" role="img" aria-label="'+name+' priority" title="'+name+' priority"><svg aria-hidden="true" width="15" height="15" viewBox="0 0 16 16">'+inner+'</svg></span>';
}
function priorityPicker(t) {
  if (["done","closed","dismissed","sending"].includes(t.status)) return "";
  return '<label class="priority-picker">'+priorityMark(priorityOf(t))+'<select data-priority-for="'+esc(t.id)+'" aria-label="Priority">'+selectOptions(priorityChoices,priorityOf(t))+'</select></label>';
}
async function setPriority(id,priority) {
  await taskOp({op:"set_priority",id,priority},"Priority set to "+priorityNames[priority]+". Z undoes it.");
  const t=findTask(id);
  if (t && dialogState?.type==="detail") showDialog("detail",t.title,detailTask(t),{task:t,signature:JSON.stringify(t)});
}
// A row needs you while its agent waits on you, unless you put it off until later and it is not urgent.
const snoozed=t=>Number(t.snoozed_until||0)>Number(state.now||Date.now()/1000) && !t.urgent;
function inboxKind(t) {
  if (!t.needs_you || snoozed(t)) return "";
  if (t.status==="failed") return "failed";
  if (t.status==="uncertain" || (t.status==="question" && t.checkout_inaccessible)) return "blocked";
  if (t.status==="done") return "result";
  return "decision";
}
const pillNames={failed:"Failed",review:"Needs approval",question:"Needs answer",uncertain:"Blocked",done:"Done"};
function inboxPill(t) {
  const kind=inboxKind(t);
  const label=kind==="blocked"?"Blocked":pillNames[t.status]||statusNames[t.status]||titleCase(t.status);
  return '<span class="pill '+(kind||(groups.progress.includes(t.status)?"progress":t.status==="done"?"done":"neutral"))+'">'+esc(label)+'</span>';
}
// When something last happened to each task.
function lastActivity() {
  const last=state.activity_meta?.task_last||{};
  return t=>Object.hasOwn(last,String(t.id)) && Number(last[t.id]) || Number(t.created||0);
}
const primaryActions={review_proposal:["Review & approve","inspect"],answer:["Answer","reply"],"folder-access":["Allow folder access","projects"],retry:["Retry","sync"],reconcile:["Record outcome","check"]};
function taskPrimary(t, names=taskActionNames(t)) {
  const first=names.find(n=>primaryActions[n] && !(n==="answer" && t.answer_choices?.length) && !(n==="retry" && t.status!=="failed"));
  return first?[first,...primaryActions[first]]:null;
}
const priorityTag=t=>t.priority && t.priority!=="medium"?'<span class="prio '+esc(t.priority)+'">'+esc(priorityNames[t.priority]||t.priority)+'</span>':"";
function errorLine(t) {
  return firstLine(t.result||t.reason||"The agent stopped without a message.")||"Unknown error";
}
function errorHead(t) {
  const line=errorLine(t), cut=line.search(/[.!?](\s|$)/);
  return cut>0 && cut<160?line.slice(0,cut+1):line.slice(0,160);
}
const byImportance=(a,b)=>Number(a.importance??0)-Number(b.importance??0);
const lineOne=t=>t.ask_line||t.title;
function prNumber(t) {
  const m=String(t.url||"").match(/\/(?:pull|issues)\/(\d+)/) || String(t.title||"").match(/#(\d+)\b/);
  return m?m[1]:"";
}
async function taskOp(payload,message,undoable=true) {
  try { await request("/api/action",payload); if (undoable) undoStack.push(payload.id); if (payload.op==="snooze" && String(ticketId)===String(payload.id)) closeTicket(); notify(message); }
  catch(e) { notify(e.message); }
  await refresh();
}
async function undoLast() {
  const id=undoStack.pop();
  if (id==null) { notify("Nothing to undo. Sends can never be undone."); return; }
  try { await request("/api/action",{op:"undo",id}); notify("Undone."); }
  catch(e) { notify(e.message); }
  await refresh();
}
// Later: put a task off until a time you pick, in your own timezone.
function laterTimes() {
  const at=(days,hour)=>{const d=new Date(); d.setDate(d.getDate()+days); d.setHours(hour,0,0,0); return d;};
  const evening=at(0,18), monday=at((8-new Date().getDay())%7||7,9);
  return [["In 3 hours",new Date(Date.now()+3*3600e3)],...(evening>new Date()?[["This evening",evening]]:[]),["Tomorrow morning",at(1,9)],["Next Monday",monday]];
}
const laterButton=t=>button("Later","later","clock","quiet",dataId(t.id)+' aria-keyshortcuts="L" title="Put off until later (L)"');
function openLater(id) {
  const t=findTask(id); if (!t) return;
  const presets=laterTimes().map(([label,d])=>button(label+" · "+d.toLocaleString(undefined,{weekday:"short",hour:"2-digit",minute:"2-digit"}),"snooze-at",null,"secondary",dataId(id)+' data-until="'+Math.round(d/1000)+'"')).join("");
  showDialog("later","Put off until later",'<p class="form-intro">'+esc(lineOne(t))+'</p><div class="later-presets">'+presets+'</div>'+
    '<label class="field"><span>Or pick a time</span><input type="datetime-local" id="later-custom"></label>'+
    (t.snoozed_until?button("Bring it back now","snooze-at",null,"quiet",dataId(id)+' data-until="0"'):""),{id},
    dialogFooter(button("Cancel","close",null,"quiet")+button("Put off","snooze-custom",null,"primary",dataId(id))));
}
