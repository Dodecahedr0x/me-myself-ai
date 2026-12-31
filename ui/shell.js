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
function shell(view) {
  const here=placeOf(view), tab=tabOf(view), waiting=state.tasks.filter(t=>inboxKind(t)).length, styles=styleReviews();
  const badge=(n,label,cls="")=>n?'<b class="badge '+cls+'" aria-label="'+n+' '+label+'">'+n+'</b>':"";
  const nav=key=>'<a href="#'+Object.keys(places[key].tabs)[0]+'" '+(here===key?'aria-current="page"':'')+'>'+icon(places[key].glyph,18)+'<span>'+esc(places[key].label)+'</span>'+
    (key==="inbox"?badge(waiting,"need you"):key==="memory"?badge(styles,"style suggestions to review","quiet"):"")+'</a>';
  const who=providerNames[state.settings.provider]||"Choose an agent", live=loaded && !state.settings.dry;
  const account='<a class="account" href="#policies" aria-label="Delivery: '+(live?"Live mode":"Dry mode")+'. Agent: '+esc(who)+'"><span class="avatar" aria-hidden="true">'+esc(who[0])+'</span><span><strong>'+esc(who)+'</strong><small'+(live?' class="live"':"")+'>'+(loaded?(live?"Live mode":"Dry mode"):"Connecting…")+'</small></span>'+icon("chevron",14)+'</a>';
  setIfChanged($("#sidebar"), '<div class="brand">'+mark+'<span><strong>MeMyselfAI</strong></span></div><nav>'+Object.keys(places).map(nav).join("")+'</nav><div class="sidebar-foot">'+account+'</div>');
  document.body.dataset.view=view; document.body.dataset.place=here;
  const buttons = {
    board:["New task","task","add"], tasks:["New task","task","add"],
    activity:["Report missed work","report","flag"], projects:["Add project","project","add"],
    policies:["Add rule","rule","add"], skills:["Suggest style","style","add"]
  };
  const primary = buttons[view] ? button(...buttons[view],"primary") :
    view==="connections" && state.connections.length ? button("Sync now","sync","sync") : "";
  // Shown only where the sidebar, which carries the same line, is hidden.
  const delivery = loaded ? '<a class="mode '+(live?'live':'')+'" href="#policies">'+icon("shield",13)+(live?"Live mode":"Dry mode")+'</a>' : "";
  const tabs=Object.entries(places[here].tabs);
  const strip=tabs.length>1?'<nav class="tabs place-tabs" aria-label="'+esc(places[here].label)+'">'+tabs.map(([key,label])=>
    '<a href="#'+key+'"'+(key===tab?' aria-current="page"':"")+'>'+esc(label)+(key==="skills"?badge(styles,"to review","quiet"):"")+'</a>').join("")+'</nav>':"";
  setIfChanged($("#bar"), '<div class="toolbar-title"><button type="button" class="iconbtn menu-toggle" data-action="menu" aria-label="Open navigation" aria-controls="sidebar" aria-expanded="false">'+icon("menu")+'</button><h1>'+esc(places[here].label)+'</h1></div><div class="toolbar-actions">'+delivery+(loaded?primary:"")+'</div>'+strip);
}
const styleReviews = () => state.skills.filter(s=>s.kind==="style" && !s.active && s.status==="pending").length;
// Command palette: every action by name.
function paletteCommands() {
  const open=ticketId??(activeView==="inbox"?selectedTask:null), t=open!=null?findTask(open):null;
  const cmds=[["New task","N",()=>handleAction({dataset:{action:"task"}})],["Inbox","",()=>{location.hash="inbox";}],["Board","B",()=>{location.hash="board";}],
    ["Undo","Z",undoLast],["Search tasks","",()=>{location.hash="tasks"; requestAnimationFrame(()=>$("#task-search")?.focus());}],
    ...Object.values(places).slice(1).flatMap(p=>Object.entries(p.tabs).filter(([k])=>k!=="board").map(([k,name])=>["Go to "+p.label+" · "+name,"",()=>{location.hash=k;}])),
    ["Order projects","",()=>{location.hash="projects";}],
    [state.settings.notifications===false?"Turn notifications on":"Turn notifications off","",()=>mutate({op:"settings",notifications:state.settings.notifications===false},"Notification setting saved.")]];
  if (t) {
    cmds.unshift(...Object.entries(priorityNames).map(([k,label])=>["Priority: "+label+" · "+lineOne(t),"",()=>taskOp({op:"set_priority",id:t.id,priority:k},"Priority set to "+label+".")]),
      ["Later · "+lineOne(t),"L",()=>openLater(t.id)],["Reply · "+lineOne(t),"R",()=>handleAction({dataset:{action:"inbox-instruct",id:t.id}})],
      ["Open full details · "+lineOne(t),"",()=>handleAction({dataset:{action:"detail",id:t.id}})]);
    (t.options||[]).forEach((o,i)=>cmds.unshift([o.label+" · "+lineOne(t),String(i+1),()=>pickOption({dataset:{id:t.id,kind:o.kind,option:o.id,version:String(t.version)}})]));
  }
  return cmds;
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
function render() {
  const [key,params] = location.hash.slice(1).split("?"), view = Object.hasOwn(pages,key)?key:"inbox";
  if (view==="settings" && new URLSearchParams(params).get("tab")==="delivery") { location.replace("#policies"); return; }
  const scoped = view==="activity" ? new URLSearchParams(params).get("connection") || "" : "";
  if (activityConnection!==scoped) {
    activityConnection=scoped; activityProject=""; activityQuery=""; activeView="";
  }
  const switched = activeView!==view;
  shell(view);
  if (!loaded) return;
  if (activeView===view && $("#main").contains(document.activeElement) && ["INPUT","SELECT"].includes(document.activeElement.tagName)) {
    if (view==="tasks") { setIfChanged($("#task-list"),taskList()); return; }
    if (view==="activity") { setIfChanged($("#activity-list"),activityList()); return; }
    if (view==="board") { renderBoard(); return; }
    if (view==="inbox") { renderInbox(); return; }
    if (view==="settings" && document.activeElement.name==="set-slots") return;
    if (view==="setup") { const p=$("#vps-progress"); if (p && !p.contains(document.activeElement)) setIfChanged(p,vpsProgress()); return; }
  }
  if (activeView===view && view==="board") { renderBoard(); return; }
  if (activeView===view && view==="inbox") { renderInbox(); return; }
  activeView=view; setIfChanged($("#main"),pages[view]());
  if (view==="board") renderBoard();
  if (view==="inbox") renderInbox();
  if (view==="settings") void loadAgents();
  if (view==="setup" || view==="inbox") void loadSetup();
  document.title=(view==="inbox"?"Inbox":places[placeOf(view)].tabs[tabOf(view)])+" · MeMyselfAI";
  if (switched) { closeMenu(); $("#main").scrollTop=0; window.scrollTo(0,0); }
}
