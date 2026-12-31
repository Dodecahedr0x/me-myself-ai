"use strict";

// Helpers every page uses: escaping, icons, dates, names and small pieces of markup.

const $ = selector => document.querySelector(selector);
const esc = (value = "") => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const plain = value => typeof value === "string" ? value : value == null ? "" : JSON.stringify(value, null, 2);
const titleCase = text => String(text ?? "").replace(/[_-]/g, " ").replace(/^./, c => c.toUpperCase());
const paths = {
  ignore:'<circle cx="12" cy="12" r="9"/><path d="m6 6 12 12"/>',
  overview:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  tasks:'<rect x="5" y="4" width="15" height="17" rx="2"/><path d="M9 4V2m7 2V2M9 10h7m-7 4h5"/>',
  activity:'<path d="M2 12h5l3-7 4 14 3-7h5"/>', connections:'<path d="m9 15 6-6m-4-2 2-2a4.2 4.2 0 0 1 6 6l-3 3m-3 3-2 2a4.2 4.2 0 0 1-6-6l3-3"/>',
  projects:'<path d="M3 7V5a1 1 0 0 1 1-1h6l2 3h8a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  policies:'<path d="M4 6h4m5 0h7M4 12h9m5 0h2M4 18h2m5 0h9"/><circle cx="10.5" cy="6" r="2.2"/><circle cx="15.5" cy="12" r="2.2"/><circle cx="8.5" cy="18" r="2.2"/>',
  learned:'<path d="M12 3a6 6 0 0 0-3.5 10.9V17h7v-3.1A6 6 0 0 0 12 3Zm-2.5 17h5"/>',
  skills:'<path d="M3 5c4-1 6 0 9 2 3-2 5-3 9-2v14c-4-1-6 0-9 2-3-2-5-3-9-2Zm9 2v14"/>',
  settings:'<path d="m9.2 4 .7-2h4.2l.7 2 2 .9 2.1-.4 2.1 3.6-1.4 1.6.2 2.3 1.2 1.7-2.1 3.6-2-.3-2 1-.8 2h-4l-.8-2-2-1-2 .3-2.1-3.6 1.3-1.7.1-2.3-1.4-1.6L5.3 4.5l2 .4Z"/><circle cx="12" cy="11.5" r="3"/>',
  setup:'<path d="M9 6h11M9 12h11M9 18h11"/><path d="m3.5 6 1.5 1.5L7.5 5M3.5 12l1.5 1.5L7.5 11"/><circle cx="5" cy="18" r="1.6"/>',
  shield:'<path d="m12 2 8 3.5v6.2c0 5-3.9 8-8 10.3-4.1-2.3-8-5.3-8-10.3V5.5Z"/><path d="m8.8 11.6 2.2 2.1 4.4-4.6"/>',
  add:'<path d="M12 5v14M5 12h14"/>', arrow:'<path d="M4 12h15m-6-6 6 6-6 6"/>', chevron:'<path d="m9 5 7 7-7 7"/>',
  menu:'<path d="M3 5h18M3 12h18M3 19h18"/>', close:'<path d="m5 5 14 14m0-14L5 19"/>',
  check:'<path d="m4 12 5 5L20 6"/>', clock:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  review:'<path d="M3 5h18v12H9l-5 4v-4H3Z"/><path d="M7 9h10m-10 4h7"/>',
  reply:'<path d="m10 5-7 6 7 6v-4c5 0 8 1 11 5-1-7-4-10-11-10Z"/>',
  inspect:'<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  working:'<path d="m13 2-9 12h7l-1 8 10-13h-7Z"/>', done:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  github:'<path fill="currentColor" stroke="none" d="M12 .3a12 12 0 0 0-3.79 23.39c.6.11.82-.26.82-.58v-2.24c-3.34.73-4.04-1.42-4.04-1.42-.55-1.39-1.34-1.76-1.34-1.76-1.09-.75.08-.74.08-.74 1.21.09 1.84 1.24 1.84 1.24 1.07 1.83 2.81 1.3 3.5.99.11-.78.42-1.3.76-1.6-2.67-.31-5.47-1.34-5.47-5.93 0-1.31.47-2.38 1.24-3.22-.12-.3-.54-1.52.12-3.18 0 0 1.01-.32 3.3 1.23a11.48 11.48 0 0 1 6 0c2.29-1.55 3.3-1.23 3.3-1.23.66 1.66.24 2.88.12 3.18.77.84 1.24 1.91 1.24 3.22 0 4.6-2.81 5.62-5.49 5.92.43.37.82 1.1.82 2.22v3.32c0 .32.22.7.83.58A12 12 0 0 0 12 .3Z"/>',
  google:'<path stroke="none" fill="currentColor" d="M21.8 12.2c0-.7-.1-1.4-.2-2.1H12v4h5.5a4.8 4.8 0 0 1-2.1 3.2 6.2 6.2 0 1 1 1-9.8l3-2.9A10.4 10.4 0 1 0 12 22.4c5.8 0 9.8-4.1 9.8-10.2Z"/>',
  repository:'<path d="M5 18.5V5a2 2 0 0 1 2-2h12v18H7a2.5 2.5 0 0 1 0-5h12M9 6v6l2-1.5 2 1.5V6"/>',
  git:'<circle cx="7" cy="5" r="2.5"/><circle cx="7" cy="19" r="2.5"/><circle cx="17" cy="7" r="2.5"/><path d="M7 7.5v9m10-7c0 4-4 5-10 5"/>',
  file:'<path d="M5 3h9l5 5v13H5zM14 3v6h5"/>',
  calendar:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18"/>',
  slack:'<path d="M9 3v10m6-2v10M3 9h10m-2 6h10M6 3v2M3 18h2m13 3v-2m3-13h-2"/>',
  email:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 7 9-7"/>',
  sync:'<path d="M20 5v5h-5m-11 9v-5h5M5.5 9a7.5 7.5 0 0 1 12.8-3l1.7 3M4 15l1.7 3A7.5 7.5 0 0 0 18.5 15"/>',
  search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  stack:'<path d="m3 8 9-5 9 5-9 5Zm0 5 9 5 9-5M3 17l9 5 9-5"/>',
  inbox:'<path d="M3 13h5l1.5 3h5l1.5-3h5"/><path d="M5.5 5h13L21 13v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-5Z"/>',
  home:'<path d="M3 11 12 4l9 7"/><path d="M5 10v10h5v-6h4v6h5V10"/>',
  alert:'<path d="M12 3.5 2.5 20h19Z"/><path d="M12 10v4.5m0 2.5v.01"/>', question:'<circle cx="12" cy="12" r="9"/><path d="M9.6 9.2a2.5 2.5 0 1 1 3.4 2.3c-.7.3-1 .9-1 1.6m0 3v.01"/>',
  pause:'<circle cx="12" cy="12" r="9"/><path d="M10 9v6m4-6v6"/>', x:'<path d="m7 7 10 10M17 7 7 17"/>', user:'<circle cx="12" cy="8" r="4"/><path d="M4.5 21a7.5 7.5 0 0 1 15 0"/>',
  play:'<path d="M7 4.5v15l12-7.5Z"/>', send:'<path d="M4 12 20 4l-5 16-3-7Z"/><path d="m12 13 8-9"/>', bars:'<path d="M6 20v-6m6 6V5m6 15v-9"/>',
  more:'<path fill="currentColor" d="M5 13.3a1.3 1.3 0 1 0 0-2.6 1.3 1.3 0 0 0 0 2.6Zm7 0a1.3 1.3 0 1 0 0-2.6 1.3 1.3 0 0 0 0 2.6Zm7 0a1.3 1.3 0 1 0 0-2.6 1.3 1.3 0 0 0 0 2.6Z"/>',
  up:'<path d="m6 15 6-6 6 6"/>', down:'<path d="m6 9 6 6 6-6"/>', back:'<path d="M20 12H5m6-6-6 6 6 6"/>', expand:'<path d="M14 4h6v6m0-6-7 7M10 20H4v-6m0 6 7-7"/>',
  context:'<circle cx="12" cy="12" r="3"/><circle cx="5" cy="6" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="12" cy="20" r="2"/><path d="m7 7 3 3m7-3-3 3m-2 2v5"/>',
  board:'<rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="9.5" y="4" width="5" height="11" rx="1.5"/><rect x="16" y="4" width="5" height="7" rx="1.5"/>',
  flag:'<path d="M5 22V4m0 0c6-4 8 4 15 0v11c-7 4-9-4-15 0"/>', dot:'<circle cx="12" cy="12" r="4"/>', monitor:'<rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8m-4-3v3"/>'
};
function icon(name, size = 18) {
  return '<svg aria-hidden="true" width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'+(paths[name] || paths.dot)+'</svg>';
}
const sourceIcons = {github:"github",slack:"slack",email:"email",gmail:"email",google:"google",calendar:"calendar",git:"git",file:"file",local:"monitor","mac app":"monitor"};
function namedIcon(glyph,label,size=16) {
  return '<span class="named-icon" role="img" aria-label="'+esc(label)+'" title="'+esc(label)+'">'+icon(glyph,size)+'</span>';
}
function sourceMark(name,size=16) {
  const key=String(name).toLowerCase();
  return Object.hasOwn(sourceIcons,key)?namedIcon(sourceIcons[key],key==="github"?"GitHub":titleCase(name),size):esc(name);
}
const groups = {attention:["review","question","failed","uncertain"], progress:["queued","working","reviewing","sending","scheduled"], backlog:["backlog"], completed:["done"]};
const statusNames = {backlog:"Backlog",reviewing:"Agent review",queued:"Todo",working:"In progress",review:"Needs approval",question:"Needs answer",done:"Done",failed:"Failed",skipped:"Skipped",dismissed:"Dismissed",closed:"Closed",paused:"Ignored",uncertain:"Delivery uncertain",sending:"Sending",scheduled:"Scheduled"};
const compactDate = stamp => stamp ? new Date(Number(stamp)*1000).toLocaleDateString(undefined,{month:"short",day:"numeric"}) : "";
const fullDate = stamp => stamp ? new Date(Number(stamp)*1000).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}) : "";
function relativeDate(stamp) {
  if (!stamp) return "";
  const mins = Math.floor((Date.now()/1000-Number(stamp))/60);
  return mins < 0 ? compactDate(stamp) : mins < 1 ? "Just now" : mins < 60 ? mins+"m ago" : mins < 1440 ? Math.floor(mins/60)+"h ago" : compactDate(stamp);
}
const providerNames = {claude:"Claude Code", codex:"Codex CLI"};
const agentStates = {ready:"Ready",sign_in:"Sign in needed",not_installed:"Not installed",unsupported_version:"Unsupported version",unknown:"Status unavailable"};
const subscriptionNames = {claude:"Claude subscription",codex:"ChatGPT subscription"};
const button = (label, action, glyph, style = "secondary", attrs = "") => '<button type="button" class="btn '+style+'" data-action="'+action+'" '+attrs+'>'+ (glyph ? icon(glyph,16) : "") +esc(label)+'</button>';
const link = (label, view) => '<a class="text-link" href="#'+view+'">'+esc(label)+icon("arrow",15)+'</a>';
const status = value => '<span class="status '+(groups.attention.includes(value)?"attention":groups.progress.includes(value)?"progress":value==="done"?"complete":"neutral")+'"><i></i>'+esc(statusNames[value] || titleCase(value))+'</span>';
const mark = '<span class="brandmark" aria-hidden="true"><i></i><i></i><i></i></span>';
function setIfChanged(el, html) {
  if (el.rendered === html) return;
  const active = el.contains(document.activeElement) ? document.activeElement : null;
  const index = active ? Array.from(el.querySelectorAll("a,button,input,select")).indexOf(active) : -1;
  el.innerHTML = html; el.rendered = html;
  if (active && index >= 0) {
    const controls = [...el.querySelectorAll("a,button,input,select")];
    const match = controls.find(n => n.id && n.id===active.id || n.dataset.id && n.dataset.id===active.dataset.id &&
      n.dataset.action===active.dataset.action && n.dataset.choice===active.dataset.choice && n.dataset.version===active.dataset.version ||
      n.getAttribute("href") && n.getAttribute("href")===active.getAttribute("href"));
    const restored=match || (active.closest(".task-entry") && controls.find(n=>n.dataset.action==="detail" && n.dataset.id===active.dataset.id));
    if (restored) restored.focus({preventScroll:true});
  }
}
const recent = (list,key) => [...list].sort((a,b) => Number(b[key]||0)-Number(a[key]||0));
const dataId = id => 'data-id="'+esc(id)+'"';
const timeAgo = stamp => '<time title="'+esc(fullDate(stamp))+'">'+esc(relativeDate(stamp))+'</time>';
const markdown = text => '<div class="markdown-body">'+taskMarkdown.render(text)+'</div>';
const firstLine = text => plain(text).split("\n").map(s=>s.trim()).find(Boolean)||"";
const matchesTerm = (values,term) => values.some(v=>plain(v).toLowerCase().includes(term));
const plural = (n,one,many) => n+" "+(n===1?one:many);
const toggleIn = (set,key) => { if (!set.delete(key)) set.add(key); };
function focusAtEnd(area) {
  area.focus({preventScroll:true}); area.setSelectionRange(area.value.length,area.value.length);
}
function empty(message, action = "") {
  return '<div class="empty"><span>'+esc(message)+'</span>'+action+'</div>';
}
function selectOptions(values, current) {
  return values.map(([val,label])=>'<option value="'+esc(val)+'" '+(String(val)===String(current)?"selected":"")+'>'+esc(label)+'</option>').join("");
}
function searchInput(id,value,placeholder) {
  return '<label class="search">'+icon("search",16)+'<input type="search" id="'+id+'" placeholder="'+esc(placeholder)+'" aria-label="'+esc(placeholder)+'" value="'+esc(value)+'"></label>';
}
function section(title, action, content) {
  return '<section class="block"><div class="section-title"><h2>'+esc(title)+'</h2>'+action+'</div>'+content+'</section>';
}
function entry(glyph, title, detail, controls = "") {
  const mark=Object.hasOwn(sourceIcons,glyph)?sourceMark(glyph,20):icon(glyph);
  return '<div class="entry"><div class="source-icon">'+mark+'</div><div class="entry-text"><strong>'+esc(title)+'</strong>'+(detail?'<p>'+esc(detail)+'</p>':"")+'</div><div class="entry-actions">'+controls+'</div></div>';
}
const preferenceNames={first:"Run here first",overflow:"Overflow only",never:"Never run agents"};
function choice(name,value,checked,title,detail,extra="") {
  return '<label class="choice"><input type="radio" name="'+name+'" value="'+esc(value)+'"'+(checked?" checked":"")+'><span class="choice-text"><strong>'+esc(title)+'</strong>'+(detail?'<small>'+esc(detail)+'</small>':"")+'</span>'+extra+'</label>';
}
function switchField(name,on,label) {
  return '<label class="switch"><input type="checkbox" name="'+name+'" '+(on?"checked":"")+'><span aria-hidden="true"></span>'+label+'</label>';
}
const pill=(kind,label)=>'<span class="status '+kind+'"><i></i>'+esc(label)+'</span>';
const ago=stamp=>{ const text=stamp?relativeDate(stamp):"never"; return text==="Just now"?"just now":text; };
const priorityNames={urgent:"Urgent",high:"High",medium:"Medium",low:"Low"};
const priorityChoices=Object.entries(priorityNames);
const input = (name,label,options = {}) => {
  const {type="text",value,required,placeholder,help,readonly}=options;
  const attrs='name="'+esc(name)+'" '+(required?"required ":"")+(readonly?"readonly ":"")+'placeholder="'+esc(placeholder)+'"';
  const field=type==="textarea"?'<textarea '+attrs+' rows="5">'+esc(value)+'</textarea>':'<input '+attrs+' type="'+esc(type)+'" autocomplete="'+(type==="password"?"new-password":"off")+'" value="'+esc(value)+'">';
  return '<label class="field"><span>'+esc(label)+'</span>'+field+(help?'<small>'+esc(help)+'</small>':'')+'</label>';
};
function selectField(name,label,choices,current) {
  return '<label class="field"><span>'+esc(label)+'</span><select name="'+esc(name)+'">'+selectOptions(choices,current)+'</select></label>';
}
const quote = obj => '<pre class="quote">'+esc(plain(obj))+'</pre>';
// Only a plain https address becomes a link.
function webAddress(raw) {
  try {
    const url=new URL(raw);
    return url.protocol==="https:" && !url.username && !url.password?url:null;
  } catch { return null; }
}
function sourceReference(raw,label) {
  if (!raw) return "";
  const url=webAddress(raw);
  if (!url) return label?"":esc(raw);
  return '<a class="'+(label?"text-link":"source-link")+'" href="'+esc(url.href)+'" target="_blank" rel="noopener noreferrer">'+esc(label||raw)+(label?icon("arrow",15):"")+'</a>';
}
function facts(items) {
  return '<dl class="facts">'+items.filter(([,v])=>v!=null && v!=="").map(([k,v,source])=>'<div><dt>'+esc(k)+'</dt><dd>'+(source?sourceIdentity(source):esc(plain(v)))+'</dd></div>').join("")+'</dl>';
}
function group(label,html) { return '<section class="detail-group"><h3>'+sourceMark(label)+'</h3>'+html+'</section>'; }
const quoteGroup = (label,value) => present(value)?group(label,quote(value)):"";
const present=v=>v!=null && v!=="" && (!Array.isArray(v)||v.length>0);
const typing=el=>el.matches?.("input,textarea,select,[contenteditable]");
