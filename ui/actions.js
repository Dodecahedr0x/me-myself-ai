"use strict";

// What each data-action button does.
// Dialogs that show a task's text or approve its version wait for the full task.
const fullTextActions=new Set(["detail","review_proposal","answer","feedback","reconcile"]);
function handleAction(el, loaded=null) {
  const {action,id,kind,project}=el.dataset;
  const summary=id?findTask(id):null;
  if (summary && !loaded && fullTextActions.has(action) && !fullTask(summary)) {
    loadFullTask(summary).then(full=>handleAction(el,full),e=>notify(e.message)); return;
  }
  const t=loaded || (summary && fullTask(summary)) || summary;
  const selectedProject=projectFilter||state.projects[0]?.name||"";
  switch(action) {
    case "menu": document.body.classList.add("menu-open"); $("#scrim").hidden=false; el.setAttribute("aria-expanded","true"); $("#sidebar nav a")?.focus(); return;
    case "close": $("#dialog").close(); return;
    case "log-problems": logProblemsOf=el.dataset.on==="true"?el.dataset.id:""; drawLog(); return;
    case "log-prompt": void togglePrompt(el.dataset.prompt); return;
    case "log-prompt-copy": navigator.clipboard.writeText(prompts.get(el.dataset.prompt)?.text||"").then(()=>notify("Instructions copied"),()=>notify("The instructions could not be copied")); return;
    case "log-copy": if (t) navigator.clipboard.writeText(logText(t)).then(()=>notify("Log copied"),()=>notify("The log could not be copied")); return;
    case "view-log": selectTaskTab($("#tab-activity")); return;
    case "task-tab": selectTaskTab(el); return;
    case "inbox-select": selectInboxTask(el.dataset.id); return;
    case "inbox-back": inboxNarrowOpen=false; renderInbox(); document.querySelector('.inbox-row[data-row="'+CSS.escape(String(selectedTask))+'"] .task-open')?.focus(); return;
    case "pick-option": void pickOption(el); return;
    case "later": openLater(id); return;
    case "snooze-at": $("#dialog").close(); void taskOp({op:"snooze",id,until:Number(el.dataset.until)},Number(el.dataset.until)?"Put off until "+fullDate(el.dataset.until)+". Z undoes it.":"Back in your inbox."); return;
    case "snooze-custom": {
      const value=$("#later-custom")?.value;
      if (!value) { showError("Pick a preset or a time."); return; }
      $("#dialog").close(); void taskOp({op:"snooze",id,until:Math.round(new Date(value)/1000)},"Put off until "+new Date(value).toLocaleString()+". Z undoes it."); return;
    }
    case "set-priority": void taskOp({op:"set_priority",id,priority:el.dataset.priority},"Priority set to "+priorityNames[el.dataset.priority]+". Z undoes it."); return;
    case "go-board": location.hash="board"; return;
    case "board-open": openFromBoard(id); return;
    case "active-projects": togglePicker(!pickerOpen); return;
    case "ticket-close": closeTicket(); return;
    case "ticket-step": stepTicket(Number(el.dataset.step)); return;
    case "palette": openPalette(); return;
    case "palette-run": runPalette(Number(el.dataset.index)); return;
    case "toggle-diff": diffClosed.has(String(id))?diffClosed.delete(String(id)):diffClosed.add(String(id)); renderInbox(); return;
    case "project-move": void moveProject(el.dataset.project,Number(el.dataset.step)); return;
    case "inbox-tab": detailTab=el.dataset.tab; drawCard(); document.querySelector('.detail-tabs [data-tab="'+detailTab+'"]')?.focus(); return;
    case "callout-toggle": collapsedCallouts.has(el.dataset.id)?collapsedCallouts.delete(el.dataset.id):collapsedCallouts.add(el.dataset.id); drawCard(); return;
    case "inbox-instruct": {
      if (ticketId!=null) { $("#instruct-text")?.focus(); return; }
      if (activeView!=="inbox" || String(selectedTask)!==String(id)) { if (activeView!=="inbox") location.hash="inbox"; selectInboxTask(id); }
      requestAnimationFrame(()=>$("#instruct-text")?.focus()); return;
    }
    case "add-repository": $("#repository-rows").insertAdjacentHTML("beforeend",repositoryRow("",dialogState.type==="suggestion_config"));$("#repository-rows").lastElementChild.querySelector("button").focus();rememberForm();return;
    case "remove-repository": el.closest(".repository-picker").remove();rememberForm();return;
    case "chat-settings": {
      const kind=el.dataset.kind, name=kind==="claude"?"Claude":"ChatGPT", saved=state.suggestions.config.chats?.[kind];
      const folder='<label class="field"><span>Extracted chat export folder (optional)</span><span class="repository-picker">'+
        '<input name="folder" readonly value="'+esc(saved?.folder||"")+'" placeholder="No export folder selected">'+button("Choose folder…","choose-repository",null,"secondary")+
        button("Clear","clear-chat-folder",null,"quiet")+'</span></label>';
      openForm("chat_source_config",name+" chat activity",folder,saved?"Save":"Connect "+name,{kind},
        "Every five minutes, your selected AI CLI receives recent requests and replies from "+(kind==="claude"?"Claude Desktop Code sessions":"ChatGPT desktop work sessions")+
        " to suggest unfinished tasks. For standard chats, select an extracted "+name+" export. Only the last three hours are considered.");
      return;
    }
    case "clear-chat-folder": el.closest(".repository-picker").querySelector("input").value="";return;
    case "chat-disconnect": void mutate({op:"chat_source_config",provider:el.dataset.kind,enabled:false},"Chat sync stopped.");return;
    case "suggestion-config": {
      const c=state.suggestions.config;
      openForm("suggestion_config","Local activity",repositoryFields(c.folders,true)+selectField("foreground","Frontmost app",[[false,"Do not sample"],[true,"Sample app name"]],c.foreground),"Save sources",{},
        "Every five minutes, the selected AI CLI can use filenames, modification times, your Git commit subjects and optional app names alongside connected activity.");
      return;
    }
    case "suggestion_scan": void mutate({op:action},"Activity check queued.");return;
    case "suggestion_start": void mutate({op:action,id},"Task queued.");return;
    case "suggestion_dismiss": void mutate({op:action,id},"Suggestion dismissed.");return;
    case "choose-repository": void chooseRepository(el); return;
    case "folder-access": folderAccess(t); return;
    case "allow-folder":
    case "check-folder": void checkFolder(el); return;
    case "open-folder-settings":
      void request("/api/action",{op:"open_folder_settings"}).catch(e=>showError(e.message)); return;
    case "filter": filter=el.dataset.filter; if (activeView!=="tasks") {projectFilter="";query="";location.hash="tasks";} else render(); return;
    case "reload": void getSchemas(); void refresh(); return;
    case "project-details": {
      const name=el.dataset.value, p=state.projects.find(item=>item.name===name);
      const body=facts([["Scope",p?.global?"Workspace-wide":""],["Parent project",p?.parent],["Registered checkouts",p?.repos?.join("\n")],["Tasks",state.tasks.filter(task=>task.project===name).length]]);
      showDialog(action,name,body,{},p?'<div class="dialog-footer">'+projectControls(p)+'</div>':"");
      return;
    }
    case "repository-details": {
      const repo=el.dataset.value;
      const github=/^[\w.-]+\/[\w.-]+$/.test(repo) && !repo.split("/").some(part=>part==="." || part==="..");
      const checkout=repo.startsWith("/")?repo:t?.repository;
      const body=facts([["Project",t?.project],["Local checkout",checkout]])+
        (github?sourceReference("https://github.com/"+repo,"Open on GitHub"):"");
      showDialog(action,repo,body,{},'<div class="dialog-footer">'+exclusionButton("repository",repo)+'</div>');
      return;
    }
    case "set_exclusion": {
      const {scope,value}=el.dataset, ignored=el.dataset.ignored==="true";
      const label=(ignored?"Ignore ":"Unignore ")+scope;
      const impact=ignored?(scope==="project"?"Work pauses for this project, its subprojects and their registered repositories.":"Work pauses for this repository across projects and connected accounts.")+" New matching work is excluded.":"Eligible tasks can resume. Other exclusions still apply.";
      openForm(action,label,facts([[titleCase(scope),value]]),label,{scope,value,ignored},impact);
      return;
    }
    case "ignorelist": {
      const list=state.ignorelist||{projects:[],repositories:[]};
      const projects=state.projects.filter(p=>!p.global).map(p=>p.name);
      const choices=projects.map(name=>'<label><input type="checkbox" name="ignored_project" value="'+esc(name)+'" '+(list.projects.includes(name)?"checked":"")+'> '+esc(name)+'</label>').join("");
      openForm(action,"Ignore list",(choices?'<fieldset class="ignore-projects"><legend>Projects</legend>'+choices+'</fieldset>':"")+
        input("repositories","Repositories",{type:"textarea",value:list.repositories.join("\n"),placeholder:"owner/repository",help:"One GitHub owner/repo or absolute checkout path per line."}),
        "Save ignore list",{},"Work pauses for these repositories, projects and their subprojects. Removing an entry lets work resume.");
      return;
    }
    case "promote": void mutate({op:action,id},"Moved to Todo."); return;
    case "self_check": void mutate({op:action},"App checks queued."); return;
    case "connect_app_repo": void mutate({op:action},"App repository connected."); return;
    case "app_finding": openForm(action,"Report an app finding",input("title","Issue title",{required:true})+input("body","Observed behavior and steps to reproduce",{type:"textarea",required:true}),"Track finding",{},"This finding will enter Tasks for the MeMyselfAI repository."); return;
    case "task": openForm("compose","New task",input("text","Task, or a pasted list",{type:"textarea",required:true,placeholder:"What needs doing? Paste a list and each item becomes its own task."})+projectField(selectedProject)+selectField("priority","Priority",priorityChoices,"medium"),"Start",{},"One task per line of a list, each with its own agent. Any other text is one task, its first line the title."); return;
    case "project": {
      const p=state.projects.find(x=>x.name===project);
      openForm("project",p?"Edit project":"Add project",input("name","Project name",{value:p?.name,required:true,readonly:!!p})+parentField(p)+repositoryFields(p?.repos),"Save project",{project});
      return;
    }
    case "report": openForm("report","Report missed work",input("text","What did the agent miss?",{type:"textarea",required:true,placeholder:"Describe the request and where you saw it."}),"Start investigation",{},"The agent will review connected activity in the three hours leading up to your report."); return;
    case "style": openForm("style","Suggest a writing preference",input("text","Proposed guidance",{type:"textarea",required:true,placeholder:"Describe the style and where it should apply."}),"Submit for review"); return;
    case "rule": {
      const rule=state.rules.find(r=>r.kind===kind && r.project===project);
      openForm("rule",rule?"Edit rule":"Add rule",projectField(project||selectedProject,!!rule)+input("kind","Decision type",{value:kind,required:true,readonly:!!rule,placeholder:"e.g. reply, status or commitment"})+selectField("mode","When it is ready",Object.entries(modes),rule?.mode||"review"),"Save rule",{kind,project});
      return;
    }
    case "agents": void loadAgents(true); return;
    case "chat-quick": void sendChat(el.dataset.text); return;
    case "chat-open-task": openTaskFromChat(id); return;
    case "orchestrator-run": void mutate({op:"orchestrator_settings",run_now:true},"Sweep requested."); return;
    case "orchestrator-toggle": void mutate({op:"orchestrator_settings",enabled:!state.orchestrator.enabled},state.orchestrator.enabled?"Your assistant is paused.":"Your assistant is back on."); return;
    case "agent-sign-in": void signInAgent(el.dataset.agent); return;
    case "hermes-install": void hermesAction("hermes_install"); return;
    case "hermes-dashboard": void hermesAction("hermes_dashboard"); return;
    case "setup-jump": document.getElementById("step-"+el.dataset.step)?.scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth",block:"start"}); return;
    case "setup-refresh": setupChecked=0; void loadSetup(true); return;
    case "setup-github": void setupMutate({op:"setup_connect_github"},r=>"Connected GitHub as @"+r.account+"."); return;
    case "start-dismiss": localStorage.setItem("start-dismissed","1"); renderInbox(); return;
    case "setup-skip": void setupMutate({op:"setup_skip",step:el.dataset.step}); return;
    case "setup-dismiss": void setupMutate({op:"setup_dismiss"},"Setup hidden. It's still under Settings → Setup."); return;
    case "vps-cancel": void setupMutate({op:"vps_cancel"},"Server setup cancelled."); return;
    case "vps-sign-in": void vpsSignIn(); return;
    case "instance-code": void pairingCode(); return;
    case "instance-checkout": openForm("instance_checkout","Add a checkout on this instance",input("path","Path of a Git checkout",{required:true,placeholder:"/home/me/src/project"}),"Add",{},"Coding tasks for this repository's origin can then move to this instance with their worktree."); return;
    case "run-on": void mutate({op:"move",items:["task:"+el.dataset.id],to:el.dataset.peer},"Move requested. It happens once the task is idle and the instances sync."); return;
    case "instance-join": openForm("instance_join","Join another instance",input("address","Address of the other instance",{required:true,placeholder:"vps.example.com:8802"})+input("code","Pairing code",{required:true,placeholder:"XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"}),"Pair",{},"Pair only machines you control. Paired instances share your logins."); return;
    case "instance-rename": openForm("instance_rename","Rename this instance",input("name","Name",{required:true,value:state.instances.name}),"Save"); return;
    case "instance-remove": openForm("instance_remove","Remove instance",'<p>'+esc(state.instances.peers.find(p=>p.id===el.dataset.peer)?.name||"This instance")+' stops syncing and the workspace key is rotated. It keeps the logins it already has. Reconnect each account afterwards to revoke them.</p>',"Remove",{peer:el.dataset.peer}); return;
    case "live-mode": openForm("settings","Turn on live mode",'<input type="hidden" name="dry" value="false"><p>What you trust goes out without asking, including matching proposals that are already waiting.'+(state.settings.auto_repository!==false?' Ready pull requests are merged and new issues are filed too. To keep approving those, close this and turn off their switch first.':'')+' Everything else still waits for your approval.</p><p class="form-intro">You can switch back to dry mode at any time.</p>',"Turn on live mode"); return;
    case "connect": {
      const c=state.connections.find(k=>String(k.id)===id), provider=c?.kind||kind, schema=schemas[provider];
      if (!schema) { showError("Connector setup is unavailable. Reload connection details and try again."); return; }
      if ((c?.kind==="slack" && !c.auth_method) || (c?.kind==="github" && !["gh_account","github_cli"].includes(c.auth_method)) || !signInNames[provider] || (c?.kind==="email" && c.config?.imap_host?.toLowerCase()!=="imap.gmail.com")) manualConnection(provider,c);
      else void openSignIn(provider,c);
      return;
    }
    case "github-work": {const c=state.connections.find(c=>c.id===id);if(c) void browseGitHub(c);return;}
    case "github-page": void browseGitHub(dialogState.connection,dialogState.view,Number(el.dataset.page));return;
    case "github-review": void mutate({op:"github_review_item",id:dialogState.connection.id,repo:el.dataset.repo,number:Number(el.dataset.number)},"Submitted for discovery.");return;
    case "manual": {
      const ctx=dialogState;
      cancelSignIn(ctx);manualConnection(ctx.kind,ctx.connection);
      return;
    }
    case "browser-signin": {
      const ctx=dialogState;
      ctx.stage="start";$("#auth-step").replaceChildren();
      authButton("Continue with "+signInNames[ctx.kind]);
      void submitSignIn($("#auth-form"));return;
    }
    case "restart-signin": {
      const ctx=dialogState;
      cancelSignIn(ctx);void openSignIn(ctx.kind,ctx.connection);return;
    }
    case "review_proposal":
      if (!t) return;
      if (t.status==="review") {
        showDialog(action,t.title,staleWarning(t,action)+proposalPreview(t),{task:t,signature:taskSignature(t)},
          '<div class="dialog-footer">'+button("Cancel","close",null,"quiet")+approvalButton(t)+'</div>');
        return;
      }
      // A refreshed proposal may already have moved to another state.
    case "activity-older": void loadActivity(true); return;
    case "detail": if (t) showDialog("detail",t.title,detailTask(t),{task:t,signature:taskSignature(t)}); return;
    case "pick-checkout":
      void answerWithFolder(id,Number(el.dataset.version)); return;
    case "answer":
      if (t?.repository_question) {
        const paths=t.repository_options || (t.answer_choices||[]).map(c=>c.value).filter(Boolean);
        if (paths.length) {
          openForm("answer","Choose repository",selectField("text","Local repository",[["","Choose a repository"],...paths.map(p=>[p,p])],""),"Submit answer",{id,version:t.version},t.question);
          return;
        }
        void answerWithFolder(id,t.version); return;
      }
    case "feedback": if (t) openForm(action,action==="answer"?"Answer agent question":"Give task feedback",input("text",action==="answer"?"Your answer":"Feedback",{type:"textarea",required:true}),action==="answer"?"Submit answer":"Submit feedback",{id,version:t.version},action==="answer"?(t.question||t.title):t.title); return;
    case "pick-answer":
      void mutate({op:"answer",id,choice:Number(el.dataset.choice),version:Number(el.dataset.version)},"Answer recorded."); return;
    case "reconcile": if (t) openForm(action,"Record delivery outcome",facts([["Operation",t.operation||"reply"],["Account",t.account],["Destination",t.destination],["Subject",t.subject],["Version",t.version]])+draftPreview(t)+selectField("outcome","Verified provider outcome",[["","Choose the verified outcome"],["yes","I verified it was delivered"],["no","I verified it was not delivered"]],"")+(["create issue","create pull request","submit PR review"].includes(t.operation)?input("number",t.operation==="submit PR review"?"GitHub review ID":t.operation==="create issue"?"Verified issue number":"Verified pull request number",{type:"number",help:"Required when recording a verified delivery."}):""),"Record outcome",{id,version:t.version},"Check the destination before recording the outcome of this version."); return;
    case "skill": {
      const s=state.skills.find(k=>String(k.id)===id); if (!s) return;
      const previous=recent(state.skills.filter(x=>x.kind===s.kind&&Number(x.at)<Number(s.at)),"at")[0];
      const body=facts([["Revision",s.id],["Saved",fullDate(s.at)],["Status",skillState(s)],["Reason",s.reason]])+group("Revision text",quote(s.body))+(previous?'<details><summary>Changes from previous revision</summary>'+revisionDiff(previous.body,s.body)+'</details>':"");
      const control=s.active&&(s.kind!=="workflow"||previous)?button("Revert revision","revert_skill",null,"secondary",'data-id="'+esc(s.id)+'"'):!s.active && s.kind==="style" && !["Declined","Reverted"].includes(skillState(s))?button("Decline","reject_skill",null,"secondary",'data-id="'+esc(s.id)+'"')+button("Approve style","accept_skill","check","primary",'data-id="'+esc(s.id)+'"'):"";
      showDialog("skill",titleCase(s.kind)+" revision",body,{id},control?'<div class="dialog-footer">'+control+'</div>':"");
      return;
    }
    case "close_task":
    case "disconnect":
    case "demo":
    case "revert_skill": {
      const copy={close_task:["Close task","Stop work on this task and keep its history. Linked GitHub issues and pull requests stay open.","Close task"],disconnect:["Disconnect account","The agent will stop reading from and delivering to this connection.","Disconnect"],demo:["Load sample workspace","Add sample tasks and activity to this local workspace.","Load samples"],revert_skill:["Revert this revision","The next agent will use the resulting active instructions.","Revert revision"]}[action];
      openForm(action,copy[0],"",copy[2],{id},action==="close_task" && t?t.title+" — "+copy[1]:copy[1]); return;
    }
    case "approve": void mutate({op:action,id,version:Number(el.dataset.version)},"Approval recorded."); return;
    case "reject_skill": void mutate({op:action,id},"Style suggestion declined."); return;
    case "accept_skill": void mutate({op:action,id},"Style guidance approved."); return;
    case "retry": void mutate({op:action,id},"Preparation queued."); return;
    case "schedule_cancel": void mutate({op:action,id},"Schedule cancelled."); return;
    case "context_retire": void mutate({op:action,id},"Context retired. Agents will no longer receive it."); return;
    case "context_restore": void mutate({op:action,id},"Context restored."); return;
    case "learning_remove": void mutate({op:action,id},"Removed. Agents will no longer use it."); return;
    case "handoff": {
      const h=(state.handoffs||[]).find(h=>h.project===project && h.kind===kind);
      if (h) openTrust({project,kinds:[kind],operations:h.operations});
      return;
    }
    case "untrust": void mutate({op:"rule",project,kind,mode:"review"},titleCase(kind)+" in "+project+" asks you first again."); return;
    case "sync": void mutate({op:action},"Source sync requested."); return;
  }
}
