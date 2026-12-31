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
function logEntries(t) {
  let run=null;
  const rows=[...taskActivity(t).events].sort((a,b)=>a.at-b.at || a.id-b.id);
  return rows.map(a=>{
    const detail=plain(a.detail), kind=String(a.kind), line=detail.trim().split("\n")[0];
    let data=null; if (["Agent result","Local command","Setup step"].includes(kind)) { try { data=JSON.parse(detail); } catch {} }
    const e={id:String(a.id),at:a.at,name:statusNames[kind]||titleCase(kind),line,full:detail.trim(),problem:/fail|refused|declined|error|not (taken|offered)|unavailable/i.test(kind) || kind==="uncertain"};
    const took=()=>{ const text=run?" after "+duration(a.at-run.at):""; run=null; return text; };
    if (kind==="Agent started") {
      const [role,provider]=detail.split(" · "), saved=detail.match(/ · instructions (\w+)$/); run={at:a.at,role};
      if (saved) Object.assign(e,{prompt:saved[1],full:detail.slice(0,saved.index).trim()});
      Object.assign(e,{name:(agentRoles[role]||titleCase(role))+" started",line:provider==="claude"?"Claude Code":provider==="codex"?"Codex CLI":provider});
    } else if (kind==="Agent result" && data) {
      const role=agentRoles[run?.role]||"Agent";
      const text=data.verdict?(data.verdict==="pass"?"Pass: ":"Changes: ")+data.summary:data.outcome?titleCase(data.outcome)+(data.text?": "+data.text:""):data.reason||data.body||data.question||"";
      Object.assign(e,{name:role+" finished"+took(),line:plain(text).trim().split("\n")[0],full:JSON.stringify(data,null,2)});
    } else if (kind==="Agent failed" || kind==="Agent stopped") {
      const [role,...rest]=detail.split(" · "), text=rest.join(" · ");
      Object.assign(e,{name:(agentRoles[role]||"Agent")+(kind==="Agent failed"?" failed":" stopped")+took(),line:text.split("\n")[0],full:text.trim()});
    } else if (data) {
      const bad=data.timed_out || data.exit_code!==0;
      Object.assign(e,{problem:bad,name:kind==="Setup step"?"Setup step":"Command",line:data.command+" · "+(data.timed_out?"timed out":"exit code "+data.exit_code),full:"$ "+data.command+"\n"+(data.truncated?"[earlier output left out]\n":"")+(data.output||"[no output]")+"\n"+(data.timed_out?"Timed out":"Exit code "+data.exit_code)});
    } else if (/^(Agent review requested changes|Handed over without passing|Agent review will be retried)/.test(detail)) e.problem=true;
    return e;
  });
}
const logText=t=>"Log of "+t.title+"\n"+logEntries(t).map(e=>new Date(e.at*1000).toISOString()+"  "+(e.problem?"! ":"")+e.name+"\n    "+(e.full||e.line).replace(/\n/g,"\n    ")).join("\n");
// The full text an agent received. It can be long, so it loads when asked for.
const prompts=new Map();
function instructions(t,e) {
  if (!e.prompt) return "";
  const p=prompts.get(e.prompt), data='data-id="'+esc(t.id)+'" data-prompt="'+esc(e.prompt)+'"';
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
function ticketLog(t) {
  const logProblems=logProblemsOf===String(t.id), all=logEntries(t), problems=all.filter(e=>e.problem), shown=logProblems?problems:all;
  const a=taskActivity(t);
  if (a.loading && !a.fetched) return '<div class="ticket-log" data-log-of="'+esc(t.id)+'">'+empty("Loading the log…")+'</div>';
  if (!all.length) return empty("Nothing has happened to this task yet.");
  const rows=shown.map(e=>{
    const head='<time datetime="'+new Date(e.at*1000).toISOString()+'">'+esc(logSeconds.format(new Date(e.at*1000)))+'</time><span class="log-text"><strong>'+esc(e.name)+'</strong><span>'+esc(e.line)+'</span></span>';
    return '<li class="'+(e.problem?"problem":"")+'">'+(e.full && (e.full!==e.line || e.line.length>70)?'<details data-log="'+esc(e.id)+'"'+(openLogEntries.has(e.id)?" open":"")+'><summary>'+head+'</summary><pre>'+esc(e.full)+'</pre>'+instructions(t,e)+'</details>':'<div class="log-row">'+head+'</div>')+'</li>';
  }).join("");
  const pick=(on,label)=>'<button type="button" class="chip" data-action="log-problems" data-id="'+esc(t.id)+'" data-on="'+on+'" aria-pressed="'+(logProblems===on)+'">'+label+'</button>';
  return '<div class="ticket-log" data-log-of="'+esc(t.id)+'"><div class="log-bar">'+pick(false,"All <span>"+all.length+"</span>")+pick(true,"Problems <span>"+problems.length+"</span>")+button("Copy log","log-copy","file","quiet",'data-id="'+esc(t.id)+'"')+'</div>'+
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
