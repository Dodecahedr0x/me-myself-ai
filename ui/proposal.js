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
  return draftPreviews[t.operation]?.(t) ?? quote(t.draft);
}
// Operations with their own preview. One that can't read its draft leaves it to be quoted as it is.
const draftPreviews={
  "submit PR review":t=>facts([["Review type","Comment"],["Commit",t.payload?.commit_id]])+quote(t.draft),
  calendar_event(t) {
    const event=t.calendar_payload;
    if (!event) return null;
    return facts([["Event",event.summary],["Starts",new Date(event.start.dateTime).toLocaleString()],["Ends",new Date(event.end.dateTime).toLocaleString()]])+
      '<details><summary>Event details</summary>'+quote(t.draft)+'</details>';
  },
  "publish branch"(t) {
    const data=structuredDraft(t);
    return Array.isArray(data?.files)?branchPreview(t,data):null;
  },
  "open pull request"(t) {
    const data=structuredDraft(t);
    return Array.isArray(data?.files)?pullRequestPreview(data.pull_request)+branchPreview(t,data):null;
  },
  "create pull request"(t) {
    const data=structuredDraft(t);
    return data?.head?pullRequestPreview(data):null;
  }
};
const pullRequestPreview=pr=>facts([["Title",pr.title],["Merges",pr.head+" into "+pr.base]])+group("Description",quote(pr.body));
function structuredDraft(t) {
  try { const value=JSON.parse(t.draft); return value && typeof value==="object" ? value : null; } catch { return null; }
}
function branchPreview(t,data) {
  const diffs=new Map((Array.isArray(data.diffs)?data.diffs:[]).map(d=>[d.path,d]));
  return '<p class="policy-note">Publishing writes to GitHub as '+esc(t.account||"your account")+', so it waits for your approval.</p>'+
    facts([["Repository",data.repository],["Branch",data.branch],["Based on",data.base+(data.sha?" at "+String(data.sha).slice(0,7):"")],["Fixes issue",data.issue?"#"+data.issue:""],["Commit message",data.message]])+
    group(plural(data.files.length,"changed file","changed files"),data.files.map(f=>changedFile(f,diffs.get(f.path))).join(""));
}
const lineCount=text=>plural(plain(text).split("\n").length,"line","lines");
const changeNames={added:"new file",modified:"modified",unchanged:"unchanged",binary:"current file is not text"};
function changedFile(f,d) {
  if (!d) return '<details><summary>'+esc(f.path)+' · '+lineCount(f.content)+'</summary>'+quote(f.content)+'</details>';
  const executable=f.mode==="100755", rows=Array.isArray(d.diff)?d.diff:[];
  const mode=executable?"executable (100755)":"regular file ("+esc(f.mode||"100644")+")";
  const stats=d.status==="binary"?"":' · <span class="diff-add">+'+Number(d.additions)+'</span> <span class="diff-del">−'+Number(d.deletions)+'</span>';
  const note=d.truncated?'<p class="policy-note">Showing the first '+(rows.length-2)+' diff lines. The full proposed content is below.</p>':"";
  return '<details class="diff-file"'+(rows.length-2<=80?" open":"")+'><summary>'+esc(f.path)+' · '+esc(changeNames[d.status]||d.status)+stats+(executable?" · executable":"")+'</summary>'+
    (rows.length?diffView(rows):"")+note+'<details><summary>Full proposed content · '+lineCount(f.content)+' · '+mode+'</summary>'+quote(f.content)+'</details></details>';
}
const diffKind=line=>line.startsWith("@@")?"diff-hunk":line.startsWith("+")?"diff-add":line.startsWith("-")?"diff-del":"diff-ctx";
const diffLines=(lines,kind)=>lines.map((line,i)=>'<span class="'+kind(line,i)+'">'+esc(line)+'</span>').join("");
function diffView(rows) {
  const kind=(line,i)=>i<2?"diff-head":line.startsWith("\\")?"diff-note":diffKind(line);
  return '<pre class="diff" aria-label="Unified diff">'+diffLines(rows,kind)+'</pre>';
}
function proposalPreview(t) {
  return proposalCard(t)+proposalDetails(t);
}
function promise(c) {
  if (typeof c!=="object" || !c) return '<li>'+esc(plain(c))+'</li>';
  return '<li>'+esc(c.title||plain(c))+(c.due?' · due '+esc(fullDate(c.due)):"")+'</li>';
}
// The message first: who gets it, who it is from, and the full content. Never collapsed.
// See docs/specs/simpler-workspace.md#the-approval-card.
function proposalCard(t) {
  const promises=(Array.isArray(t.commitments)?t.commitments:[]).map(promise).join("");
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
  return button("Approve this version","approve","check","primary",dataId(t.id)+' data-version="'+esc(t.version)+'" '+(ready?"":"disabled"));
}
