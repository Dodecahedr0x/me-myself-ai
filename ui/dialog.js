"use strict";

// The dialog, its forms and their drafts, and the folder picker.

function repositoryRow(path="",activity=false) {
  return '<div class="repository-picker"><input aria-label="'+(activity?"Watched folder":"Local repository")+'" name="repo" value="'+esc(path)+'" placeholder="No folder selected">'+
    button("Choose folder…","choose-repository",null,"secondary")+button("Remove","remove-repository",null,"quiet")+'</div>';
}
function repositoryFields(paths=[],activity=false) {
  return '<div class="field"><span>'+(activity?"Watched folders":"Local repositories")+'</span><div id="repository-rows">'+
    (paths.length?paths:[""]).map(p=>repositoryRow(p,activity)).join("")+'</div><div>'+
    button(activity?"Add folder":"Add repository","add-repository",null,"secondary")+'</div></div>';
}
async function pickFolder(path=null) {
  const picker=window.webkit?.messageHandlers?.chooseRepository;
  return picker?await picker.postMessage(path):(await request("/api/action",{op:"choose_repository"})).path;
}
async function answerWithFolder(id,version) {
  try {
    const path=await pickFolder();
    if (path) await mutate({op:"answer",id,version,text:path,picked_folder:true},"Checkout selected.");
  } catch(e) {
    showError(e.message || "Could not open the folder picker.");
  }
}
function folderAccess(task) {
  const scope=state.projects.find(p=>p.name===task?.project);
  const projects=scope?state.projects.filter(p=>includesProject(scope,p)):state.projects;
  const paths=[...new Set(projects.flatMap(p=>p.repos||[]))];
  const folders=paths.map(path=>{
    const attrs='data-path="'+esc(path)+'"';
    return entry("repository",path,"",button("Choose folder…","allow-folder",null,"secondary",attrs)+
      button("Check access","check-folder","sync","quiet",attrs));
  }).join("");
  showDialog("folder-access","Folder access",
    (folders||empty("Register a checkout under Projects to check its folder access."))+
    '<p class="form-intro">If you missed or denied the macOS prompt, open Files &amp; Folders and enable the folder for MeMyselfAI. Return here to check access.</p>'+
    button("Open Files & Folders settings","open-folder-settings","settings")+
    '<p role="status" id="folder-check-status"></p>');
}
async function checkFolder(el) {
  const path=el.dataset.path, ctx=dialogState, status=$("#folder-check-status");
  if (!ctx || ctx.checking) return;
  const controls=[...$("#dialog").querySelectorAll('[data-action="allow-folder"],[data-action="check-folder"]')];
  ctx.checking=true;
  controls.forEach(b=>b.disabled=true);
  $("#form-error").hidden=true;
  status.textContent="";
  try {
    if (el.dataset.action==="allow-folder") {
      const selected=await pickFolder(path);
      if (!selected || dialogState!==ctx) return;
      if (selected!==path) throw new Error("Choose the registered folder shown here: "+path);
    }
    status.textContent="Checking Git access to "+path+"…";
    await request("/api/action",{op:"check_folder_access",path});
    status.textContent="Git can read "+path+". Waiting tasks will be rechecked.";
  } catch(e) {
    status.textContent="";
    if (dialogState===ctx) showError(e.message || "Could not check folder access.");
  } finally {
    ctx.checking=false;
    controls.forEach(b=>b.disabled=false);
  }
}
async function chooseRepository(button) {
  button.disabled=true;
  try {
    const path=await pickFolder();
    if (path && button.isConnected) {
      button.closest(".repository-picker").querySelector("input").value=path;
      rememberForm();
    }
  } catch {
    if (button.isConnected) showError("Could not open the folder picker. Try again or enter the folder path.");
  } finally {
    button.disabled=false;
  }
}
function projectField(value,locked=false) {
  if (!locked && state.projects.length) return selectField("project","Project",state.projects.map(p=>[p.name,p.name]),value);
  return '<label class="field"><span>Project</span><input name="project" list="known-projects" value="'+esc(value||"")+'" required '+(locked?"readonly":"")+' placeholder="Project name"></label><datalist id="known-projects">'+state.projects.map(p=>'<option value="'+esc(p.name)+'"></option>').join("")+'</datalist>';
}
function showDialog(type,title,body,context={},footer="") {
  const d=$("#dialog");
  if (!d.open) invoker=document.activeElement;
  dialogState={type,...context}; d.className=type==="detail"?"wide":"";
  $("#dialog-body").innerHTML='<div class="dialog-head"><h2 id="dialog-title">'+esc(title)+'</h2><button type="button" class="iconbtn" aria-label="Close dialog" data-action="close">'+icon("close",17)+'</button></div><div class="dialog-content">'+body+'<div class="form-error" role="alert" id="form-error" hidden></div></div>'+footer;
  if (!d.open) d.showModal();
  const focusTarget = d.querySelector('[role="tab"][aria-selected="true"], textarea, input:not([readonly]), select') || d.querySelector("[data-action=close]");
  if (focusTarget) focusTarget.focus({preventScroll:true});
  d.scrollTop=0;
}
const dialogFooter=html=>'<div class="dialog-footer">'+html+'</div>';
const formDrafts=new Map();
const folderForms=["project","suggestion_config"]; // Forms with a list of folders.
function draftKey(type,ctx) { return JSON.stringify([type,ctx.id||"",ctx.kind||"",ctx.project||"",type==="answer"?ctx.version:""]); }
function openForm(type,title,fields,submit,ctx={},description="") {
  const body=(description?'<p class="form-intro">'+esc(description)+'</p>':"")+'<form id="editor">'+fields+'</form>';
  showDialog(type,title,body,ctx,dialogFooter(button("Close","close",null,"quiet")+'<button type="submit" class="btn primary" form="editor">'+esc(submit)+'</button>'));
  const stored=formDrafts.get(draftKey(type,ctx));
  if (stored) restoreForm(type,stored);
}
function restoreForm(type,stored) {
  const form=$("#editor");
  for (const [key,val] of Object.entries(stored)) {
    if (key==="ignored_project") form.querySelectorAll('[name="ignored_project"]').forEach(box=>{box.checked=val.includes(box.value);});
    else if (key==="repos" && folderForms.includes(type)) $("#repository-rows").innerHTML=val.map(p=>repositoryRow(p,type==="suggestion_config")).join("");
    else {
      const field=form.elements.namedItem(key);
      if (field && !field.readOnly) field.value=val;
    }
  }
}
function rememberForm() {
  const form=$("#editor"); if (!form||!dialogState) return;
  const draft={};
  for (const el of form.elements) if (el.name && el.type!=="password") draft[el.name]=el.value;
  if (folderForms.includes(dialogState.type)) {delete draft.repo;draft.repos=new FormData(form).getAll("repo");}
  if (dialogState.type==="ignorelist") draft.ignored_project=new FormData(form).getAll("ignored_project");
  formDrafts.set(draftKey(dialogState.type,dialogState),draft);
}
function showError(message) {
  const el=$("#form-error");
  if ($("#dialog").open && el) { el.textContent=message; el.hidden=false; }
  else notify(message);
}
