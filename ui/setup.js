"use strict";

// Guided setup. See docs/specs/guided-setup.md.

const stepInfo={
  agent:{title:"Task agent",glyph:"working",why:"Prepares every task: reads the context, drafts replies and edits code. It runs on this Mac with your own Claude or ChatGPT sign-in."},
  accounts:{title:"Accounts",glyph:"connections",why:"Where work comes from. The app reads new activity every minute and turns requests and follow-ups into tasks."},
  projects:{title:"Projects",glyph:"projects",why:"Groups repositories so coding tasks get their own private copy, the right rules and the right reviewers."},
  orchestrator:{title:"Your assistant",glyph:"stack",why:"Sweeps your accounts on a schedule, starts tasks on its own and posts a daily summary."},
  server:{title:"Always-on server",glyph:"sync",why:"Keeps discovery and tasks going while this Mac sleeps or is closed. Both share one workspace."},
  delivery:{title:"Trust",glyph:"shield",why:"Decides what may leave without you. Every send and repository write waits for your approval until you change it."}
};
const vpsActive=()=>["running","needs_password"].includes(setup?.vps?.run?.status);
async function loadSetup(force=false) {
  const wait=vpsActive()?1500:force?0:20000;
  if (setupPending || Date.now()-setupChecked<wait) return;
  setupPending=true; setupChecked=Date.now();
  try { setup=await request("/api/setup"+(force?"?refresh=1":"")); }
  catch { /* keep the last known state */ }
  finally { setupPending=false; }
  if (["setup","inbox"].includes(activeView)) render();
}
// One state per step, used by the progress bar, the flow and the cards.
function stepState(s) {
  if (s.id==="server" && vpsActive()) return "active";
  if (s.ready) return s.id==="server" && s.peers.some(p=>!p.agent_ready||!p.online) ? "partial" : "done";
  if (s.id==="projects" && s.skipped) return "skipped";
  return s.required ? "needed" : "optional";
}
const stateLabels={done:"Ready",partial:"Almost ready",active:"Setting up",needed:"Needs you",optional:"Not set up",skipped:"Skipped"};
const stateKinds={done:"complete",partial:"attention",active:"progress",needed:"attention",optional:"neutral",skipped:"neutral"};
function setupProgress() {
  const steps=setup.steps, required=steps.filter(s=>s.required), optional=steps.filter(s=>!s.required&&s.id!=="delivery");
  const done=list=>list.filter(s=>["done","skipped"].includes(stepState(s))).length;
  const next=steps.find(s=>s.required&&!s.ready) || steps.find(s=>["optional","partial","active"].includes(stepState(s)));
  return {required:done(required),requiredTotal:required.length,optional:done(optional),optionalTotal:optional.length,next,total:done(steps),count:steps.length};
}
function progressBar(compact=false) {
  return '<div class="setup-bar'+(compact?' compact':'')+'" role="img" aria-label="'+esc(setupProgress().total+" of "+setup.steps.length+" steps done")+'">'+
    setup.steps.map(s=>'<span class="seg '+stepState(s)+'" title="'+esc(stepInfo[s.id].title+": "+stateLabels[stepState(s)])+'"></span>').join("")+'</div>';
}
function setupCard() {
  if (!setup || !setup.missing.length || setup.dismissed) return "";
  const p=setupProgress();
  return '<section class="setup-card"><div class="entry-text"><strong>Setup · '+p.required+' of '+p.requiredTotal+' required steps done</strong>'+progressBar(true)+
    '<p>Next: '+esc(stepInfo[p.next.id].title)+'. '+esc(stepSummary(p.next))+'</p></div><div class="entry-actions">'+
    '<a class="btn primary" href="#setup">Continue setup</a>'+button("Dismiss","setup-dismiss",null,"quiet")+'</div></section>';
}
// What to say about each step, and what the user can do for it.
const stepSummaries={
  agent(s) {
    const agent=providerNames[s.agent]||s.label;
    if (s.ready) return agent+" is installed and signed in.";
    if (s.state==="sign_in") return agent+" is installed. Sign in once.";
    if (s.state==="not_installed") return "Install "+agent+" on this Mac, then choose Check again.";
    return agent+": "+(agentStates[s.state]||"status unavailable")+".";
  },
  accounts(s) {
    if (s.ready) return plural(s.count,"account","accounts")+" connected.";
    return s.github_login?"Your GitHub CLI is signed in as @"+s.github_login+". Connect it in one click.":"Connect mail, Slack or GitHub.";
  },
  projects(s) {
    if (s.ready) return plural(s.count,"project has","projects have")+" repositories.";
    return s.skipped?"Skipped. Tasks go to Global until you add a project.":"Add a project with its repository folders, or skip for now.";
  },
  orchestrator(s) {
    if (s.ready) return "Hermes is ready.";
    return s.state==="sign_in"?"Hermes is installed. Sign in once.":"The app is installing its own Hermes. Until it is ready, tasks start from new activity only.";
  },
  server(s) {
    if (vpsActive()) return "Setting up "+setup.vps.run.host+"…";
    if (!s.ready) return "Pick one of your SSH hosts. The app installs, starts and pairs it.";
    const p=s.peers[0], left=[!p.online&&"it has been silent since "+ago(p.last_seen),!p.agent_ready&&"its task agent needs a sign-in"].filter(Boolean);
    return "Paired with "+p.name+(left.length?". Left: "+left.join(", ")+".":", online and syncing.");
  },
  delivery:s=>s.dry?"Dry mode. You approve each send and repository write.":"Live mode. What you trust goes out without asking."
};
const stepSummary=s=>stepSummaries[s.id]?.(s)??"";
const stepControls={
  agent:s=>(s.state==="sign_in"?signInButton(s.agent,"primary"):"")+(s.ready?"":'<a class="btn quiet" href="#settings?tab=agents">Change agent</a>'),
  accounts(s) {
    if (s.ready) return '<a class="btn quiet" href="#connections">Manage</a>';
    return (s.github_login?button("Connect GitHub as @"+s.github_login,"setup-github","github","primary"):"")+'<a class="btn secondary" href="#connections">Other accounts</a>';
  },
  projects(s) {
    if (s.ready) return '<a class="btn quiet" href="#projects">Manage</a>';
    return button("Add project","project","add","secondary")+(s.skipped?"":button("Skip","setup-skip",null,"quiet",'data-step="projects"'));
  },
  orchestrator:s=>s.state==="sign_in"?signInButton("hermes"):"",
  server:s=>s.ready&&s.peers.some(p=>!p.agent_ready)?button("Sign in on server","vps-sign-in",null,"primary"):"",
  delivery:()=>'<a class="btn quiet" href="#policies">Change</a>'
};
const stepActions=s=>stepControls[s.id]?.(s)??"";
const check=(ok,label,detail="",action="")=>'<li class="'+(ok===true?"ok":ok===false?"todo":"info")+'"><span class="mark">'+(ok===true?icon("check",14):ok===false?"":icon("dot",10))+'</span><span><strong>'+esc(label)+'</strong>'+(detail?'<small>'+esc(detail)+'</small>':"")+'</span>'+action+'</li>';
function serverChecklist(s) {
  if (!s.ready) return "";
  const place=s.placement||{};
  return s.peers.map(p=>'<ul class="setup-checklist" aria-label="'+esc(p.name)+' status">'+check(true,"Installed and paired",p.address)+onlineCheck(p)+agentCheck(p)+assistantCheck(p)+pollingCheck(p,place)+'</ul>').join("");
}
const onlineCheck=p=>check(p.online,p.online?"Online and syncing":"Not heard from recently","Last seen "+ago(p.last_seen)+(p.error?" · "+p.error:""));
function agentCheck(p) {
  if (p.agent_ready) return check(p.agent_ready,"Task agent signed in on the server",p.free+" of "+p.slots+" agent slots free. Queued tasks move there when this Mac is full or asleep.");
  return check(p.agent_ready,"Sign in the task agent on the server","Without it the server can't run tasks.",button("Sign in on server","vps-sign-in",null,"secondary"));
}
function assistantCheck(p) {
  const label=p.orchestrator?"Your assistant runs on the server":p.hermes_ready?"Your assistant moves to the server":"Your assistant runs on this Mac";
  return check(p.hermes_ready?true:null,label,p.hermes_ready||p.orchestrator?"":"Install Hermes on the server to keep sweeps going while this Mac sleeps.");
}
function pollingCheck(p,{here,local_only}) {
  const one=local_only===1;
  return check(null,"Polling: "+p.connections+" on the server, "+here+" on this Mac",local_only?local_only+(one?" uses a login":" use logins")+" that stay on this Mac, such as the GitHub CLI, so this Mac keeps polling "+(one?"it":"them")+". While it sleeps, they wait until it wakes.":"Connections move to the server by themselves.");
}
// The host being typed, else the last one used, else the SSH host that looks most like a server.
const suggestedHost=({run,hosts})=>hostDraft||run?.host||hosts.find(h=>/vps|server/i.test(h))||hosts[0];
function vpsForm(open) {
  const {hosts,run}=setup.vps, options=hosts.map(h=>'<option value="'+esc(h)+'"></option>').join("");
  const form='<form class="vps-form" id="vps-form"><label class="field"><span>SSH host</span><input id="vps-host" name="host" list="ssh-hosts" autocomplete="off" spellcheck="false" required value="'+esc(suggestedHost(setup.vps))+'" placeholder="A Host from ~/.ssh/config, or user@host"><datalist id="ssh-hosts">'+options+'</datalist>'+
    '<small>'+(hosts.length?hosts.length+" hosts in your SSH config. ":"No hosts in ~/.ssh/config. ")+'The app connects, copies itself, installs the service, opens the sync port in ufw, installs your task agent and pairs. Running it again updates the server.</small></label>'+
    '<button type="submit" class="btn primary">'+(run?.status==="failed"?"Retry setup":open?"Set up server":"Update or add server")+'</button></form>';
  return open?form:'<details class="vps-more"><summary>Update this server or set up another</summary>'+form+'</details>';
}
function vpsProgress() {
  const run=setup?.vps?.run;
  if (!run) return "";
  const mark={done:"complete",running:"progress",failed:"attention",pending:"neutral"};
  const names={done:"Done",running:"Working",failed:"Failed",pending:"Waiting"};
  const finished=run.steps.filter(st=>st.status==="done").length, total=run.steps.length;
  const current=run.steps.find(st=>st.status==="running"||st.status==="failed");
  const steps=run.steps.map(st=>'<li>'+pill(mark[st.status],names[st.status])+'<span><strong>'+esc(st.label)+'</strong>'+((st.detail||st.seconds!=null)?'<small>'+esc([st.detail,st.seconds!=null?st.seconds+" s":""].filter(Boolean).join(" · "))+'</small>':"")+'</span></li>').join("");
  const head={running:"Setting up "+run.host+": step "+Math.min(finished+1,total)+" of "+total+(current?", "+current.label.toLowerCase():""),needs_password:run.host+" needs your sudo password",failed:"Setup of "+run.host+" stopped at step "+(finished+1)+" of "+total,done:run.host+" is set up",cancelled:"Setup of "+run.host+" cancelled"}[run.status]||run.host;
  const password=run.status==="needs_password"?'<form class="vps-form" id="vps-password-form"><label class="field"><span>Sudo password for '+esc(run.host)+'</span><input id="vps-password" type="password" autocomplete="current-password" required>'+
    '<small>'+esc(run.password_error||"Used once for this setup and never saved.")+'</small></label><button type="submit" class="btn primary">Continue</button>'+button("Cancel","vps-cancel",null,"quiet")+'</form>':"";
  const cancel=run.status==="running"?button("Cancel","vps-cancel",null,"quiet"):"";
  const bar='<div class="run-bar"><span style="width:'+Math.round(100*finished/total)+'%"></span></div>';
  return '<div class="vps-run"><div class="section-title"><h3>'+esc(head)+'</h3>'+cancel+'</div>'+bar+(run.error?'<p class="vps-error" role="alert">'+esc(run.error)+'</p>':"")+password+'<ol class="vps-steps">'+steps+'</ol></div>';
}
function setupPage() {
  if (!setup) return empty("Checking your setup…");
  const p=setupProgress();
  const headline=setup.missing.length?p.required+" of "+p.requiredTotal+" required steps done":"Ready to work";
  const sub=setup.missing.length?"The app checks each step itself and does what it can. The rest is marked Needs you.":"Required steps are done. "+p.optional+" of "+p.optionalTotal+" optional steps are set up.";
  const next=p.next?'<div class="setup-next"><span class="eyebrow">Next</span><strong>'+esc(stepInfo[p.next.id].title)+'</strong><p>'+esc(stepSummary(p.next))+'</p><div class="entry-actions">'+(stepActions(p.next)||"")+button("Go to step","setup-jump",null,"quiet",'data-step="'+p.next.id+'"')+'</div></div>':
    '<div class="setup-next done"><span class="eyebrow">All set</span><strong>Everything is set up</strong><p>New activity becomes tasks on its own. You only approve what leaves.</p></div>';
  const flow='<ol class="setup-flow">'+setup.steps.map((s,i)=>'<li><button type="button" class="flow-step '+stepState(s)+'" data-action="setup-jump" data-step="'+s.id+'"><span class="num">'+(stepState(s)==="done"?icon("check",12):i+1)+'</span>'+esc(stepInfo[s.id].title)+(s.required||s.id==="delivery"?'':' <small>optional</small>')+'</button></li>').join("")+'</ol>';
  const header='<div class="setup-head"><div><h2>'+esc(headline)+'</h2><p class="section-note">'+esc(sub)+'</p></div>'+button("Check again","setup-refresh","sync","quiet")+'</div>'+progressBar()+flow+next;
  const cards=setup.steps.map((s,i)=>{
    const st=stepState(s);
    const extra=s.id==="server"?serverChecklist(s)+(!vpsActive()?vpsForm(!s.ready):"")+'<div id="vps-progress">'+vpsProgress()+'</div>':"";
    return '<article class="setup-step '+st+'" id="step-'+s.id+'"><div class="step-num">'+(st==="done"?icon("check",14):i+1)+'</div><div class="step-body">'+
      '<div class="step-head"><h3>'+esc(stepInfo[s.id].title)+'</h3>'+pill(stateKinds[st],stateLabels[st])+(s.required||s.id==="delivery"?"":'<span class="optional-tag">Optional</span>')+'<div class="entry-actions">'+stepActions(s)+'</div></div>'+
      '<p class="step-status">'+esc(stepSummary(s))+'</p><p class="step-why">'+esc(stepInfo[s.id].why)+'</p>'+extra+'</div></article>';
  }).join("");
  const how='<details class="setup-how"><summary>How work flows once set up</summary><ol>'+
    '<li>Connected accounts are read every minute, on this Mac or the server.</li>'+
    '<li>Requests and follow-ups become tasks, each in its project.</li>'+
    '<li>A fresh task agent prepares each one: a reply, an answer or a code change in a private copy.</li>'+
    '<li>Anything that would leave, such as a reply or a pull request, waits for your approval in dry mode.</li>'+
    '<li>The task stays open until its outcome is verified.</li></ol></details>';
  return '<section class="block setup-page">'+header+cards+how+'</section>';
}
async function vpsStart(host) {
  try { await request("/api/action",{op:"vps_setup",host}); hostDraft=""; setupChecked=0; await loadSetup(); }
  catch(e) { notify(e.message); }
}
async function vpsSignIn() {
  try {
    const r=await request("/api/action",{op:"vps_sign_in"});
    notify(r.opened?"Sign-in opened in Terminal. Finish it there; the server reports ready within a minute.":"Run this in a terminal: "+r.command);
  } catch(e) { notify(e.message); }
}
async function setupMutate(payload,message) {
  try { const r=await request("/api/action",payload); if (message) notify(typeof message==="function"?message(r):message); }
  catch(e) { notify(e.message); }
  setupChecked=0; void refresh(); void loadSetup(true);
}
