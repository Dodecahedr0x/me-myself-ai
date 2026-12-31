"use strict";

// The activity page.

const logClock = new Intl.DateTimeFormat(undefined,{hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
function timeline(items) {
  const today = new Date().toDateString();
  const tasks = new Set(state.tasks.map(t=>String(t.id)));
  const events = items.map(item=>{
    const when = new Date(Number(item.at)*1000);
    const day = when.toDateString()===today ? "" : '<small>'+esc(compactDate(item.at))+'</small>';
    const time = '<time datetime="'+when.toISOString()+'" title="'+esc(fullDate(item.at))+'">'+day+esc(logClock.format(when))+'</time>';
    const viewTask = item.task && tasks.has(String(item.task)) ? '<button type="button" data-action="detail" data-id="'+esc(item.task)+'" class="inline-task">View task '+icon("arrow",12)+'</button>' : "";
    return '<li>'+time+'<div class="event-body"><div class="event-meta"><strong>'+esc(titleCase(item.kind))+'</strong>'+viewTask+'</div><p>'+esc(plain(item.detail))+'</p>'+(item.project?'<small>'+esc(item.project)+'</small>':"")+'</div></li>';
  });
  return '<ol class="timeline">'+events.join("")+'</ol>';
}
// The Activity view reads the log from the server a page at a time, so the page never holds or draws it whole.
// See docs/specs/dashboard.md#responsiveness-with-a-large-activity-log.
let activityView={key:null,events:[],more:false,loading:false,requested:null}, activityTicket=0, activityTimer=null;
function activityFilters() {
  const params={};
  if (activityQuery.trim()) params.q=activityQuery;
  if (activityConnection) params.connection=activityConnection;
  if (activityProject) params.projects=JSON.stringify([...new Set([activityProject,...state.projects.map(p=>p.name).filter(n=>inProject(activityProject,n))])]);
  return new URLSearchParams(params).toString();
}
function drawActivity() { const list=$("#activity-list"); if (activeView==="activity" && list) setIfChanged(list,activityList()); }
// Nothing to do: this page is already on its way, or there is no older one.
function skipsActivity(v,key,older) {
  if (!older) return v.loading && v.inflight===key;
  return v.loading || !v.more || v.key!==key || !v.events.length;
}
async function loadActivity(older=false) {
  const key=activityFilters(), v=activityView;
  if (skipsActivity(v,key,older)) return;
  const params=new URLSearchParams(key);
  if (older) params.set("before",String(v.events[v.events.length-1].id));
  const ticket=++activityTicket; v.inflight=key; v.loading=true;
  if (older) drawActivity();
  try {
    const query=params.toString(), page=await request("/api/activity"+(query?"?"+query:""));
    if (ticket!==activityTicket) return;
    activityView=older?{...v,events:[...v.events,...page.events],more:page.more}:withNewEvents(v,key,page);
  } catch(e) { if (ticket===activityTicket) notify(e.message); }
  finally { if (ticket===activityTicket) { activityView.loading=false; drawActivity(); } }
}
// A poll prepends what is new and keeps the older pages already shown.
function withNewEvents(v,key,page) {
  const top=v.key===key && v.events.length?v.events[0].id:null, newer=top==null?page.events:page.events.filter(e=>e.id>top);
  return top==null || newer.length===page.events.length?{...v,key,events:page.events,more:page.more}:{...v,events:[...newer,...v.events]};
}
function noActivity() {
  if (activityQuery.trim()||activityProject) return "No matching events.";
  return activityConnection?"No activity recorded for this connection.":"No activity yet.";
}
function activityList() {
  const key=activityFilters(), v=activityView;
  if (v.requested!==key) { v.requested=key; setTimeout(()=>void loadActivity(),0); }
  const stale=v.key!==key;
  if (v.key==null || stale && !v.events.length) return empty("Loading activity…");
  if (!v.events.length) return empty(noActivity());
  const more=v.more?'<div class="load-more">'+button(v.loading?"Loading…":"Show older events","activity-older",null,"secondary",v.loading?"disabled":"")+'</div>':"";
  return '<div'+(stale?' aria-busy="true" class="loading-list"':'')+'>'+timeline(v.events)+more+'</div>';
}
// Connected accounts, then what this computer adds, then a filter whose source is gone.
function activitySources() {
  const choices = state.connections.map(c=>[c.id,c.identity && c.label!==c.identity?c.label+" · "+c.identity:c.label]);
  const used = id => state.suggestions?.config?.chats?.[id.slice(8)] || state.activity_meta?.connections?.includes(id);
  choices.push(["desktop:mac","This Mac"],...[["desktop:claude","Claude"],["desktop:chatgpt","ChatGPT"]].filter(([id])=>used(id)));
  if (activityConnection && !choices.some(([id])=>id===activityConnection)) choices.push([activityConnection,"Disconnected source"]);
  return choices;
}
function activityPage() {
  const connections = '<select aria-label="Filter by connection" id="activity-connection">'+selectOptions([["","All connections"],...activitySources()],activityConnection)+'</select>';
  return '<div class="filters">'+searchInput("activity-search",activityQuery,"Search activity")+connections+projectSelect("activity-project",activityProject)+'</div><div id="activity-list">'+activityList()+'</div>';
}
function logLink(id) {
  return link("View log","activity?connection="+esc(encodeURIComponent(id)));
}
