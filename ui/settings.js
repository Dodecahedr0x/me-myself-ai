"use strict";

// Settings, including trust, agents and instances. Every control saves where it sits. See docs/specs/dashboard.md#settings.

const modes = {auto:"Send without asking",review:"Ask me first",user:"Leave to me"};
// What a grant covers, in the user's words. See docs/specs/simpler-workspace.md#trust.
const operationNames = {reply:"replies",close:"closing issues and pull requests","create issue":"new issues","publish branch":"branches","open pull request":"fixes with their pull requests","create pull request":"pull requests","submit PR review":"pull request reviews","merge pull request":"merges",calendar_event:"calendar events"};
const operationName = op => operationNames[op||"reply"]||op;
const ruleFor = (project,kind) => state.rules.find(r=>r.project===project && r.kind===String(kind).toLowerCase());
function ruleText(rule,op) {
  if (!rule || rule.mode!=="review" || !rule.operations?.length || op && !rule.operations.includes(op)) return modes[rule?.mode||"review"];
  return modes.auto+(op?"":": "+rule.operations.map(operationName).join(", "));
}
// The one confirmation for granting trust, from a card or from the list of candidates.
function openTrust({task,project,kinds,operations}) {
  const dry=!!state.settings.dry, what=operations.map(operationName).join(", ");
  const others=dry?state.rules.filter(r=>(r.mode==="auto"||r.operations?.length) && !(r.project===project && kinds.includes(r.kind))):[];
  const waiting=state.tasks.some(t=>t.status==="review" && String(t.id)!==String(task?.id));
  const body=facts([["Goes out alone",titleCase(what)],["Project",project],["Kind of work",kinds.map(titleCase).join(", ")]])+
    '<p>'+(task?"This one is sent now. Later ones":"They")+' go out as soon as they are ready, to whoever they are for. You can take this back in Settings → Trust.</p>'+
    '<p><strong>Still asks you:</strong> anything that makes a promise'+(waiting?", everything already waiting for you":"")+", and every other kind of action.</p>"+
    (dry?'<div class="callout decision trust-dry"><strong>This also ends dry mode.</strong><p>Dry mode holds every send, trusted or not. Ready pull requests and new issues will keep asking.'+
      (others.length?' These rules you set earlier start to apply:</p><ul>'+others.map(r=>'<li>'+esc(titleCase(r.kind)+" in "+r.project+" · "+ruleText(r))+'</li>').join("")+'</ul>':'</p>')+'</div>':"");
  openForm("trust",task?"Always send "+what+" like this?":"Send these without asking?",body,(task?"Send and trust":"Trust")+(dry?", end dry mode":""),
    task?{id:task.id,version:task.version,dry}:{project,kind:kinds[0],dry});
}
function policiesPage() {
  const dry=!!state.settings.dry;
  const ready=(state.handoffs||[]).map(h=>entry("shield",titleCase(h.operations.map(operationName).join(", "))+" for "+h.kind+" work in "+h.project,
    h.delivered+" sent in 30 days, none corrected, no missed work reported",
    button("Trust…","handoff",null,"secondary",'data-project="'+esc(h.project)+'" data-kind="'+esc(h.kind)+'"'))).join("");
  const rules=state.rules.map(r=>{
    const at='data-project="'+esc(r.project)+'" data-kind="'+esc(r.kind)+'"', trusted=r.mode==="auto"||r.operations?.length;
    return entry(trusted?"shield":"policies",titleCase(r.kind)+" in "+r.project,ruleText(r),(trusted?button("Ask me first","untrust",null,"secondary",at):"")+button("Edit","rule",null,"quiet",at));
  }).join("");
  return '<div class="settings-panel"><p class="settings-intro">Decide what may leave without you.</p><fieldset class="choices"><legend>Delivery mode</legend>'+
    choice("set-dry","true",dry,"Dry mode","Everything waits for your approval, even what you have trusted. Agents still find and prepare work on their own.")+
    choice("set-dry","false",!dry,"Live mode","What you trust goes out without asking. Everything else still waits for you.")+'</fieldset>'+
    switchField("set-auto-repository",state.settings.auto_repository!==false,"In live mode, merge ready pull requests and file issues without asking")+
    (ready?section("Ready to trust","",ready):"")+
    section("What you trust","",(dry && rules?'<p class="section-note">Dry mode is on, so none of this goes out alone yet.</p>':"")+(rules||empty("Nothing yet. When you approve something, you can choose to always send others like it.")))+'</div>';
}
async function loadAgents(force=false) {
  if (agentsPending || (!force && Date.now()-agentsChecked<30000)) return;
  agentsPending=true; agentsChecked=Date.now();
  try { agentSetup=await request("/api/agents"+(force?"?refresh=1":"")); }
  catch { agentSetup={harnesses:[]}; }
  finally { agentsPending=false; }
  if (activeView==="settings") render();
}
// MeMyselfAI installs its own Hermes, separate from any other Hermes. See docs/specs/hermes-orchestrator.md#install.
function hermesDetail(a,detail) {
  const install=a.install||{};
  if (install.status==="installing") return a.role+" · Installing: "+(install.step||"starting")+"…";
  if (install.status==="failed" && !a.installed) return a.role+" · Install failed: "+(install.error||"unknown error");
  if (!a.installed) return a.role+" · Installing on first start…";
  return detail+" · Open it directly with "+(a.command||"memyselfai-hermes")+(install.status==="failed"?" · Update failed: "+install.error:"");
}
function hermesControls(a) {
  const install=a.install||{};
  if (install.status==="installing") return "";
  return (a.installed?button("Open dashboard","hermes-dashboard",null,"secondary"):"")+(install.status==="failed"||!a.installed?button("Retry install","hermes-install","sync","quiet"):"");
}
async function hermesAction(op) {
  try {
    const result=await request("/api/action",{op});
    if (op==="hermes_install") { notify("Installing Hermes. This takes a few minutes."); agentsChecked=0; setTimeout(()=>loadAgents(true),3000); }
    else notify(result.opened?"The Hermes dashboard is starting in Terminal. Close that window to stop it.":"Run this on this machine, then open http://127.0.0.1:9119: "+result.command);
  } catch(e) { showError(e.message); }
}
const shortPrint = fp => (fp||"").slice(0,16).match(/.{1,4}/g)?.join(" ")||"";
function instancesSection() {
  const inst=state.instances;
  if (!inst) return "";
  const departed=(inst.departed||[]).map(p=>entry("sync",p.name+" (removed)",p.owns+" items it can't hand over stay with it, such as work on its local folders.")).join("");
  const peers=inst.peers.map(p=>entry("sync",p.name,peerDetail(p),button("Remove","instance-remove",null,"quiet",'data-peer="'+esc(p.id)+'"'))).join("");
  return section("Instances","",thisInstance(inst)+departed+(peers||'<p class="section-note">Run MeMyselfAI on a VPS too and pair it here. Paired instances share tasks, logins and work, and talk to each other directly.</p>'));
}
function thisInstance(inst) {
  const detail=[titleCase(inst.platform),"Fingerprint "+shortPrint(inst.fingerprint),inst.listening?"Accepts paired instances on port "+inst.listening:"Dials out to paired instances",
    inst.owns+" items owned",inst.paired?"Assistant on "+inst.orchestrator:"",inst.checkouts?.length?"Checkouts: "+inst.checkouts.join(", "):""];
  return entry("stack",inst.name+" (this instance)",detail.filter(Boolean).join(" · "),
    button("Rename","instance-rename",null,"quiet")+button("Add checkout","instance-checkout",null,"quiet")+(inst.listening?button("Add instance","instance-code","add"):"")+button("Join","instance-join",null));
}
function peerDetail(p) {
  return [titleCase(p.platform),silent(p)?"Silent; its work moves here after 15 minutes":(p.state||"Not contacted yet"),...peerCapacity(p),
    "Fingerprint "+shortPrint(p.fingerprint),p.owns+" items owned"].filter(Boolean).join(" · ");
}
function peerCapacity(p) {
  const cap=p.capacity||{}, ready=Object.entries(cap.agents||{}).filter(([,v])=>v==="ready").map(([k])=>titleCase(k)).join(", ");
  return [cap.state&&cap.state!=="active"?titleCase(cap.state):"",preferenceNames[cap.preference],cap.battery?"On battery":"",p.last_seen?"Last seen "+relativeDate(p.last_seen):"",
    cap.slots?(cap.free??0)+" of "+cap.slots+" agent slots free":"",ready?"Ready: "+ready:""];
}
const silent=p=>p.trusted&&(!p.last_seen||Date.now()/1000-p.last_seen>120);
async function pairingCode() {
  try {
    const r=await request("/api/action",{op:"instance_code"});
    showDialog("pairing","Add instance",'<p>On the other instance, choose <strong>Join</strong> and enter this instance\'s address with this code. It works once, for '+Math.round(r.expires_in/60)+' minutes.</p><p class="pairing-code"><code>'+esc(r.code)+'</code></p><p class="section-note">Once it joins, both instances share work right away. Connections move to an always-on server by themselves.</p>');
    await refresh();
  } catch(e) { notify(e.message); }
}
const settingsIntro={
  agents:"The command-line agents that prepare tasks, and the assistant that finds them, on this instance.",
  instances:"Machines that share this workspace and its work.",
  general:"Notifications, folder permissions, ignored work, sample data, app updates and app testing."
};
function settingsTab() {
  const tab=new URLSearchParams(location.hash.split("?")[1]).get("tab");
  return Object.hasOwn(settingsIntro,tab)?tab:"general";
}
function agentDetail(a) {
  return [agentStates[a.state]||"Status unavailable",a.version,a.state==="sign_in"?"Run: "+a.sign_in:"",a.detail].filter(Boolean).join(" · ");
}
const signInButton=(agent,style="secondary")=>button("Sign in","agent-sign-in",null,style,'data-agent="'+esc(agent)+'"');
function agentsTab() {
  const rows=agentSetup?.harnesses||[], selected=state.settings.provider;
  const recheck=button("Check again","agents","sync","quiet"), unknown=agentSetup===null?"Checking…":"Status unavailable";
  const signIn=a=>a?.state==="sign_in"?signInButton(a.id):"";
  const tasks=Object.entries(providerNames).map(([id,name])=>{
    const a=rows.find(r=>r.id===id);
    return '<div class="choice-row">'+choice("set-provider",id,id===selected,name,a?agentDetail(a):unknown,id===selected?pill("complete","Prepares tasks"):"")+'<div class="entry-actions">'+signIn(a)+'</div></div>';
  }).join("");
  const h=rows.find(r=>r.id==="hermes");
  const sub=state.settings.orchestrator_subscription||(selected==="codex"?"codex":"claude");
  const subSelect='<label class="inline-field"><span>Uses</span><select name="set-subscription">'+selectOptions(Object.entries(subscriptionNames),sub)+'</select></label>';
  const hermes=h?entry("stack",h.label,hermesDetail(h,agentDetail(h)),subSelect+signIn(h)+hermesControls(h)):entry("stack","Hermes",unknown,subSelect);
  return section("Task agent",recheck,'<p class="section-note">Prepares every task. Install the CLI and sign in from your terminal. It may send task context, including connected activity and code, to its AI service.</p><fieldset class="choices plain"><legend>Task agent</legend>'+tasks+'</fieldset>')+
    section("Agent review","",switchField("set-agent-review",state.settings.agent_review!==false,"Review finished work")+'<p class="section-note">A second agent checks each proposal and result before it reaches you. It sends work back to Todo when something is missing. This uses one more agent run per task.</p>')+
    section("Your assistant","",'<p class="section-note">It runs on Hermes, sweeps your accounts, starts tasks and posts a daily summary.</p>'+hermes);
}
function instancesTab() {
  const inst=state.instances;
  if (!inst) return empty("Instance details unavailable.",button("Retry","reload","sync"));
  const capacity=inst.peers.length?section("This instance's share","",
    '<div class="inline-fields"><label class="field"><span>Tasks on this instance</span><select name="set-preference">'+selectOptions(Object.entries(preferenceNames),state.settings.preference||"first")+'</select></label>'+
    '<label class="field"><span>Agent slots</span><input type="number" name="set-slots" min="0" max="64" value="'+esc(String(state.settings.slots||""))+'" placeholder="Default"><small>How many tasks run here at once. Leave empty for the default.</small></label></div>'):"";
  return instancesSection()+capacity;
}
function appTesting() {
  const repo=state.app_repository?.toLowerCase();
  const connected=repo && state.connections.some(c=>
    c.config?.repository?.toLowerCase()===repo || c.repositories?.some(r=>r.name.toLowerCase()===repo));
  return section("Improve MeMyselfAI","",entry("tasks","App testing","Run the workflow checks or report a problem you observed.",
    button("Run checks","self_check","sync","secondary")+button("Report a finding","app_finding",null,"secondary")+
    (repo && !connected?button("Connect app repository","connect_app_repo",null,"quiet"):"")));
}
function generalTab() {
  const ignored=[(state.ignorelist?.projects||[]).length+" projects",(state.ignorelist?.repositories||[]).length+" repositories"].join(" · ");
  return entry("inbox","Notifications","A macOS notification when a task newly needs you, and when a task your assistant started finishes. Click one to open its task.",switchField("set-notifications",state.settings.notifications!==false,"Notify me"))+
    entry("projects","Folder access","Check a repository folder or update its macOS permission.",button("Manage folder access","folder-access",null))+
    entry("projects","Ignore list",ignored+" ignored",button("Edit ignore list","ignorelist",null))+
    entry("stack","Sample workspace","Add fixture tasks and activity to explore the app.",button("Load sample","demo",null))+appUpdateRow()+appTesting();
}
// The Mac app reports the status line of its updater here. A browser has no updater. See docs/specs/app-updates.md.
let appUpdateLine="", appUpdateAsked=false;
const appUpdater=()=>window.webkit?.messageHandlers?.appUpdate;
const appUpdateEntry=()=>entry("sync","App updates",appUpdateLine||"Reading the version…",button("Check for updates","check-updates",null));
function appUpdateRow() {
  if (!appUpdater()) return "";
  if (!appUpdateAsked) { appUpdateAsked=true; void askUpdater("status"); }
  return '<div id="app-update">'+appUpdateEntry()+'</div>';
}
async function askUpdater(command) {
  try { window.appUpdateChanged(await appUpdater().postMessage(command)); }
  catch(e) { notify(e.message||"The updater is unavailable."); }
}
window.appUpdateChanged=line=>{
  appUpdateLine=String(line||"");
  const row=$("#app-update");
  if (row) setIfChanged(row,appUpdateEntry());
};
function settingsPage() {
  const tab=settingsTab();
  return '<div class="settings-panel"><p class="settings-intro">'+esc(settingsIntro[tab])+'</p>'+{agents:agentsTab,instances:instancesTab,general:generalTab}[tab]()+'</div>';
}
async function signInAgent(agent) {
  try {
    const result=await request("/api/action",{op:"agent_sign_in",agent});
    notify(result.opened?"Sign-in opened in Terminal. Finish it there, then choose Check again.":"Run this in a terminal on this machine: "+result.command);
  } catch(e) { showError(e.message); }
}
// What each control saves, and what to say once it is saved.
const settingChanges={
  dry:()=>[{dry:true},"Dry mode on. Every external write waits for your approval."],
  provider:({value})=>[{provider:value},providerNames[value]+" now prepares tasks."],
  subscription:({value})=>[{orchestrator_subscription:value},"Hermes now uses your "+subscriptionNames[value]+"."],
  preference:({value})=>[{preference:value},"Saved: "+preferenceNames[value]+"."],
  slots:({value})=>[{slots:Number(value||0)},"Agent slots saved."],
  notifications:({checked})=>[{notifications:checked},checked?"Notifications on.":"Notifications off."],
  "agent-review":({checked})=>[{agent_review:checked},checked?"Agents now review finished work.":"Agent review off. Finished work goes straight on."],
  "auto-repository":({checked})=>[{auto_repository:checked},checked?"In live mode, ready pull requests and new issues go out alone.":"Pull requests and issues ask you first."]
};
// Settings save as soon as they change. Live mode alone asks first, because it lets work leave without approval.
function settingChanged(el) {
  const key=el.name.slice(4);
  if (key==="dry" && el.value==="false") { $('input[name="set-dry"][value="true"]').checked=true; handleAction({dataset:{action:"live-mode"}}); return; }
  if (key==="slots" && !/^\d*$/.test(el.value)) { showError("Enter a whole number of agent slots, or leave it empty for the default."); return; }
  const [change,said]=settingChanges[key](el);
  void mutate({op:"settings",...change},said).then(()=>{
    $("#main").rendered=null; render(); // Puts a control back to the saved value if the save failed.
    if (key==="provider"||key==="subscription") { agentsChecked=0; void loadAgents(true); }
  });
}
