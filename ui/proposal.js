"use strict";

// What a task would send, in full, and the rules for it.
const deliveryKinds = t => [...new Set([t.kind,...(t.categories||[]),...(present(t.commitments)?["commitment"]:[])].filter(Boolean))];
function revisionDiff(before,after) {
  const old=plain(before).split("\n"), next=plain(after).split("\n");
  let start=0,tail=0;
  while(start<old.length && start<next.length && old[start]===next[start]) start++;
  while(tail<old.length-start && tail<next.length-start && old[old.length-1-tail]===next[next.length-1-tail]) tail++;
  const removed=old.slice(start,old.length-tail),added=next.slice(start,next.length-tail);
  return (removed.length?group("Removed",quote(removed.join("\n"))):"")+(added.length?group("Added",quote(added.join("\n"))):"") || "<p>Revision text is unchanged.</p>";
}
function draftPreview(t) {
  if (t.truncated?.includes("draft")) return '<p class="section-note" role="status">Loading the full proposal…</p>';
  if (t.operation==="submit PR review") return facts([["Review type","Comment"],["Commit",t.payload?.commit_id]])+quote(t.draft);
  if (t.operation==="calendar_event" && t.calendar_payload) {
    const event=t.calendar_payload;
    return facts([["Event",event.summary],["Starts",new Date(event.start.dateTime).toLocaleString()],["Ends",new Date(event.end.dateTime).toLocaleString()]])+
      '<details><summary>Event details</summary>'+quote(t.draft)+'</details>';
  }
  const data=structuredDraft(t);
  if (t.operation==="publish branch" && Array.isArray(data?.files)) return branchPreview(t,data);
  if (t.operation==="create pull request" && data?.head) return facts([["Title",data.title],["Merges",data.head+" into "+data.base]])+group("Description",quote(data.body));
  return quote(t.draft);
}
function structuredDraft(t) {
  try { const value=JSON.parse(t.draft); return value && typeof value==="object" ? value : null; } catch { return null; }
}
function branchPreview(t,data) {
  const files=data.files, count=files.length+" changed file"+(files.length===1?"":"s");
  const lines=text=>{ const n=plain(text).split("\n").length; return n+" line"+(n===1?"":"s"); };
  const diffs=new Map((Array.isArray(data.diffs)?data.diffs:[]).map(d=>[d.path,d]));
  const mode=f=>f.mode==="100755"?"executable (100755)":"regular file ("+esc(f.mode||"100644")+")";
  const content=f=>'<details><summary>Full proposed content · '+lines(f.content)+' · '+mode(f)+'</summary>'+quote(f.content)+'</details>';
  const file=f=>{
    const d=diffs.get(f.path);
    if (!d) return '<details><summary>'+esc(f.path)+' · '+lines(f.content)+'</summary>'+quote(f.content)+'</details>';
    const label={added:"new file",modified:"modified",unchanged:"unchanged",binary:"current file is not text"}[d.status]||d.status;
    const stats=d.status==="binary"?"":' · <span class="diff-add">+'+Number(d.additions)+'</span> <span class="diff-del">−'+Number(d.deletions)+'</span>';
    const rows=Array.isArray(d.diff)?d.diff:[];
    const note=d.truncated?'<p class="policy-note">Showing the first '+(rows.length-2)+' diff lines. The full proposed content is below.</p>':"";
    return '<details class="diff-file"'+(rows.length-2<=80?" open":"")+'><summary>'+esc(f.path)+' · '+esc(label)+stats+(f.mode==="100755"?" · executable":"")+'</summary>'+
      (rows.length?diffView(rows):"")+note+content(f)+'</details>';
  };
  return '<p class="policy-note">Publishing writes to GitHub as '+esc(t.account||"your account")+', so it waits for your approval.</p>'+
    facts([["Repository",data.repository],["Branch",data.branch],["Based on",data.base+(data.sha?" at "+String(data.sha).slice(0,7):"")],["Fixes issue",data.issue?"#"+data.issue:""],["Commit message",data.message]])+
    group(count,files.map(file).join(""));
}
function diffView(rows) {
  const kind=(line,i)=>i<2?"diff-head":line.startsWith("@@")?"diff-hunk":line.startsWith("+")?"diff-add":line.startsWith("-")?"diff-del":line.startsWith("\\")?"diff-note":"diff-ctx";
  return '<pre class="diff" aria-label="Unified diff">'+rows.map((line,i)=>'<span class="'+kind(line,i)+'">'+esc(line)+'</span>').join("")+'</pre>';
}
function proposalPreview(t) {
  return proposalCard(t)+proposalDetails(t);
}
// The message first: who gets it, who it is from, and the full content. Never collapsed.
// See docs/specs/simpler-workspace.md#the-approval-card.
function proposalCard(t) {
  const promises=(Array.isArray(t.commitments)?t.commitments:[]).map(c=>typeof c==="object" && c?'<li>'+esc(c.title||plain(c))+(c.due?' · due '+esc(fullDate(c.due)):"")+'</li>':'<li>'+esc(plain(c))+'</li>').join("");
  return '<section class="proposal" aria-label="Proposed action">'+facts([["To",t.destination||"Unavailable"],["From",t.account||"Unavailable"],["Subject",t.subject]])+draftPreview(t)+
    (promises?'<div class="promises"><strong>This promises</strong><ul>'+promises+'</ul></div>':"")+
    '<small class="proposal-foot">'+esc(titleCase(t.operation||"reply"))+' · version '+esc(t.version)+'</small></section>';
}
function proposalDetails(t,review="") {
  const op=t.operation||"reply";
  return '<details class="proposal-details"><summary>'+(review?"Agent review and rules":"Rules")+'</summary>'+review+
    group("Rules for this",facts(deliveryKinds(t).map(k=>[titleCase(k),ruleText(ruleFor(t.project,k),op)])))+'</details>';
}
function approvalButton(t) {
  const ready=present(t.draft)&&present(t.account)&&present(t.destination)&&t.version!=null;
  return button("Approve this version","approve","check","primary",'data-id="'+esc(t.id)+'" data-version="'+esc(t.version)+'" '+(ready?"":"disabled"));
}
