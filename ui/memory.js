"use strict";

// What agents know: context, schedules, lessons and style.
const dayNames=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
function timing(s) {
  if (s.once_at) return "Once at "+fullDate(s.once_at);
  const days=s.days?.length && s.days.length<7 ? s.days.map(d=>dayNames[d]).join(", ") : "Every day";
  return days+" at "+s.time;
}
function scheduleState(s) {
  if (s.status==="active") return s.next?"Next "+fullDate(s.next):"Active";
  if (s.status==="cancelled") return "Cancelled by "+(s.cancelled_by==="user"?"you":"your assistant")+": "+(s.cancel_reason||"");
  return "Finished";
}
function contextPage() {
  const hermes = state.hermes?.last_call ? "Your assistant last worked on context and schedules "+relativeDate(state.hermes.last_call)+"." :
    "Your assistant hasn't worked on context yet. Once it is installed and signed in (Settings → Agents), it updates context and schedules during its sweeps.";
  const rank = (active,first) => active ? (first?0:1) : 2;
  const schedules = [...(state.schedules||[])].sort((a,b)=>rank(a.status==="active")-rank(b.status==="active")).map(s=>entry("clock",s.title,
    [timing(s),s.project,(s.origin==="inferred"?"Inferred: ":"You asked: ")+s.reason,scheduleState(s)].join(" · "),
    s.status==="active"?button("Cancel","schedule_cancel",null,"secondary",'data-id="'+esc(s.id)+'"'):"")).join("");
  // Stale entries first (Hermes reviews them next), then active, then retired.
  const entries = [...(state.context||[])].sort((a,b)=>rank(a.status==="active",a.stale)-rank(b.status==="active",b.stale)).map(e=>entry("context",e.subject,
    [titleCase(e.kind),e.project,e.status==="retired"?"Retired: "+(e.retired_reason||""):e.stale?"Stale, withheld from agents until your assistant reviews it":"Review "+compactDate(e.review_at),e.body].join(" · "),
    e.status==="retired"?button("Restore","context_restore",null,"quiet",'data-id="'+esc(e.id)+'"'):button("Retire","context_retire",null,"secondary",'data-id="'+esc(e.id)+'"'))).join("");
  return '<div class="policy-note">'+icon("context")+'<span>'+esc(hermes)+'</span></div>'+
    section("Schedules","",schedules||empty("No schedules yet. Ask for recurring work in a task, for example “every Friday, summarize open pull requests”."))+
    section("What agents know","",entries||empty("No context yet."));
}
// Every change to what agents know, newest first. See docs/specs/learning-from-interactions.md.
let learnedAuthor = "";
const learnedAuthors = {hermes:"Your assistant", agent:"A task agent", user:"You"};
const learnedVerbs = {learned:"learnt", updated:"updated", proposed:"proposed", approved:"approved", retired:"retired", restored:"restored", removed:"removed", declined:"declined", reverted:"reverted"};
function learnedList() {
  const rows=(state.learnings||[]).filter(r=>!learnedAuthor||r.author===learnedAuthor);
  if (!rows.length) return empty(learnedAuthor?"Nothing learnt by "+learnedAuthors[learnedAuthor].toLowerCase()+" yet.":"Nothing learnt yet. Corrections, answers and messages to your assistant become lessons here.");
  return rows.map(r=>{
    const who=learnedAuthors[r.author]||titleCase(r.author);
    const title=who+" "+(learnedVerbs[r.action]||r.action)+" · "+(r.target==="skill"?"":titleCase(r.kind)+" · ")+r.subject;
    const text=r.action==="updated"?'<p class="learned-before"><span>Was</span> '+esc(r.before)+'</p><p><span>Now</span> '+esc(r.after)+'</p>':r.after?'<p>'+esc(r.after)+'</p>':"";
    const from=(r.tasks||[]).map(t=>'<button type="button" class="text-link" data-action="detail" data-id="'+esc(t.id)+'">'+esc(t.title||"Task")+'</button>').join(", ");
    const meta=[fullDate(r.at),r.project,r.reason].filter(Boolean).map(esc).join(" · ")+(from?' · From '+from:"");
    const control=r.in_effect?button("Remove","learning_remove",null,"secondary",'data-id="'+esc(r.id)+'"'):"";
    return '<div class="entry learned-entry"><div class="source-icon">'+icon("learned")+'</div><div class="entry-text"><strong>'+esc(title)+'</strong>'+text+'<small>'+meta+'</small></div><div class="entry-actions">'+control+'</div></div>';
  }).join("");
}
function learnedPage() {
  const pending=state.interactions_pending?'<div class="policy-note">'+icon("learned")+'<span>'+esc(state.interactions_pending===1?"1 of your recent interactions is waiting for your assistant to learn from it.":state.interactions_pending+" of your recent interactions are waiting for your assistant to learn from them.")+'</span></div>':"";
  const authors='<select aria-label="Filter by who learnt it" id="learned-author">'+selectOptions([["","Everyone"],["hermes","Your assistant"],["agent","Task agents"],["user","You"]],learnedAuthor)+'</select>';
  return pending+'<div class="filters">'+authors+'</div><div id="learned-list">'+learnedList()+'</div>';
}
function skillsPage() {
  return (state.skills.length?recent(state.skills,"at").map(s=>'<button class="skill-row" data-action="skill" data-id="'+esc(s.id)+'"><span class="source-icon">'+icon("skills")+'</span><span class="row-title"><strong>'+esc(titleCase(s.kind))+'</strong><small>'+esc(plain(s.body).split("\n").find(Boolean)||"Empty revision")+'</small></span><span class="status '+(s.active?'complete':'neutral')+'">'+esc(skillState(s))+'</span>'+icon("chevron",14)+'</button>').join(""):empty("No saved revisions."));
}
function skillState(s) {
  if (s.active) return "Active";
  if (s.rejected || ["rejected","declined"].includes(s.status)) return "Declined";
  if (s.reverted || s.status==="reverted") return "Reverted";
  return s.status ? titleCase(s.status) : s.kind==="style" ? "Awaiting review" : "Inactive";
}
