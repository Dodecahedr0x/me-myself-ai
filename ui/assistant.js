"use strict";

// The chat with your assistant.

let chatDraft = "", chatSending = false;
const chatPrompts = [
  ["What's on my plate?","What's on my plate right now? List what needs me first."],
  ["What's stuck?","Which tasks are stuck or failing, and why?"],
  ["What did you do this week?","Report on my activity over the last 7 days: what came in, what you dispatched, what finished, what failed and what is waiting for me. Link each task and lead with what I need to do."],
];
function assistantState(o) {
  if (!o.enabled) return ["neutral","Paused"];
  const busy=o.pending||chatSending;
  const text=busy?"Answering…":["failed","waiting"].includes(o.status)?"Needs attention":titleCase(o.status||"idle");
  return [o.error?"attention":busy||o.status!=="idle"?"progress":"complete",text];
}
const lastSweep=o=>o.last_sweep?"Last sweep "+relativeDate(o.last_sweep):"No sweep yet";
function chatHead() {
  const o=state.orchestrator;
  if (!o) return '<div class="chat-head"><h2>Your assistant</h2></div>';
  const verb=o.enabled?"Pause":"Resume";
  return '<div class="chat-head"><div><h2>Your assistant</h2><p>'+pill(...assistantState(o))+' · '+esc(lastSweep(o))+'</p></div><div class="entry-actions">'+
    '<button type="button" class="iconbtn plain" data-action="orchestrator-run" aria-label="Sweep now" title="Sweep now">'+icon("sync",16)+'</button>'+
    '<button type="button" class="iconbtn plain" data-action="orchestrator-toggle" aria-label="'+verb+' your assistant" title="'+verb+'">'+icon(o.enabled?"pause":"play",16)+'</button></div></div>'+
    (o.error?'<p class="chat-error">'+icon("alert",14)+' '+esc(o.error)+'</p>':"");
}
const chatAuthors={user:"You",hermes:"Assistant",app:"MeMyselfAI"};
function chatMessage(m) {
  const body=m.role==="user"?'<p class="message-text">'+esc(m.text)+'</p>':
    m.role==="hermes"?'<div class="markdown-body">'+chatMarkdown.render(plain(m.text),{tasks:(m.tasks||[]).map(String)})+'</div>'+chatActions(m.tasks):markdown(plain(m.text));
  return '<div class="chat-msg '+esc(m.role)+'"><div class="chat-meta"><strong>'+esc(chatAuthors[m.role]||m.role)+'</strong>'+timeAgo(m.at)+'</div>'+body+'</div>';
}
function chatThread() {
  const o=state.orchestrator;
  if (!o) return empty("Your assistant is not available on this instance.");
  const typing=o.pending||chatSending?'<div class="chat-msg hermes typing" aria-label="Your assistant is answering"><span></span><span></span><span></span></div>':"";
  return (o.messages||[]).map(chatMessage).join("")+typing || '<div class="chat-empty">'+icon("review",22)+'<p>Ask your assistant what is on your plate, why a task is stuck, or for a report on your activity. It reads your connected accounts and can start tasks. Anything it prepares to send still waits for your approval.</p></div>';
}
// One card per task a Hermes message links, with its current status and primary action.
// See docs/specs/hermes-orchestrator.md#message-format-and-actions.
function chatActions(ids) {
  // Only tasks that still need the user; the rest stay as links in the text.
  const tasks=(ids||[]).map(findTask).filter(t=>t && inboxKind(t));
  if (!tasks.length) return "";
  return '<ul class="chat-actions" aria-label="Waiting for you">'+tasks.map(t=>{
    const id=dataId(t.id), primary=taskPrimary(t);
    const question=t.status==="question" && !primary?'<p class="chat-question">'+esc(plain(t.question).slice(0,200))+'</p>'+answerChoices(t):"";
    return '<li><div class="chat-action-head"><button type="button" class="task-ref" data-action="chat-open-task" '+id+'>'+esc(t.title)+'</button>'+inboxPill(t)+'</div>'+question+
      '<div class="chat-action-buttons">'+(primary?button(primary[1],primary[0],primary[2],"primary",id):"")+button("Open","chat-open-task",null,"quiet",id)+'</div></li>';
  }).join("")+'</ul>';
}
let notifiedTask=""; // From a clicked notification, until the task is loaded.
function openTaskFromChat(id) {
  const t=findTask(id); if (!t) return;
  if (!inboxKind(t)) { handleAction({dataset:{action:"detail",id:String(t.id)}}); return; }
  if (!inboxScoped(t)) { inboxProject=""; localStorage.setItem("inbox-project",""); }
  // The Inbox renders on hashchange, after this returns; select first so it opens on this task.
  if (activeView!=="inbox") { selectedTask=t.id; detailTab="activity"; inboxNarrowOpen=true; location.hash="inbox"; return; }
  selectInboxTask(t.id);
}
const assistantBusy=()=>!!(state.orchestrator?.pending||chatSending);
function chatComposer() {
  const busy=assistantBusy(), off=!state.orchestrator;
  const quick=chatPrompts.map(([label,text])=>'<button type="button" class="chip" data-action="chat-quick" data-text="'+esc(text)+'" '+(busy||off?"disabled":"")+'>'+esc(label)+'</button>').join("");
  return '<div class="chip-row chat-quick">'+quick+'</div><form id="chat-form"><label class="sr-only" for="chat-text">Message your assistant</label>'+
    '<textarea id="chat-text" name="text" rows="2" maxlength="4000" placeholder="'+(busy?"Your assistant is answering…":"Message your assistant…")+'" '+(off?"disabled":"")+'>'+esc(chatDraft)+'</textarea>'+
    '<div class="composer-foot"><small>⌘↵ to send</small><button type="submit" class="btn primary send" aria-label="Send" '+(busy||off?"disabled":"")+'>'+icon("send",16)+'</button></div></form>';
}
// The assistant chat, pinned at the top of the inbox.
function renderChat(head,thread,box) {
  setIfChanged(head,chatHead());
  const html=chatThread();
  if (thread.rendered!==html) {
    const pinned=!thread.rendered || thread.scrollHeight-thread.scrollTop-thread.clientHeight<60;
    setIfChanged(thread,html);
    if (pinned) thread.scrollTop=thread.scrollHeight;
  }
  const signature=[assistantBusy(),!!state.orchestrator].join("|");
  if (box.dataset.signature!==signature) {
    const focused=box.contains(document.activeElement) && document.activeElement.id==="chat-text";
    box.innerHTML=chatComposer(); box.dataset.signature=signature;
    if (focused) focusAtEnd($("#chat-text"));
  }
}
async function sendChat(text) {
  text=String(text||"").trim();
  if (!text || chatSending || state.orchestrator?.pending) return;
  chatSending=true; render();
  try {
    await request("/api/action",{op:"orchestrator_prompt",text});
    chatDraft=""; const area=$("#chat-text"); if (area) area.value="";
  } catch(e) { notify(e.message); }
  finally { chatSending=false; await refresh(); }
}
