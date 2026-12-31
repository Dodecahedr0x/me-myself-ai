"use strict";

// One task opened: its card, changes, reply box and full details.

const lastReview=t=>t.reviews?.at(-1);
const verdictNames={pass:"Passed",changes:"Changes requested",unavailable:"Not reviewed"};
const verdictName=r=>verdictNames[r.verdict]||r.verdict;
// What agent review said: the latest verdict and open points, then earlier rounds.
function reviewNotes(t) {
  if (!t.reviews?.length) return "";
  const note=r=>'<p><strong>'+esc(verdictName(r))+'.</strong> '+esc(r.summary)+' <time class="muted" title="'+esc(fullDate(r.at))+'">'+esc(relativeDate(r.at))+'</time></p>'+
    (r.changes?.length?'<ul>'+r.changes.map(c=>'<li>'+esc(c)+'</li>').join("")+'</ul>':"");
  const earlier=t.reviews.slice(0,-1).reverse();
  return group("Agent review",'<div class="review-notes '+esc(lastReview(t).verdict)+'">'+note(lastReview(t))+'</div>'+
    (earlier.length?'<details><summary>Earlier rounds ('+earlier.length+')</summary><div class="review-notes">'+earlier.map(note).join("")+'</div></details>':""));
}
const collapsedCallouts=new Set(), inboxDrafts=new Map(), diffs=new Map(), undoStack=[];
const calloutGlyphs={failed:"alert",blocked:"pause",decision:"question"};
function calloutBox(t,kind,title,body) {
  const id=String(t.id), open=!collapsedCallouts.has(id);
  return '<div class="callout '+kind+'"><div class="callout-head">'+icon(calloutGlyphs[kind],20)+'<strong>'+title+'</strong>'+
    '<button type="button" class="iconbtn plain" data-action="callout-toggle" data-id="'+esc(id)+'" aria-expanded="'+open+'" aria-label="'+(open?"Hide":"Show")+' details">'+icon(open?"up":"down",16)+'</button></div>'+(open?'<div class="callout-body">'+body+'</div>':"")+'</div>';
}
function inboxCallout(t) {
  if (t.status==="failed") return failureCallout(t);
  if (t.status==="uncertain") return calloutBox(t,"blocked","The delivery outcome is uncertain.",'<p>Check '+esc(t.destination||"the destination")+' before recording what happened. Nothing will be resent until you do.</p>');
  if (t.status!=="question") return "";
  const body=()=>markdown(plain(t.question_context||t.question));
  if (t.checkout_inaccessible) return calloutBox(t,"blocked","The agent can't open the checkout folder.",body());
  return t.question_context?calloutBox(t,"decision","Why the agent is asking",body()):"";
}
function failureCallout(t) {
  const text=plain(t.result||t.reason||"The agent stopped without a message.");
  const head=errorHead(t), rest=text.trim().slice(head.length).trim();
  return calloutBox(t,"failed",esc(head),rest?'<p class="message-text">'+esc(rest)+'</p>':'<p>Retry, or tell the agent how to proceed below.</p>');
}
// What the agent did, in its own words when it gave a summary. S hides or shows it.
function cardSummary(t) {
  const text=t.summary || (t.status==="done"?plain(t.result).slice(0,1600):t.status==="review"?t.reason:"");
  if (!present(text)) return "";
  return '<section class="card-summary"'+(summaryHidden?" hidden":"")+'>'+markdown(plain(text))+'</section>';
}
function optionItems(t,options=t.options||[]) {
  const proven=(state.handoffs||[]).find(h=>h.project===t.project && h.kind===String(t.kind).toLowerCase() && h.operations.includes(t.operation||"reply"));
  const detail=o=>o.kind==="trust" && proven?proven.delivered+" sent in 30 days, none corrected.":o.detail;
  const items=options.map((o,i)=>'<li><button type="button" class="option'+(o.recommended?" recommended":"")+'" data-action="pick-option" data-id="'+esc(t.id)+'" data-option="'+esc(o.id)+'" data-kind="'+esc(o.kind)+'" data-version="'+esc(t.version)+'"'+
    (["approve","trust"].includes(o.kind) && (!t.draft || t.truncated?.length)?" disabled":"")+' aria-keyshortcuts="'+(i+1)+(o.recommended?" E":"")+'">'+
    '<kbd>'+(i+1)+'</kbd><span><strong>'+esc(o.label)+'</strong>'+(detail(o)?'<small>'+esc(detail(o))+'</small>':"")+'</span>'+(o.recommended?'<em>Recommended · E</em>':"")+'</button></li>').join("");
  return items?'<ol class="options" aria-label="Options">'+items+'</ol>':"";
}
// What a task's card holds, in the inbox and in the board's ticket window: the ask, then the log and details.
function cardContent(t,options) {
  const tabs=cardTabs(t);
  if (!tabs.some(([key])=>key===detailTab)) detailTab="activity";
  return {middle:cardAsk(t,options),tabs:'<div class="detail-tabs" role="tablist" aria-label="Task sections">'+tabs.map(([key,label])=>'<button type="button" role="tab" data-action="inbox-tab" data-tab="'+key+'" aria-selected="'+(key===detailTab)+'">'+label+'</button>').join("")+'</div>'+
    '<section class="detail-panel" role="tabpanel">'+tabs.find(([key])=>key===detailTab)[2]+'</section>'};
}
function cardTabs(t) {
  const tabs=[
    ["activity","Log",ticketLog(t)],
    ["details","Details",facts([...taskContext(t),["Status",statusNames[t.status]||t.status],["Priority",priorityNames[t.priority]||"Medium"],["Opened",fullDate(t.created)],["Due",fullDate(t.due)],["Decision type",t.kind],["Version",t.version]])+
      (t.status==="failed"?"":resultGroup(t))+milestoneGroup(t)+taskHistory(t)]
  ];
  if (t.worktree) tabs.push(["changes","Changes",diffBody(t)]);
  if (t.worktree||t.repository) tabs.push(["files","Files",facts([["Worktree",t.worktree],["Local checkout",t.repository],["Repository",taskRepository(t)]])]);
  tabs.push(["context","Context",surfacedGroup(t)+sourceAddress(t)+contextGroups(t) || empty("No context recorded.")]);
  return tabs;
}
function cardAsk(t,options) {
  const loading=t.truncated?.length?'<p class="section-note" role="status">Loading the full task…</p>':"", notes=reviewNotes(t);
  if (t.status!=="review") return loading+cardSummary(t)+inboxCallout(t)+notes+(present(t.draft) && t.status!=="done"?proposalCard(t):"")+options;
  // A proposal is never collapsed: E may approve only what is on screen in full.
  const passed=lastReview(t)?.verdict==="pass" && t.unreviewed_version!==t.version;
  return loading+(passed?"":notes)+proposalCard(t)+options+cardSummary(t)+proposalDetails(t,passed?notes:"");
}
// Parts of a task shown both on its card and in its full details.
const resultGroup=t=>quoteGroup("Result & evidence",t.result);
const milestoneGroup=t=>t.milestones && Object.keys(t.milestones).length?group("Verified milestones",facts(Object.entries(t.milestones))):"";
const surfacedGroup=t=>quoteGroup("Why this surfaced",t.surfaced_reason || taskActivity(t).discovery || t.reason);
const sourceAddress=t=>t.url?'<dl class="facts"><div><dt>Source address</dt><dd>'+sourceReference(t.url)+'</dd></div></dl>':"";
const contextGroups=t=>(present(t.body)?group("Task context",markdown(t.body)):"")+(t.evidence?.length?group("Supporting activity",evidenceList(t.evidence)):"");
function composerState(t) {
  if (!t) return {allowed:false,reason:"Select a task to instruct its agent."};
  const allowed=taskActionNames(t).includes("feedback");
  const answering=t.status==="question" && !t.checkout_inaccessible && !t.repository_question && !t.calendar_question;
  return {allowed,answering,reason:allowed?"":closedReason(t)};
}
function closedReason(t) {
  if (t.status==="uncertain") return "Record the delivery outcome first.";
  if (t.status==="sending") return "The agent is sending. Wait for the receipt.";
  return "This task is "+(statusNames[t.status]||t.status).toLowerCase()+".";
}
function inboxComposer(t) {
  const {allowed,answering,reason}=composerState(t), draft=t?inboxDrafts.get(String(t.id)):"";
  const verb=answering?"Answer the agent":"Reply to the agent", off=allowed?"":"disabled";
  return '<form id="instruct-form" data-id="'+esc(t?.id)+'" data-version="'+esc(t?.version)+'" data-answering="'+!!answering+'"><label class="sr-only" for="instruct-text">'+verb+'</label>'+
    '<textarea id="instruct-text" name="text" rows="2" placeholder="'+esc(allowed?verb+"…":reason)+'" '+off+'>'+esc(draft)+'</textarea>'+
    '<div class="composer-foot"><small>'+(allowed?"⌘↵ to send. The agent picks up where it left off.":"")+'</small><button type="submit" class="btn primary send" aria-label="Send" '+off+'>'+icon("send",16)+'</button></div></form>';
}
// The full text, loaded on demand, with the row's line one and options from the summary.
function cardTask(id) {
  const summary=findTask(id), full=summary && fullTask(summary);
  if (summary && !full) loadFullTask(summary).then(drawCard,()=>{});
  return full && full!==summary?{...full,...Object.fromEntries(["ask_line","options","urgent","importance","needs_you"].map(k=>[k,summary[k]]))}:full||summary;
}
// Redraws whichever card is open.
function drawCard() {
  if (ticketId!=null) renderTicket(); else if (activeView==="inbox") renderInbox();
}
// Redraws the reply box only when the task changes, so a refresh never interrupts typing.
function drawComposer(box,t) {
  const c=composerState(t), signature=[t?.id,t?.version,c.allowed,c.answering].join("|");
  if (box.dataset.signature!==signature) {
    const focused=box.contains(document.activeElement);
    box.innerHTML=inboxComposer(t); box.dataset.signature=signature;
    if (focused && c.allowed) focusAtEnd($("#instruct-text"));
  }
}
function diffBody(t) {
  const key=t.id+":"+t.version;
  if (!diffs.has(key)) { diffs.set(key,{loading:true}); void loadDiff(t,key); }
  const d=diffs.get(key), message=d.loading?"Reading the changes…":d.error || (d.diff?"":"No changes in the worktree yet.");
  if (message) return '<p class="muted">'+esc(message)+'</p>';
  const kind=line=>/^(diff |index |--- |\+\+\+ |New file )/.test(line)?"diff-head":diffKind(line);
  return '<pre class="diff">'+diffLines(d.diff.split("\n"),kind)+'</pre>'+(d.truncated?'<p class="muted">Cut short. Open the worktree for the rest.</p>':"");
}
async function loadDiff(t,key) {
  try { const r=await request("/api/action",{op:"task_diff",id:t.id}); diffs.set(key,{diff:r.diff,truncated:r.truncated}); }
  catch(e) { diffs.set(key,{error:e.message}); }
  drawCard();
}
async function sendInstruction(form) {
  const t=findTask(form.dataset.id), area=form.elements.text, text=area.value.trim();
  if (!t || !text || running) return;
  const answering=form.dataset.answering==="true";
  const payload=answering?{op:"answer",id:t.id,text,version:Number(form.dataset.version)}:{op:"feedback",id:t.id,text};
  const send=form.querySelector('[type="submit"]'); send.disabled=true; running=true;
  try {
    await request("/api/action",payload);
    inboxDrafts.delete(String(t.id)); area.value=""; area.blur();
    notify(answering?"Answer sent. The agent picks up where it left off.":"Sent back. The agent picks up where it left off.");
    if (String(ticketId)===String(t.id)) closeTicket();
  } catch(e) { notify(e.message); }
  finally { running=false; send.disabled=false; await refresh(); }
}
// Options that open something first, instead of going straight to the service.
const optionActions={reply:"inbox-instruct",folder:"folder-access",checkout:"pick-checkout",reconcile:"reconcile"};
const pickedMessages={close:"Task closed. Z undoes it.",seen:"Marked done. Z undoes it.",retry:"A fresh agent is on it.",answer:"Answer sent. The agent continues."};
function pickedMessage(kind,sender) {
  if (kind==="approve") return sender?"Approved. "+sender+" sends it.":"Approved and sent.";
  return pickedMessages[kind]||"Sent back to the agent.";
}
// One numbered option. Approvals carry the version on screen; the service refuses any other.
async function pickOption(el) {
  const t=findTask(el.dataset.id), kind=el.dataset.kind, version=Number(el.dataset.version);
  if (!t) return;
  if (optionActions[kind]) { handleAction({dataset:{action:optionActions[kind],id:t.id,version:t.version}}); return; }
  if (kind==="trust") {
    if (version!==t.version) { notify("This task changed. Choose from its current options."); return; }
    openTrust({task:t,project:t.project,kinds:deliveryKinds(t),operations:[t.operation||"reply"]}); return;
  }
  if (running) return;
  running=true;
  try {
    const r=await request("/api/action",{op:"pick",id:t.id,version,option:el.dataset.option});
    if (["close","seen"].includes(kind)) undoStack.push(t.id);
    notify(pickedMessage(kind,r.relayed_to));
    if (String(ticketId)===String(t.id)) closeTicket();
  } catch(e) { notify(e.message); }
  finally { running=false; await refresh(); }
}
function staleWarning(t,action) {
  return '<div id="stale" class="policy-note" hidden>This task changed. '+button("View latest",action,"sync","secondary",dataId(t.id))+'</div>';
}
function taskHistory(t) {
  const said=f=>quote(f.text||[f.question,f.answer].filter(Boolean).join("\n"));
  const receipt=r=>facts([["Operation",r.operation],["Recorded",fullDate(r.at)],["Receipt",r.receipt]])+quote(r.text);
  return (present(t.feedback)?group("Feedback & answers",t.feedback.map(said).join("")):"")+
    (present(t.receipts)?group("Delivery receipts",t.receipts.map(receipt).join("")):"");
}
function detailTask(t) {
  const context=detailContext(t);
  const tabs = [
    ["actions","Actions",'<div class="detail-actions">'+status(t.status)+priorityPicker(t)+detailActions(t)+(taskExclusions(t)||button("Manage ignore list","ignorelist","ignore","quiet"))+'</div>'+
      detailQuestion(t)+reviewNotes(t)+(t.status==="review" || present(t.draft)?proposalPreview(t):"")+detailResults(t)],
    ["context","Why it surfaced & context",context],
    ["activity","Log",'<div class="log-slot">'+ticketLog(t)+'</div>'+taskHistory(t)]
  ];
  return staleWarning(t,"detail")+
    '<div class="tabs task-tabs" role="tablist" aria-label="Task details">'+tabs.map(([key,label],i)=>
      '<button type="button" role="tab" id="tab-'+key+'" data-action="task-tab" aria-controls="panel-'+key+'" aria-selected="'+(i===0)+'" tabindex="'+(i===0?0:-1)+'">'+esc(label)+'</button>').join("")+'</div>'+
    tabs.map(([key,,html],i)=>'<section class="task-panel" role="tabpanel" id="panel-'+key+'" aria-labelledby="tab-'+key+'" tabindex="0"'+(i?" hidden":"")+'>'+html+'</section>').join("");
}
const taskButton=(label,id,glyph="tasks")=>button(label,"detail",glyph,"secondary",dataId(id));
function detailContext(t) {
  const parent=t.parent && findTask(t.parent), named=t.origin?.repository || t.github_repository;
  return surfacedGroup(t)+
    facts([...taskContext(t),["Local checkout",named && t.repository],["Opened",fullDate(t.created)],["Due",fullDate(t.due)],["Decision type",t.kind],["Worktree",t.worktree]])+
    sourceAddress(t)+(parent?group("Linked task",taskButton(parent.title,t.parent,"arrow")):"")+contextGroups(t);
}
function detailActions(t) {
  return taskActionNames(t).map(action=>{
    if (action==="review_proposal") return approvalButton(t);
    const [label,glyph]=taskShortcuts[action];
    return button(label,action,glyph,["answer","folder-access"].includes(action)?"primary":"secondary",dataId(t.id));
  }).join("")+(t.status==="failed"?button("View log","view-log","activity","secondary"):"")+runOn(t);
}
function detailQuestion(t) {
  if (!present(t.question)) return "";
  return group("Agent question",markdown(t.question)+(t.question_context?markdown(t.question_context):"")+answerChoices(t,true));
}
function detailResults(t) {
  const findings=t.findings?.length?group("Test findings",t.findings.map(id=>taskButton(findTask(id)?.title||id,id)).join("")):"";
  const recovered=id=>{ const found=findTask(id); return found?taskButton(found.title,found.id):'<p>'+esc(id)+'</p>'; };
  return resultGroup(t)+findings+findingLinks(t)+milestoneGroup(t)+
    (Array.isArray(t.recovered) && t.recovered.length?group("Recovered tasks",t.recovered.map(recovered).join("")):"");
}
// Where an app finding went on GitHub.
function findingLinks(t) {
  const m=t.milestones;
  if (t.special!=="app_finding" || !m?.issue) return "";
  return group("GitHub",sourceReference("https://github.com/"+m.repository+"/issues/"+m.issue,"Issue #"+m.issue)+" "+sourceReference(m.url,"Pull request #"+m.pr)+" "+
    sourceReference(t.receipts.find(r=>r.operation==="submit PR review")?.receipt,"Posted review"));
}
function selectTaskTab(tab) {
  for (const item of tab.parentElement.querySelectorAll('[role="tab"]')) {
    const selected=item===tab;
    item.setAttribute("aria-selected",String(selected));
    item.tabIndex=selected?0:-1;
    document.getElementById(item.getAttribute("aria-controls")).hidden=!selected;
  }
  tab.focus();
}
