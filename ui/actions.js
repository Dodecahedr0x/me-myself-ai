"use strict";

// What each data-action button does.

// Dialogs that show a task's text or approve its version wait for the full task.
const fullTextActions=new Set(["detail","review_proposal","answer","feedback","reconcile"]);
const pageActions={
  menu(el) { document.body.classList.add("menu-open"); $("#scrim").hidden=false; el.setAttribute("aria-expanded","true"); $("#sidebar nav a")?.focus(); },
  close() { $("#dialog").close(); },
  palette:openPalette,
  "palette-run":el=>runPalette(Number(el.dataset.index)),
  reload() { void getSchemas(); void refresh(); },
  filter(el) {
    filter=el.dataset.filter;
    if (activeView==="tasks") { render(); return; }
    projectFilter=""; query=""; location.hash="tasks";
  },
  "go-board"() { location.hash="board"; },
  "board-open":(el,{id})=>openFromBoard(id),
  "active-projects":()=>togglePicker(!pickerOpen),
  "ticket-close":closeTicket,
  "ticket-step":el=>stepTicket(Number(el.dataset.step)),
  "activity-older":()=>void loadActivity(true)
};
const copyText=(text,done,failed)=>navigator.clipboard.writeText(text).then(()=>notify(done),()=>notify(failed));
const logActions={
  "log-problems"(el) { logProblemsOf=el.dataset.on==="true"?el.dataset.id:""; drawLog(); },
  "log-prompt":el=>void togglePrompt(el.dataset.prompt),
  "log-prompt-copy":el=>void copyText(prompts.get(el.dataset.prompt)?.text||"","Instructions copied","The instructions could not be copied"),
  "log-copy"(el,{t}) { if (t) copyText(logText(t),"Log copied","The log could not be copied"); },
  "view-log":()=>selectTaskTab($("#tab-activity"))
};
const inboxActions={
  "inbox-select":el=>selectInboxTask(el.dataset.id),
  "inbox-back"() { inboxNarrowOpen=false; renderInbox(); focusRow(selectedTask); },
  "inbox-tab"(el) { detailTab=el.dataset.tab; drawCard(); document.querySelector('.detail-tabs [data-tab="'+detailTab+'"]')?.focus(); },
  "inbox-instruct"(el,{id}) {
    if (ticketId!=null) { $("#instruct-text")?.focus(); return; }
    const elsewhere=activeView!=="inbox";
    if (elsewhere) location.hash="inbox";
    if (elsewhere || String(selectedTask)!==String(id)) selectInboxTask(id);
    requestAnimationFrame(()=>$("#instruct-text")?.focus());
  },
  "callout-toggle"(el) { toggleIn(collapsedCallouts,el.dataset.id); drawCard(); },
  "toggle-diff"(el,{id}) { toggleIn(diffClosed,String(id)); renderInbox(); },
  "start-dismiss"() { localStorage.setItem("start-dismissed","1"); renderInbox(); }
};
const taskActions={
  detail(el,{t}) { if (t) showDialog("detail",t.title,detailTask(t),{task:t,signature:taskSignature(t)}); },
  "task-tab":selectTaskTab,
  "pick-option":el=>void pickOption(el),
  later:(el,{id})=>openLater(id),
  "snooze-at"(el,{id}) {
    const until=Number(el.dataset.until);
    $("#dialog").close(); void taskOp({op:"snooze",id,until},until?"Put off until "+fullDate(until)+". Z undoes it.":"Back in your inbox.");
  },
  "snooze-custom"(el,{id}) {
    const value=$("#later-custom")?.value;
    if (!value) { showError("Pick a preset or a time."); return; }
    $("#dialog").close(); void taskOp({op:"snooze",id,until:Math.round(new Date(value)/1000)},"Put off until "+new Date(value).toLocaleString()+". Z undoes it.");
  },
  "set-priority":(el,{id})=>void taskOp({op:"set_priority",id,priority:el.dataset.priority},"Priority set to "+priorityNames[el.dataset.priority]+". Z undoes it."),
  review_proposal(el,{action,t}) {
    if (!t) return;
    // A refreshed proposal may already have moved to another state.
    if (t.status!=="review") { void loadActivity(true); return; }
    showDialog(action,t.title,staleWarning(t,action)+proposalPreview(t),{task:t,signature:taskSignature(t)},
      dialogFooter(button("Cancel","close",null,"quiet")+approvalButton(t)));
  },
  approve:(el,{action,id})=>void mutate({op:action,id,version:Number(el.dataset.version)},"Approval recorded."),
  answer(el,{id,t}) {
    if (t?.repository_question) chooseCheckout(id,t);
    else if (t) taskForm("answer","Answer agent question","Your answer","Submit answer",t,id,t.question||t.title);
  },
  feedback(el,{id,t}) { if (t) taskForm("feedback","Give task feedback","Feedback","Submit feedback",t,id,t.title); },
  "pick-answer":(el,{id})=>void mutate({op:"answer",id,choice:Number(el.dataset.choice),version:Number(el.dataset.version)},"Answer recorded."),
  "pick-checkout":(el,{id})=>void answerWithFolder(id,Number(el.dataset.version)),
  reconcile(el,{id,t}) { if (t) reconcileForm(id,t); },
  "run-on":el=>void mutate({op:"move",items:["task:"+el.dataset.id],to:el.dataset.peer},"Move requested. It happens once the task is idle and the instances sync."),
  close_task:(el,{action,id,t})=>confirmAction(action,id,t?t.title+" — ":"")
};
function taskForm(type,title,label,submit,t,id,about) {
  openForm(type,title,input("text",label,{type:"textarea",required:true}),submit,{id,version:t.version},about);
}
function chooseCheckout(id,t) {
  const paths=t.repository_options || (t.answer_choices||[]).map(c=>c.value).filter(Boolean);
  if (!paths.length) { void answerWithFolder(id,t.version); return; }
  openForm("answer","Choose repository",selectField("text","Local repository",[["","Choose a repository"],...paths.map(p=>[p,p])],""),"Submit answer",{id,version:t.version},t.question);
}
// Deliveries that GitHub numbers, so a verified one can be linked.
const deliveryNumbers={"create issue":"Verified issue number","open pull request":"Verified pull request number","create pull request":"Verified pull request number","submit PR review":"GitHub review ID"};
function reconcileForm(id,t) {
  const number=deliveryNumbers[t.operation];
  openForm("reconcile","Record delivery outcome",facts([["Operation",t.operation||"reply"],["Account",t.account],["Destination",t.destination],["Subject",t.subject],["Version",t.version]])+draftPreview(t)+
    selectField("outcome","Verified provider outcome",[["","Choose the verified outcome"],["yes","I verified it was delivered"],["no","I verified it was not delivered"]],"")+
    (number?input("number",number,{type:"number",help:"Required when recording a verified delivery."}):""),
    "Record outcome",{id,version:t.version},"Check the destination before recording the outcome of this version.");
}
// Actions that ask once more before they run.
const confirmations={
  close_task:["Close task","Stop work on this task and keep its history. Linked GitHub issues and pull requests stay open.","Close task"],
  disconnect:["Disconnect account","The agent will stop reading from and delivering to this connection.","Disconnect"],
  demo:["Load sample workspace","Add sample tasks and activity to this local workspace.","Load samples"],
  revert_skill:["Revert this revision","The next agent will use the resulting active instructions.","Revert revision"]
};
function confirmAction(action,id,about="") {
  const [title,effect,submit]=confirmations[action];
  openForm(action,title,"",submit,{id},about+effect);
}
const assistantActions={
  "chat-quick":el=>void sendChat(el.dataset.text),
  "chat-open-task":(el,{id})=>openTaskFromChat(id),
  "orchestrator-run":()=>void mutate({op:"orchestrator_settings",run_now:true},"Sweep requested."),
  "orchestrator-toggle"() {
    const {enabled}=state.orchestrator;
    void mutate({op:"orchestrator_settings",enabled:!enabled},enabled?"Your assistant is paused.":"Your assistant is back on.");
  }
};
const defaultProject=()=>projectFilter||state.projects[0]?.name||"";
const formActions={
  task() {
    openForm("compose","New task",input("text","Task, or a pasted list",{type:"textarea",required:true,placeholder:"What needs doing? Paste a list and each item becomes its own task."})+projectField(defaultProject())+selectField("priority","Priority",priorityChoices,"medium"),"Start",{},
      "One task per line of a list, each with its own agent. Any other text is one task, its first line the title.");
  },
  report() {
    openForm("report","Report missed work",input("text","What did the agent miss?",{type:"textarea",required:true,placeholder:"Describe the request and where you saw it."}),"Start investigation",{},
      "The agent will review connected activity in the three hours leading up to your report.");
  },
  app_finding(el,{action}) {
    openForm(action,"Report an app finding",input("title","Issue title",{required:true})+input("body","Observed behavior and steps to reproduce",{type:"textarea",required:true}),"Track finding",{},
      "This finding will enter Tasks for the MeMyselfAI repository.");
  },
  style() { openForm("style","Suggest a writing preference",input("text","Proposed guidance",{type:"textarea",required:true,placeholder:"Describe the style and where it should apply."}),"Submit for review"); },
  demo:(el,{action,id})=>confirmAction(action,id)
};
const projectActions={
  "project-move":el=>void moveProject(el.dataset.project,Number(el.dataset.step)),
  "add-repository"() {
    $("#repository-rows").insertAdjacentHTML("beforeend",repositoryRow("",dialogState.type==="suggestion_config"));
    $("#repository-rows").lastElementChild.querySelector("button").focus(); rememberForm();
  },
  "remove-repository"(el) { el.closest(".repository-picker").remove(); rememberForm(); },
  "choose-repository":el=>void chooseRepository(el),
  "folder-access":(el,{t})=>folderAccess(t),
  "check-updates":()=>void askUpdater("check"),
  "allow-folder":el=>void checkFolder(el),
  "check-folder":el=>void checkFolder(el),
  "open-folder-settings":()=>void request("/api/action",{op:"open_folder_settings"}).catch(e=>showError(e.message)),
  project(el,{project}) {
    const p=state.projects.find(x=>x.name===project);
    openForm("project",p?"Edit project":"Add project",input("name","Project name",{value:p?.name,required:true,readonly:!!p})+parentField(p)+repositoryFields(p?.repos),"Save project",{project});
  },
  "project-details"(el,{action}) {
    const name=el.dataset.value, p=state.projects.find(item=>item.name===name);
    const body=facts([["Scope",p?.global?"Workspace-wide":""],["Parent project",p?.parent],["Registered checkouts",p?.repos?.join("\n")],["Tasks",state.tasks.filter(task=>task.project===name).length]]);
    showDialog(action,name,body,{},p?dialogFooter(projectControls(p)):"");
  },
  "repository-details"(el,{action,t}) {
    const repo=el.dataset.value;
    const github=/^[\w.-]+\/[\w.-]+$/.test(repo) && !repo.split("/").some(part=>part==="." || part==="..");
    const body=facts([["Project",t?.project],["Local checkout",repo.startsWith("/")?repo:t?.repository]])+
      (github?sourceReference("https://github.com/"+repo,"Open on GitHub"):"");
    showDialog(action,repo,body,{},dialogFooter(exclusionButton("repository",repo)));
  },
  set_exclusion(el,{action}) {
    const {scope,value}=el.dataset, ignored=el.dataset.ignored==="true", label=(ignored?"Ignore ":"Unignore ")+scope;
    const paused=scope==="project"?"Work pauses for this project, its subprojects and their registered repositories.":"Work pauses for this repository across projects and connected accounts.";
    openForm(action,label,facts([[titleCase(scope),value]]),label,{scope,value,ignored},ignored?paused+" New matching work is excluded.":"Eligible tasks can resume. Other exclusions still apply.");
  },
  ignorelist(el,{action}) {
    const list=state.ignorelist||{projects:[],repositories:[]};
    const choices=state.projects.filter(p=>!p.global).map(({name})=>'<label><input type="checkbox" name="ignored_project" value="'+esc(name)+'" '+(list.projects.includes(name)?"checked":"")+'> '+esc(name)+'</label>').join("");
    openForm(action,"Ignore list",(choices?'<fieldset class="ignore-projects"><legend>Projects</legend>'+choices+'</fieldset>':"")+
      input("repositories","Repositories",{type:"textarea",value:list.repositories.join("\n"),placeholder:"owner/repository",help:"One GitHub owner/repo or absolute checkout path per line."}),
      "Save ignore list",{},"Work pauses for these repositories, projects and their subprojects. Removing an entry lets work resume.");
  }
};
const usesOwnSignIn=(c,provider)=>{
  if (!signInNames[provider]) return false;
  if (c?.kind==="slack") return !!c.auth_method;
  if (c?.kind==="github") return ["gh_account","github_cli"].includes(c.auth_method);
  return c?.kind!=="email" || c.config?.imap_host?.toLowerCase()==="imap.gmail.com";
};
const sourceActions={
  connect(el,{id,kind}) {
    const c=state.connections.find(k=>String(k.id)===id), provider=c?.kind||kind;
    if (!schemas[provider]) { showError("Connector setup is unavailable. Reload connection details and try again."); return; }
    if (usesOwnSignIn(c,provider)) void openSignIn(provider,c);
    else manualConnection(provider,c);
  },
  disconnect:(el,{action,id})=>confirmAction(action,id),
  manual() { const ctx=dialogState; cancelSignIn(ctx); manualConnection(ctx.kind,ctx.connection); },
  "browser-signin"() {
    const ctx=dialogState;
    ctx.stage="start"; $("#auth-step").replaceChildren();
    authButton("Continue with "+signInNames[ctx.kind]);
    void submitSignIn($("#auth-form"));
  },
  "restart-signin":()=>restartSignIn(dialogState),
  "github-work"(el,{id}) { const c=state.connections.find(c=>c.id===id); if (c) void browseGitHub(c); },
  "github-page":el=>void browseGitHub(dialogState.connection,dialogState.view,Number(el.dataset.page)),
  "github-review":el=>void mutate({op:"github_review_item",id:dialogState.connection.id,repo:el.dataset.repo,number:Number(el.dataset.number)},"Submitted for discovery."),
  "chat-settings"(el,{kind}) {
    const name=kind==="claude"?"Claude":"ChatGPT", saved=state.suggestions.config.chats?.[kind];
    const folder='<label class="field"><span>Extracted chat export folder (optional)</span><span class="repository-picker">'+
      '<input name="folder" readonly value="'+esc(saved?.folder||"")+'" placeholder="No export folder selected">'+button("Choose folder…","choose-repository",null,"secondary")+
      button("Clear","clear-chat-folder",null,"quiet")+'</span></label>';
    openForm("chat_source_config",name+" chat activity",folder,saved?"Save":"Connect "+name,{kind},
      "Every five minutes, your selected AI CLI receives recent requests and replies from "+(kind==="claude"?"Claude Desktop Code sessions":"ChatGPT desktop work sessions")+
      " to suggest unfinished tasks. For standard chats, select an extracted "+name+" export. Only the last three hours are considered.");
  },
  "clear-chat-folder"(el) { el.closest(".repository-picker").querySelector("input").value=""; },
  "chat-disconnect":(el,{kind})=>void mutate({op:"chat_source_config",provider:kind,enabled:false},"Chat sync stopped."),
  "suggestion-config"() {
    const c=state.suggestions.config;
    openForm("suggestion_config","Local activity",repositoryFields(c.folders,true)+selectField("foreground","Frontmost app",[[false,"Do not sample"],[true,"Sample app name"]],c.foreground),"Save sources",{},
      "Every five minutes, the selected AI CLI can use filenames, modification times, your Git commit subjects and optional app names alongside connected activity.");
  }
};
const memoryActions={
  skill(el,{id}) {
    const s=state.skills.find(k=>String(k.id)===id); if (!s) return;
    const previous=recent(state.skills.filter(x=>x.kind===s.kind&&Number(x.at)<Number(s.at)),"at")[0], control=skillControl(s,previous);
    const body=facts([["Revision",s.id],["Saved",fullDate(s.at)],["Status",skillState(s)],["Reason",s.reason]])+group("Revision text",quote(s.body))+(previous?'<details><summary>Changes from previous revision</summary>'+revisionDiff(previous.body,s.body)+'</details>':"");
    showDialog("skill",titleCase(s.kind)+" revision",body,{id},control?dialogFooter(control):"");
  },
  revert_skill:(el,{action,id})=>confirmAction(action,id)
};
function skillControl(s,previous) {
  if (s.active) return s.kind!=="workflow"||previous?button("Revert revision","revert_skill",null,"secondary",dataId(s.id)):"";
  if (s.kind!=="style" || ["Declined","Reverted"].includes(skillState(s))) return "";
  return button("Decline","reject_skill",null,"secondary",dataId(s.id))+button("Approve style","accept_skill","check","primary",dataId(s.id));
}
const settingsActions={
  rule(el,{kind,project}) {
    const rule=state.rules.find(r=>r.kind===kind && r.project===project);
    openForm("rule",rule?"Edit rule":"Add rule",projectField(project||defaultProject(),!!rule)+input("kind","Decision type",{value:kind,required:true,readonly:!!rule,placeholder:"e.g. reply, status or commitment"})+selectField("mode","When it is ready",Object.entries(modes),rule?.mode||"review"),"Save rule",{kind,project});
  },
  handoff(el,{kind,project}) {
    const h=(state.handoffs||[]).find(h=>h.project===project && h.kind===kind);
    if (h) openTrust({project,kinds:[kind],operations:h.operations});
  },
  untrust:(el,{kind,project})=>void mutate({op:"rule",project,kind,mode:"review"},titleCase(kind)+" in "+project+" asks you first again."),
  "live-mode"() {
    openForm("settings","Turn on live mode",'<input type="hidden" name="dry" value="false"><p>What you trust goes out without asking, including matching proposals that are already waiting.'+(state.settings.auto_repository!==false?' Ready pull requests are merged and new issues are filed too. To keep approving those, close this and turn off their switch first.':'')+' Everything else still waits for your approval.</p><p class="form-intro">You can switch back to dry mode at any time.</p>',"Turn on live mode");
  },
  agents:()=>void loadAgents(true),
  "agent-sign-in":el=>void signInAgent(el.dataset.agent),
  "hermes-install":()=>void hermesAction("hermes_install"),
  "hermes-dashboard":()=>void hermesAction("hermes_dashboard"),
  "instance-code":()=>void pairingCode(),
  "instance-checkout"() {
    openForm("instance_checkout","Add a checkout on this instance",input("path","Path of a Git checkout",{required:true,placeholder:"/home/me/src/project"}),"Add",{},
      "Coding tasks for this repository's origin can then move to this instance with their worktree.");
  },
  "instance-join"() {
    openForm("instance_join","Join another instance",input("address","Address of the other instance",{required:true,placeholder:"vps.example.com:8802"})+input("code","Pairing code",{required:true,placeholder:"XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"}),"Pair",{},
      "Pair only machines you control. Paired instances share your logins.");
  },
  "instance-rename"() { openForm("instance_rename","Rename this instance",input("name","Name",{required:true,value:state.instances.name}),"Save"); },
  "instance-remove"(el) {
    const {peer}=el.dataset, name=state.instances.peers.find(p=>p.id===peer)?.name;
    openForm("instance_remove","Remove instance",'<p>'+esc(name||"This instance")+' stops syncing and the workspace key is rotated. It keeps the logins it already has. Reconnect each account afterwards to revoke them.</p>',"Remove",{peer});
  }
};
const setupActions={
  "setup-jump"(el) {
    const behavior=matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth";
    document.getElementById("step-"+el.dataset.step)?.scrollIntoView({behavior,block:"start"});
  },
  "setup-refresh"() { setupChecked=0; void loadSetup(true); },
  "setup-github":()=>void setupMutate({op:"setup_connect_github"},r=>"Connected GitHub as @"+r.account+"."),
  "setup-skip":el=>void setupMutate({op:"setup_skip",step:el.dataset.step}),
  "setup-dismiss":()=>void setupMutate({op:"setup_dismiss"},"Setup hidden. It's still under Settings → Setup."),
  "vps-cancel":()=>void setupMutate({op:"vps_cancel"},"Server setup cancelled."),
  "vps-sign-in":()=>void vpsSignIn()
};
function handleAction(el, loaded=null) {
  const {action,id,kind,project}=el.dataset;
  const summary=id?findTask(id):null, full=loaded || fullTask(summary);
  if (summary && !full && fullTextActions.has(action)) {
    loadFullTask(summary).then(task=>handleAction(el,task),e=>notify(e.message)); return;
  }
  if (Object.hasOwn(changeActions,action)) void mutate({op:action,id},changeActions[action]);
  else if (Object.hasOwn(actions,action)) actions[action](el,{action,id,kind,project,t:full || summary});
}
// Actions that are one change to the service, with what to say once it is saved.
const changeActions={
  suggestion_scan:"Activity check queued.",
  suggestion_start:"Task queued.",
  suggestion_dismiss:"Suggestion dismissed.",
  promote:"Moved to Todo.",
  self_check:"App checks queued.",
  connect_app_repo:"App repository connected.",
  reject_skill:"Style suggestion declined.",
  accept_skill:"Style guidance approved.",
  retry:"Preparation queued.",
  schedule_cancel:"Schedule cancelled.",
  context_retire:"Context retired. Agents will no longer receive it.",
  context_restore:"Context restored.",
  learning_remove:"Removed. Agents will no longer use it.",
  sync:"Source sync requested."
};
// Every other action, by the area it belongs to. Each gets the element, then its data and the task it names.
const actions={
  ...pageActions, ...taskActions, ...logActions, ...inboxActions, ...assistantActions, ...formActions, ...projectActions, ...sourceActions, ...memoryActions, ...settingsActions, ...setupActions
};
