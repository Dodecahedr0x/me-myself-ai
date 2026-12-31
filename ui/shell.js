"use strict";

// The frame around every page: navigation, page switching and the command palette.

// Four places. Every other page is a tab inside one of them. See docs/specs/simpler-workspace.md#four-places.
const places = {
  inbox:{label:"Inbox",glyph:"inbox",tabs:{inbox:"Inbox"}},
  work:{label:"Work",glyph:"board",tabs:{board:"Board",tasks:"List",activity:"Activity"}},
  memory:{label:"Memory",glyph:"learned",tabs:{context:"Context",learned:"Learned",skills:"Skills & style"}},
  settings:{label:"Settings",glyph:"settings",tabs:{connections:"Connections",projects:"Projects",policies:"Trust","settings?tab=agents":"Agents","settings?tab=instances":"Instances","settings?tab=general":"General",setup:"Setup"}}
};
const tabOf = view => view==="settings"?"settings?tab="+settingsTab():view;
const placeOf = view => Object.keys(places).find(k=>Object.hasOwn(places[k].tabs,tabOf(view)));
const badge=(n,label,cls="")=>n?'<b class="badge '+cls+'" aria-label="'+n+' '+label+'">'+n+'</b>':"";
const isLive=()=>loaded && !state.settings.dry;
function placeLink(key,here) {
  const count=key==="inbox"?badge(state.tasks.filter(t=>inboxKind(t)).length,"need you"):key==="memory"?badge(styleReviews(),"style suggestions to review","quiet"):"";
  return '<a href="#'+Object.keys(places[key].tabs)[0]+'" '+(here===key?'aria-current="page"':'')+'>'+icon(places[key].glyph,18)+'<span>'+esc(places[key].label)+'</span>'+count+'</a>';
}
function accountLink() {
  const who=providerNames[state.settings.provider]||"Choose an agent", live=isLive(), mode=live?"Live mode":"Dry mode";
  return '<a class="account" href="#policies" aria-label="Delivery: '+mode+'. Agent: '+esc(who)+'"><span class="avatar" aria-hidden="true">'+esc(who[0])+'</span><span><strong>'+esc(who)+'</strong><small'+(live?' class="live"':"")+'>'+(loaded?mode:"Connecting…")+'</small></span>'+icon("chevron",14)+'</a>';
}
const pageButtons={
  board:["New task","task","add"], tasks:["New task","task","add"],
  activity:["Report missed work","report","flag"], projects:["Add project","project","add"],
  policies:["Add rule","rule","add"], skills:["Suggest style","style","add"]
};
function toolbar(view) {
  if (!loaded) return "";
  const primary=pageButtons[view]?button(...pageButtons[view],"primary"):view==="connections" && state.connections.length?button("Sync now","sync","sync"):"";
  // Shown only where the sidebar, which carries the same line, is hidden.
  const delivery='<a class="mode '+(isLive()?'live':'')+'" href="#policies">'+icon("shield",13)+(isLive()?"Live mode":"Dry mode")+'</a>';
  return delivery+primary;
}
function placeTabs(place,current) {
  const tabs=Object.entries(place.tabs);
  if (tabs.length<2) return "";
  return '<nav class="tabs place-tabs" aria-label="'+esc(place.label)+'">'+tabs.map(([key,label])=>
    '<a href="#'+key+'"'+(key===current?' aria-current="page"':"")+'>'+esc(label)+(key==="skills"?badge(styleReviews(),"to review","quiet"):"")+'</a>').join("")+'</nav>';
}
function shell(view) {
  const here=placeOf(view);
  setIfChanged($("#sidebar"), '<div class="brand">'+mark+'<span><strong>MeMyselfAI</strong>'+(state.app_version?'<small>Version '+esc(state.app_version)+'</small>':"")+'</span></div><nav>'+Object.keys(places).map(key=>placeLink(key,here)).join("")+'</nav><div class="sidebar-foot">'+accountLink()+'</div>');
  document.body.dataset.view=view; document.body.dataset.place=here;
  setIfChanged($("#bar"), '<div class="toolbar-title"><button type="button" class="iconbtn menu-toggle" data-action="menu" aria-label="Open navigation" aria-controls="sidebar" aria-expanded="false">'+icon("menu")+'</button><h1>'+esc(places[here].label)+'</h1></div><div class="toolbar-actions">'+toolbar(view)+'</div>'+placeTabs(places[here],tabOf(view)));
}
const styleReviews = () => state.skills.filter(s=>s.kind==="style" && !s.active && s.status==="pending").length;
function paletteCommands() {
  const open=ticketId??(activeView==="inbox"?selectedTask:null), t=open!=null?findTask(open):null;
  const go=hash=>()=>{location.hash=hash;}, muted=()=>state.settings.notifications===false;
  return [...(t?taskCommands(t):[]),["New task","N",()=>handleAction({dataset:{action:"task"}})],["Inbox","",go("inbox")],["Board","B",go("board")],
    ["Undo","Z",undoLast],["Search tasks","",()=>{location.hash="tasks"; requestAnimationFrame(()=>$("#task-search")?.focus());}],
    ...Object.values(places).slice(1).flatMap(p=>Object.entries(p.tabs).filter(([k])=>k!=="board").map(([k,name])=>["Go to "+p.label+" · "+name,"",go(k)])),
    ["Order projects","",go("projects")],
    [muted()?"Turn notifications on":"Turn notifications off","",()=>mutate({op:"settings",notifications:muted()},"Notification setting saved.")]];
}
// Commands for the open task: its options first, the last one on top.
function taskCommands(t) {
  const about=" · "+lineOne(t);
  return [...(t.options||[]).map((o,i)=>[o.label+about,String(i+1),()=>pickOption({dataset:{id:t.id,kind:o.kind,option:o.id,version:String(t.version)}})]).reverse(),
    ...Object.entries(priorityNames).map(([k,label])=>["Priority: "+label+about,"",()=>taskOp({op:"set_priority",id:t.id,priority:k},"Priority set to "+label+".")]),
    ["Later"+about,"L",()=>openLater(t.id)],["Reply"+about,"R",()=>handleAction({dataset:{action:"inbox-instruct",id:t.id}})],
    ["Open full details"+about,"",()=>handleAction({dataset:{action:"detail",id:t.id}})]];
}
let paletteItems=[], paletteIndex=0;
function openPalette() {
  showDialog("palette","Command palette",'<input id="palette-input" class="palette-input" placeholder="Type a command…" autocomplete="off" aria-controls="palette-list"><ul id="palette-list" class="palette-list" role="listbox"></ul>');
  $("#dialog").classList.add("palette");
  renderPalette("");
  $("#palette-input").focus();
}
function renderPalette(q) {
  const words=q.toLowerCase().split(/\s+/).filter(Boolean);
  paletteItems=paletteCommands().filter(([label])=>words.every(w=>label.toLowerCase().includes(w))).slice(0,40);
  paletteIndex=Math.min(paletteIndex,Math.max(0,paletteItems.length-1));
  $("#palette-list").innerHTML=paletteItems.map(([label,key],i)=>'<li role="option" aria-selected="'+(i===paletteIndex)+'" data-action="palette-run" data-index="'+i+'"><span>'+esc(label)+'</span>'+(key?'<kbd>'+esc(key)+'</kbd>':"")+'</li>').join("")||'<li class="muted">No matching command.</li>';
  $("#palette-list [aria-selected=true]")?.scrollIntoView({block:"nearest"});
}
function runPalette(i) {
  const item=paletteItems[i]; if (!item) return;
  $("#dialog").close(); void item[2]();
}
const pages = {inbox:()=>inboxSkeleton,board:()=>boardSkeleton,setup:setupPage,tasks:tasksPage,activity:activityPage,connections:connectionsPage,projects:projectsPage,context:contextPage,learned:learnedPage,policies:policiesPage,skills:skillsPage,settings:settingsPage};
function closeMenu() {
  document.body.classList.remove("menu-open"); $("#scrim").hidden=true;
  $(".menu-toggle")?.setAttribute("aria-expanded","false");
}
// What a page draws or loads once its markup is in place.
const afterRender={
  board:()=>renderBoard(),
  inbox() { renderInbox(); void loadSetup(); },
  settings:()=>void loadAgents(),
  setup:()=>void loadSetup()
};
// The part of a page that redraws while you use a field on it, so the field stays.
const redrawAround={
  tasks:drawTaskList,
  activity:drawActivity,
  setup(field) { const p=$("#vps-progress"); if (p && !p.contains(field)) setIfChanged(p,vpsProgress()); }
};
// True when the open page is up to date without drawing it whole.
function redrawInPlace(view) {
  if (activeView!==view) return false;
  if (view==="board") { renderBoard(); return true; }
  if (view==="inbox") { renderInbox(); return true; }
  const field=document.activeElement;
  if (!$("#main").contains(field) || !["INPUT","SELECT"].includes(field.tagName)) return false;
  redrawAround[view]?.(field);
  return !!redrawAround[view] || view==="settings" && field.name==="set-slots";
}
const pageTitle=view=>(view==="inbox"?"Inbox":places[placeOf(view)].tabs[tabOf(view)])+" · MeMyselfAI";
// A link to one connection's activity starts from clean filters.
function scopeActivity(connection) {
  if (activityConnection===connection) return;
  activityConnection=connection; activityProject=""; activityQuery=""; activeView="";
}
function render() {
  const [key,search] = location.hash.slice(1).split("?"), view = Object.hasOwn(pages,key)?key:"inbox", params = new URLSearchParams(search);
  if (view==="settings" && params.get("tab")==="delivery") { location.replace("#policies"); return; }
  scopeActivity(view==="activity" && params.get("connection") || "");
  const switched = activeView!==view;
  shell(view);
  if (!loaded || redrawInPlace(view)) return;
  activeView=view; setIfChanged($("#main"),pages[view]());
  afterRender[view]?.();
  document.title=pageTitle(view);
  if (switched) { closeMenu(); $("#main").scrollTop=0; window.scrollTo(0,0); }
}
