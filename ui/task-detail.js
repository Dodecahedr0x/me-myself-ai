"use strict";

// One task opened: its card, changes, reply box and full details.
const lastReview=t=>t.reviews?.at(-1);
// What agent review said: the latest verdict and open points, then earlier rounds.
function reviewNotes(t) {
  if (!t.reviews?.length) return "";
  const names={pass:"Passed",changes:"Changes requested",unavailable:"Not reviewed"};
  const note=r=>'<p><strong>'+esc(names[r.verdict]||r.verdict)+'.</strong> '+esc(r.summary)+' <time class="muted" title="'+esc(fullDate(r.at))+'">'+esc(relativeDate(r.at))+'</time></p>'+
    (r.changes?.length?'<ul>'+r.changes.map(c=>'<li>'+esc(c)+'</li>').join("")+'</ul>':"");
  const earlier=t.reviews.slice(0,-1).reverse();
  return group("Agent review",'<div class="review-notes '+esc(lastReview(t).verdict)+'">'+note(lastReview(t))+'</div>'+
    (earlier.length?'<details><summary>Earlier rounds ('+earlier.length+')</summary><div class="review-notes">'+earlier.map(note).join("")+'</div></details>':""));
}
const collapsedCallouts=new Set(), inboxDrafts=new Map(), diffs=new Map(), undoStack=[];
function inboxCallout(t) {
  const id=String(t.id), open=!collapsedCallouts.has(id);
  const box=(cls,title,body)=>'<div class="callout '+cls+'"><div class="callout-head">'+icon(cls==="failed"?"alert":cls==="blocked"?"pause":"question",20)+'<strong>'+title+'</strong>'+
    '<button type="button" class="iconbtn plain" data-action="callout-toggle" data-id="'+esc(id)+'" aria-expanded="'+open+'" aria-label="'+(open?"Hide":"Show")+' details">'+icon(open?"up":"down",16)+'</button></div>'+(open?'<div class="callout-body">'+body+'</div>':"")+'</div>';
  if (t.status==="failed") {
    const text=plain(t.result||t.reason||"The agent stopped without a message.");
    const head=errorHead(t), rest=text.trim().slice(head.length).trim();
    return box("failed",esc(head),rest?'<p class="message-text">'+esc(rest)+'</p>':'<p>Retry, or tell the agent how to proceed below.</p>');
  }
  if (t.status==="uncertain") return box("blocked","The delivery outcome is uncertain.",'<p>Check '+esc(t.destination||"the destination")+' before recording what happened. Nothing will be resent until you do.</p>');
  if (t.status==="question" && (t.question_context || t.checkout_inaccessible)) {
    return box(t.checkout_inaccessible?"blocked":"decision",t.checkout_inaccessible?"The agent can't open the checkout folder.":"Why the agent is asking",
      '<div class="markdown-body">'+taskMarkdown.render(plain(t.question_context||t.question))+'</div>');
  }
  return "";
}
// What the agent did, in its own words when it gave a summary. S hides or shows it.
function cardSummary(t) {
  const text=t.summary || (t.status==="done"?plain(t.result).slice(0,1600):t.status==="review"?t.reason:"");
  if (!present(text)) return "";
  return '<section class="card-summary"'+(summaryHidden?" hidden":"")+'><div class="markdown-body">'+taskMarkdown.render(plain(text))+'</div></section>';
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
  const repo=taskRepository(t), reason=t.surfaced_reason || taskActivity(t).discovery || t.reason;
  const results=(present(t.result) && t.status!=="failed"?group("Result & evidence",quote(t.result)):"")+
    (t.milestones && Object.keys(t.milestones).length?group("Verified milestones",facts(Object.entries(t.milestones))):"")+
    (present(t.feedback)?group("Feedback & answers",t.feedback.map(f=>quote(f.text||[f.question,f.answer].filter(Boolean).join("\n"))).join("")):"")+
    (present(t.receipts)?group("Delivery receipts",t.receipts.map(r=>facts([["Operation",r.operation],["Recorded",fullDate(r.at)],["Receipt",r.receipt]])+quote(r.text)).join("")):"");
  const tabs=[
    ["activity","Log",ticketLog(t)],
    ["details","Details",facts([...taskContext(t),["Status",statusNames[t.status]||t.status],["Priority",priorityNames[t.priority]||"Medium"],["Opened",fullDate(t.created)],["Due",fullDate(t.due)],["Decision type",t.kind],["Version",t.version]])+results],
    ...(t.worktree?[["changes","Changes",diffBody(t)]]:[]),
    ...(t.worktree||t.repository?[["files","Files",facts([["Worktree",t.worktree],["Local checkout",t.repository],["Repository",repo]])]]:[]),
    ["context","Context",(present(reason)?group("Why this surfaced",quote(reason)):"")+(t.url?'<dl class="facts"><div><dt>Source address</dt><dd>'+sourceReference(t.url)+'</dd></div></dl>':"")+
      (present(t.body)?group("Task context",'<div class="markdown-body">'+taskMarkdown.render(t.body)+'</div>'):"")+(t.evidence?.length?group("Supporting activity",evidenceList(t.evidence)):"") || empty("No context recorded.")]
  ];
  if (!tabs.some(([key])=>key===detailTab)) detailTab="activity";
  // A proposal is never collapsed: E may approve only what is on screen in full.
  const asks=t.status==="review", notes=reviewNotes(t);
  const passed=lastReview(t)?.verdict==="pass" && t.unreviewed_version!==t.version;
  const proposal=asks || present(t.draft) && t.status!=="done" ? proposalCard(t) : "";
  const middle=(t.truncated?.length?'<p class="section-note" role="status">Loading the full task…</p>':"")+
    (asks?(passed?"":notes)+proposal+options+cardSummary(t)+proposalDetails(t,passed?notes:""):cardSummary(t)+inboxCallout(t)+notes+proposal+options);
  return {middle,tabs:'<div class="detail-tabs" role="tablist" aria-label="Task sections">'+tabs.map(([key,label])=>'<button type="button" role="tab" data-action="inbox-tab" data-tab="'+key+'" aria-selected="'+(key===detailTab)+'">'+label+'</button>').join("")+'</div>'+
    '<section class="detail-panel" role="tabpanel">'+tabs.find(([key])=>key===detailTab)[2]+'</section>'};
}
function composerState(t) {
  if (!t) return {allowed:false,reason:"Select a task to instruct its agent."};
  const allowed=taskActionNames(t).includes("feedback");
  const answering=t.status==="question" && !t.checkout_inaccessible && !t.repository_question && !t.calendar_question;
  const reason=allowed?"":t.status==="uncertain"?"Record the delivery outcome first.":t.status==="sending"?"The agent is sending. Wait for the receipt.":"This task is "+(statusNames[t.status]||t.status).toLowerCase()+".";
  return {allowed,answering,reason};
}
function inboxComposer(t) {
  const c=composerState(t), draft=t?inboxDrafts.get(String(t.id))||"":"";
  return '<form id="instruct-form" data-id="'+esc(t?.id??"")+'" data-version="'+esc(t?.version??"")+'" data-answering="'+!!c.answering+'"><label class="sr-only" for="instruct-text">'+(c.answering?"Answer the agent":"Reply to the agent")+'</label>'+
    '<textarea id="instruct-text" name="text" rows="2" placeholder="'+esc(c.allowed?(c.answering?"Answer the agent…":"Reply to the agent…"):c.reason)+'" '+(c.allowed?"":"disabled")+'>'+esc(draft)+'</textarea>'+
    '<div class="composer-foot"><small>'+(c.allowed?"⌘↵ to send. The agent picks up where it left off.":"")+'</small><button type="submit" class="btn primary send" aria-label="Send" '+(c.allowed?"":"disabled")+'>'+icon("send",16)+'</button></div></form>';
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
    if (focused && c.allowed) { const area=$("#instruct-text"); area.focus({preventScroll:true}); area.setSelectionRange(area.value.length,area.value.length); }
  }
}
function diffBody(t) {
  const key=t.id+":"+t.version;
  if (!diffs.has(key)) { diffs.set(key,{loading:true}); void loadDiff(t,key); }
  const d=diffs.get(key);
  return d.loading?'<p class="muted">Reading the changes…</p>':d.error?'<p class="muted">'+esc(d.error)+'</p>':!d.diff?'<p class="muted">No changes in the worktree yet.</p>':
    '<pre class="diff">'+d.diff.split("\n").map(line=>'<span class="'+(/^(diff |index |--- |\+\+\+ |New file )/.test(line)?"diff-head":line.startsWith("@@")?"diff-hunk":line.startsWith("+")?"diff-add":line.startsWith("-")?"diff-del":"diff-ctx")+'">'+esc(line)+'</span>').join("")+'</pre>'+(d.truncated?'<p class="muted">Cut short. Open the worktree for the rest.</p>':"");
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
// One numbered option. Approvals carry the version on screen; the service refuses any other.
async function pickOption(el) {
  const t=findTask(el.dataset.id), kind=el.dataset.kind;
  if (!t) return;
  if (kind==="reply") { handleAction({dataset:{action:"inbox-instruct",id:t.id}}); return; }
  if (kind==="folder") { handleAction({dataset:{action:"folder-access",id:t.id}}); return; }
  if (kind==="checkout") { handleAction({dataset:{action:"pick-checkout",id:t.id,version:t.version}}); return; }
  if (kind==="reconcile") { handleAction({dataset:{action:"reconcile",id:t.id}}); return; }
  if (kind==="trust") {
    if (Number(el.dataset.version)!==t.version) { notify("This task changed. Choose from its current options."); return; }
    openTrust({task:t,project:t.project,kinds:deliveryKinds(t),operations:[t.operation||"reply"]}); return;
  }
  if (running) return;
  running=true;
  try {
    const r=await request("/api/action",{op:"pick",id:t.id,version:Number(el.dataset.version),option:el.dataset.option});
    if (["close","seen"].includes(kind)) undoStack.push(t.id);
    notify({approve:r.relayed_to?"Approved. "+r.relayed_to+" sends it.":"Approved and sent.",close:"Task closed. Z undoes it.",seen:"Marked done. Z undoes it.",retry:"A fresh agent is on it.",answer:"Answer sent. The agent continues."}[kind]||"Sent back to the agent.");
    if (String(ticketId)===String(t.id)) closeTicket();
  } catch(e) { notify(e.message); }
  finally { running=false; await refresh(); }
}
function staleWarning(t,action) {
  return '<div id="stale" class="policy-note" hidden>This task changed. '+button("View latest",action,"sync","secondary",'data-id="'+esc(t.id)+'"')+'</div>';
}
function taskHistory(t) {
  return (present(t.feedback)?group("Feedback & answers",t.feedback.map(f=>quote(f.text||[f.question,f.answer].filter(Boolean).join("\n"))).join("")):"")+
    (present(t.receipts)?group("Delivery receipts",t.receipts.map(r=>facts([["Operation",r.operation],["Recorded",fullDate(r.at)],["Receipt",r.receipt]])+quote(r.text)).join("")):"");
}
function detailTask(t) {
  const id='data-id="'+esc(t.id)+'"';
  const reason=t.surfaced_reason || taskActivity(t).discovery || t.reason;
  const context = (present(reason)?group("Why this surfaced",quote(reason)):"")+
    facts([...taskContext(t),["Local checkout",(t.origin?.repository || t.github_repository) && t.repository],["Opened",fullDate(t.created)],["Due",fullDate(t.due)],["Decision type",t.kind],["Worktree",t.worktree]])+
    (t.url?'<dl class="facts"><div><dt>Source address</dt><dd>'+sourceReference(t.url)+'</dd></div></dl>':"")+
    (t.parent && findTask(t.parent)?group("Linked task",button(findTask(t.parent).title,"detail","arrow","secondary",'data-id="'+esc(t.parent)+'"')):"")+
    (present(t.body)?group("Task context",'<div class="markdown-body">'+taskMarkdown.render(t.body)+'</div>'):"")+
    (t.evidence?.length?group("Supporting activity",evidenceList(t.evidence)):"");
  const results = (present(t.result)?group("Result & evidence",quote(t.result)):"")+
    (t.findings?.length?group("Test findings",t.findings.map(id=>button(findTask(id)?.title||id,"detail","tasks","secondary",'data-id="'+esc(id)+'"')).join("")):"")+
    (t.special==="app_finding" && t.milestones?.issue?group("GitHub",sourceReference("https://github.com/"+t.milestones.repository+"/issues/"+t.milestones.issue,"Issue #"+t.milestones.issue)+" "+sourceReference(t.milestones.url,"Pull request #"+t.milestones.pr)+" "+sourceReference(t.receipts.find(r=>r.operation==="submit PR review")?.receipt,"Posted review")):"")+
    (t.milestones && Object.keys(t.milestones).length?group("Verified milestones",facts(Object.entries(t.milestones))):"");
  const recovery = (Array.isArray(t.recovered)&&t.recovered.length)?group("Recovered tasks",t.recovered.map(id=>{
    const found=findTask(id); return found?button(found.title,"detail","tasks","secondary",'data-id="'+esc(found.id)+'"'):'<p>'+esc(id)+'</p>';
  }).join("")):"";
  const actionPreview = t.status==="review" || present(t.draft) ? proposalPreview(t) : "";
  const actions = taskActionNames(t).map(action=>{
    if (action==="review_proposal") return approvalButton(t);
    const [label,glyph]=taskShortcuts[action];
    return button(label,action,glyph,["answer","folder-access"].includes(action)?"primary":"secondary",id);
  }).join("")+(t.status==="failed"?button("View log","view-log","activity","secondary"):"")+runOn(t);
  const tabs = [
    ["actions","Actions",'<div class="detail-actions">'+status(t.status)+priorityPicker(t)+actions+(taskExclusions(t)||button("Manage ignore list","ignorelist","ignore","quiet"))+'</div>'+
      (present(t.question)?group("Agent question",'<div class="markdown-body">'+taskMarkdown.render(t.question)+'</div>'+
        (t.question_context?'<div class="markdown-body">'+taskMarkdown.render(t.question_context)+'</div>':"")+answerChoices(t,true)):"")+reviewNotes(t)+actionPreview+results+recovery],
    ["context","Why it surfaced & context",context],
    ["activity","Log",'<div class="log-slot">'+ticketLog(t)+'</div>'+taskHistory(t)]
  ];
  return staleWarning(t,"detail")+
    '<div class="tabs task-tabs" role="tablist" aria-label="Task details">'+tabs.map(([key,label],i)=>
      '<button type="button" role="tab" id="tab-'+key+'" data-action="task-tab" aria-controls="panel-'+key+'" aria-selected="'+(i===0)+'" tabindex="'+(i===0?0:-1)+'">'+esc(label)+'</button>').join("")+'</div>'+
    tabs.map(([key,,html],i)=>'<section class="task-panel" role="tabpanel" id="panel-'+key+'" aria-labelledby="tab-'+key+'" tabindex="0"'+(i?" hidden":"")+'>'+html+'</section>').join("");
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
