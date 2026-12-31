"use strict";

// The log of one task. See docs/specs/ticket-board.md#ticket-log.

// A task's events load on their own when its timeline shows, and again when they are older than one poll.
const taskEvents=new Map();
function taskActivity(t) {
  const id=String(t.id), cached=taskEvents.get(id);
  if (!cached || !cached.loading && Date.now()-cached.fetched>4000) void loadTaskActivity(id);
  return taskEvents.get(id);
}
async function loadTaskActivity(id) {
  const previous=taskEvents.get(id);
  taskEvents.set(id,{events:[],more:false,discovery:null,...previous,loading:true,fetched:previous?.fetched||0});
  let page;
  try { page=await request("/api/activity?limit=500&task="+encodeURIComponent(id)); }
  catch { page={...taskEvents.get(id)}; }
  taskEvents.set(id,{...page,loading:false,fetched:Date.now()});
  if (String(ticketId??(activeView==="inbox"?selectedTask:""))===id) drawCard();
  if (dialogState?.type==="detail" && String(dialogState.task.id)===id) refreshLog();
}
const olderNote=a=>a.more?'<p class="section-note">Showing the latest '+a.events.length+' events. Older events are in the Activity view.</p>':"";
const openLogEntries=new Set(); let logProblemsOf="";  // the ticket whose log shows only problems
const agentRoles={discovery:"Inspector",task:"Task agent",review:"Reviewer",decision:"Question writer",style:"Style agent",improvement:"Discovery trainer"};
const logSeconds=new Intl.DateTimeFormat(undefined,{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
const duration=s=>s<60?Math.max(1,Math.round(s))+" s":s<3600?Math.floor(s/60)+" min "+Math.round(s%60)+" s":Math.floor(s/3600)+" h "+Math.floor(s%3600/60)+" min";
const logJsonKinds=["Agent result","Local command","Setup step"];
function logData(kind,detail) {
  if (!logJsonKinds.includes(kind)) return null;
  try { return JSON.parse(detail); } catch { return null; }
}
const logProblem=/fail|refused|declined|error|not (taken|offered)|unavailable/i;
const reviewProblem=/^(Agent review requested changes|Handed over without passing|Agent review will be retried)/;
function startedLine(detail) {
  const [role,provider]=detail.split(" · "), saved=detail.match(/ · instructions (\w+)$/);
  return {name:(agentRoles[role]||titleCase(role))+" started",line:providerNames[provider]||provider,
    ...(saved?{prompt:saved[1],full:detail.slice(0,saved.index).trim()}:{})};
}
function resultText(data) {
  if (data.verdict) return (data.verdict==="pass"?"Pass: ":"Changes: ")+data.summary;
  if (data.outcome) return titleCase(data.outcome)+(data.text?": "+data.text:"");
  return data.reason||data.body||data.question||"";
}
function resultLine(data,role,took) {
  return {name:(agentRoles[role]||"Agent")+" finished"+took,line:plain(resultText(data)).trim().split("\n")[0],full:JSON.stringify(data,null,2)};
}
function endedLine(kind,detail,took) {
  const [role,...rest]=detail.split(" · "), text=rest.join(" · ");
  return {name:(agentRoles[role]||"Agent")+(kind==="Agent failed"?" failed":" stopped")+took,line:text.split("\n")[0],full:text.trim()};
}
function commandLine(kind,data) {
  const ended=data.timed_out?"timed out":"exit code "+data.exit_code;
  return {problem:data.timed_out || data.exit_code!==0,name:kind==="Setup step"?"Setup step":"Command",line:data.command+" · "+ended,
    full:"$ "+data.command+"\n"+(data.truncated?"[earlier output left out]\n":"")+(data.output||"[no output]")+"\n"+ended[0].toUpperCase()+ended.slice(1)};
}
function logLine(a,kind,detail) {
  const full=detail.trim();
  return {id:String(a.id),at:a.at,name:statusNames[kind]||titleCase(kind),line:full.split("\n")[0],full,problem:logProblem.test(kind) || kind==="uncertain"};
}
function logEntries(t) {
  let run=null; // The agent run that the next result, failure or stop ends.
  return [...taskActivity(t).events].sort((a,b)=>a.at-b.at || a.id-b.id).map(a=>{
    const detail=plain(a.detail), kind=String(a.kind), data=logData(kind,detail), e=logLine(a,kind,detail);
    if (kind==="Agent started") {
      run={at:a.at,role:detail.split(" · ")[0]};
      return {...e,...startedLine(detail)};
    }
    if (kind==="Agent result" && data || kind==="Agent failed" || kind==="Agent stopped") {
      const role=run?.role, took=run?" after "+duration(a.at-run.at):"";
      run=null;
      return {...e,...(data?resultLine(data,role,took):endedLine(kind,detail,took))};
    }
    if (data) return {...e,...commandLine(kind,data)};
    return {...e,problem:e.problem || reviewProblem.test(detail)};
  });
}
const logText=t=>"Log of "+t.title+"\n"+logEntries(t).map(e=>new Date(e.at*1000).toISOString()+"  "+(e.problem?"! ":"")+e.name+"\n    "+(e.full||e.line).replace(/\n/g,"\n    ")).join("\n");
// The full text an agent received. It can be long, so it loads when asked for.
const prompts=new Map();
function instructions(t,e) {
  if (!e.prompt) return "";
  const p=prompts.get(e.prompt), data=dataId(t.id)+' data-prompt="'+esc(e.prompt)+'"';
  if (!p) return '<div class="log-prompt">'+button("Show full instructions","log-prompt","file","quiet",data)+'</div>';
  if (p.loading) return '<p class="log-prompt muted">Loading the instructions…</p>';
  if (p.error) return '<p class="log-prompt muted">'+esc(p.error)+'</p>';
  return '<div class="log-prompt">'+button("Hide instructions","log-prompt","file","quiet",data)+button("Copy instructions","log-prompt-copy","file","quiet",data)+'</div><pre class="prompt-text" tabindex="0" aria-label="Full instructions">'+esc(p.text)+'</pre>';
}
function drawLog() { refreshLog(); drawCard(); }
async function togglePrompt(id) {
  if (prompts.get(id)?.text) { prompts.delete(id); drawLog(); return; }
  prompts.set(id,{loading:true}); drawLog();
  try { prompts.set(id,await request("/api/prompt?id="+encodeURIComponent(id))); }
  catch(e) { prompts.set(id,{error:e.message}); }
  drawLog();
}
function logRow(t,e) {
  const at=new Date(e.at*1000);
  const head='<time datetime="'+at.toISOString()+'">'+esc(logSeconds.format(at))+'</time><span class="log-text"><strong>'+esc(e.name)+'</strong><span>'+esc(e.line)+'</span></span>';
  const more=e.full && (e.full!==e.line || e.line.length>70);
  return '<li class="'+(e.problem?"problem":"")+'">'+(more?'<details data-log="'+esc(e.id)+'"'+(openLogEntries.has(e.id)?" open":"")+'><summary>'+head+'</summary><pre>'+esc(e.full)+'</pre>'+instructions(t,e)+'</details>':'<div class="log-row">'+head+'</div>')+'</li>';
}
function ticketLog(t) {
  const logProblems=logProblemsOf===String(t.id), all=logEntries(t), problems=all.filter(e=>e.problem), shown=logProblems?problems:all;
  const a=taskActivity(t);
  if (a.loading && !a.fetched) return '<div class="ticket-log" data-log-of="'+esc(t.id)+'">'+empty("Loading the log…")+'</div>';
  if (!all.length) return empty("Nothing has happened to this task yet.");
  const rows=shown.map(e=>logRow(t,e)).join("");
  const pick=(on,label)=>'<button type="button" class="chip" data-action="log-problems" '+dataId(t.id)+' data-on="'+on+'" aria-pressed="'+(logProblems===on)+'">'+label+'</button>';
  return '<div class="ticket-log" data-log-of="'+esc(t.id)+'"><div class="log-bar">'+pick(false,"All <span>"+all.length+"</span>")+pick(true,"Problems <span>"+problems.length+"</span>")+button("Copy log","log-copy","file","quiet",dataId(t.id))+'</div>'+
    olderNote(a)+(rows?'<ol>'+rows+'</ol>':empty("No problems recorded."))+'</div>';
}
function refreshLog() {
  const box=$("#dialog .ticket-log"), t=box&&findTask(box.dataset.logOf);
  if (t) setIfChanged(box.parentElement.closest(".log-slot"),ticketLog(t));
}
document.addEventListener("toggle",event=>{
  const id=event.target.dataset?.log; if (!id) return;
  if (event.target.open) openLogEntries.add(id); else openLogEntries.delete(id);
},true);
