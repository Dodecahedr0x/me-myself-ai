"use strict";

// Connected accounts, signing in to them, and browsing GitHub work.

function connectionsPage() {
  const accounts = state.connections.map(accountRow).join(""), sources = Object.entries(schemas).map(sourceRow).join("");
  const local = state.suggestions?.config;
  return (accounts?section("Connected accounts","",accounts):"")+section("Available sources","",sources||empty("Source setup unavailable.",button("Retry","reload","sync")))+
    (local?section("Local activity","",chatRow("claude","Claude",local)+chatRow("chatgpt","ChatGPT",local)+computerRow(local)):"");
}
function accountDetail(c) {
  const services = c.google_services?.join(", ")||(c.auth_method==="slack_workspace"?(c.channel_count||0)+" channels":"");
  return [c.auth_method==="gh_account"?"":c.identity,services,titleCase(c.status),c.owner?"Polled by "+c.owner:"",
    c.reconnect_to_revoke?"Reconnect to revoke the login "+c.reconnect_to_revoke+" kept":""].filter(Boolean).join(" · ");
}
function accountRow(c) {
  const browse = c.repositories?button("Browse work","github-work",null,"secondary",dataId(c.id)):"";
  const row = entry(c.google_services?.length?"google":c.kind,c.label||c.identity||titleCase(c.kind),accountDetail(c),
    logLink(c.id)+browse+button("Configure","connect",null,"secondary",dataId(c.id))+button("Disconnect","disconnect",null,"quiet",dataId(c.id)));
  if (!c.repositories) return row;
  return row+'<details class="github-inventory"><summary>'+c.repositories.length+' repositories</summary>'+c.repositories.map(r=>'<p>'+sourceReference("https://github.com/"+r.name,r.name)+' · '+esc(r.status)+' '+exclusionButton("repository",r.name,{inherited:r.status==="Ignored"})+'</p>').join("")+'</details>';
}
const sourceTitles = {email:"Workspace account",slack:"Workspace channels",github:"Repository issues and pull requests"};
function sourceRow([key,schema]) {
  const google = key==="email", name = google?"Google":schema.label||titleCase(key);
  const another = google && state.connections.some(c=>["google","workspace_connector"].includes(c.auth_method));
  return entry(google?"google":key,sourceTitles[key]||name,"",
    button(another?"Add account":"Connect","connect","add","secondary",'data-kind="'+esc(key)+'" aria-label="'+esc(another?"Add "+name+" account":"Connect "+name)+'"'));
}
function chatRow(provider,name,local) {
  const active = local.chats?.[provider], attrs = 'data-kind="'+provider+'"';
  return entry("activity",name,active?"Syncing local work sessions"+(active.folder?" and chat exports":""):"Local desktop chats",
    (active?logLink("desktop:"+provider):"")+button(active?"Configure":"Connect "+name,"chat-settings",null,"secondary",attrs)+(active?button("Disconnect","chat-disconnect",null,"quiet",attrs):""));
}
function computerRow(local) {
  return entry("activity","This Mac",[local.folders.length+" watched folders",local.foreground?"Active app sampling on":""].filter(Boolean).join(" · "),
    logLink("desktop:mac")+button("Choose activity","suggestion-config",null,"secondary"));
}
const workViews=[["assigned","Assigned issues"],["issues","My open issues"],["pulls","My open pull requests"],["reviews","Requested reviews"]];
async function browseGitHub(connection,view="assigned",page=1) {
  showDialog("github-work",connection.label,selectField("github-view","Open work",workViews,view)+
    '<div id="github-results" aria-live="polite">Loading…</div>',{connection,view,page});
  const ctx=dialogState;
  try {
    const data=await request("/api/action",{op:"github_browse",id:connection.id,view,page});
    if (!authOpen(ctx)) return;
    $("#github-results").innerHTML=(githubItems(connection,data.items)||'<p>No open items in this view.</p>')+githubPager(data,page);
  } catch(e) {
    if (authOpen(ctx)) {$("#github-results").innerHTML=pageButton("Retry",page);showError(e.message);}
  }
}
const pageButton=(label,page)=>button(label,"github-page",null,"secondary",'data-page="'+page+'"');
function githubItems(connection,items) {
  const monitored=new Set(connection.repositories.filter(r=>r.status!=="Ignored").map(r=>r.name.toLowerCase()));
  return items.map(item=>'<div class="github-item"><div>'+sourceReference(item.url,item.title)+
    '<small>'+esc(item.repo+"#"+item.number)+'</small></div>'+
    (monitored.has(item.repo.toLowerCase())?button("Review for work","github-review",null,"quiet",'data-repo="'+esc(item.repo)+'" data-number="'+esc(item.number)+'"'):"")+'</div>').join("");
}
function githubPager(data,page) {
  if (page<=1 && !data.more && !(data.total>1000)) return "";
  return '<div class="github-pages">'+(page>1?pageButton("Previous",page-1):"")+
    '<span>Page '+page+' of '+Math.max(1,Math.ceil(Math.min(data.total,1000)/25))+'</span>'+
    (data.more?pageButton("Next",page+1):"")+
    (data.total>1000?'<small>GitHub search returns the first 1,000 matches.</small>':"")+'</div>';
}
const signInNames = {github:"GitHub",slack:"Slack",email:"Google"};
const authRequest = (op,fields) => request("/api/action",{op,...fields});
const mailPresets = {Yahoo:["imap.mail.yahoo.com","smtp.mail.yahoo.com","465"],iCloud:["imap.mail.me.com","smtp.mail.me.com","587"]};
function manualConnection(kind,connection) {
  const schema=schemas[kind];
  const preset=kind==="email" && !connection
    ? selectField("mailPreset","Mail provider",[["","Custom settings"],...Object.keys(mailPresets).map(k=>[k,k])],"") : "";
  const config=schema.fields.map(f=>input("cfg."+f.key,f.label,{required:!!f.required,readonly:!!connection,value:connection?.config?.[f.key]??f.default,placeholder:f.placeholder})).join("");
  const fields=input("label","Account label",{value:connection?.label,required:true,placeholder:"A name you will recognize"})+
    preset+config+input("secret",schema.secret_label||"Access token",{type:"password",required:!connection,help:connection?"Leave empty to keep the saved credential.":"Stored in your macOS Keychain."});
  openForm("connect",(connection?"Configure ":"Connect ")+schema.label,fields,connection?"Save connection":"Connect account",{id:connection?.id,kind},schema.help);
}
const authOpen = ctx => $("#dialog").open && dialogState===ctx;
function cancelSignIn(ctx) {
  if (ctx?.type!=="signin") return;
  clearTimeout(ctx.timer);
  if (ctx.flow) {
    void authRequest("auth_cancel",{flow:ctx.flow}).catch(()=>{});
    ctx.flow=null;
  }
}
function authButton(label,disabled=false) {
  const submit=$("#auth-submit");
  submit.textContent=label;
  submit.disabled=disabled;
}
function signInFailed(ctx,message) {
  ctx.stage="retry";
  $("#auth-step").replaceChildren();
  authButton("Try again");
  showError(message);
}
function credentialFields(ctx) {
  ctx.stage="slack_token";
  $("#auth-step").innerHTML=input("secret","Slack user access token",{type:"password",placeholder:"xoxp-… or xoxe.xoxp-…"})+
    input("refresh_token","Slack refresh token",{type:"password",placeholder:"xoxe-…",help:"For automatic renewal. You can also connect with this token alone."})+
    '<div id="slack-issuer" hidden>'+input("client_id","Issuing Slack app’s client ID",{placeholder:"123456789.987654321",help:ctx.registration.configured?"Leave blank to use the configured Slack app.":"In the issuing Slack app, open Basic Information → App Credentials."})+
    input("client_secret","Client secret",{type:"password",help:"Required for server-issued tokens. Leave blank for desktop PKCE tokens."})+'</div>'+
    (ctx.registration.configured?button("Use Slack browser sign-in","browser-signin",null,"quiet"):"");
  authButton("Connect workspace");
}
const signInIntros={email:"Choose your Google account in your browser and grant access to the services you want to use.",slack:"Connect your Slack workspace.",github:"Connect your GitHub CLI account to discover issues and pull requests across your accessible repositories."};
function showSignIn(kind,connection) {
  const manual=connection?.auth_method==="gh_account" || kind==="slack" || kind==="email"?"":
    button(connection?"Edit connection details":"Enter a token manually","manual",null,"quiet");
  showDialog("signin",(connection?"Reconnect ":"Connect ")+(kind==="email"?"Google":schemas[kind].label),
    '<form id="auth-form"><p class="auth-intro">'+esc(signInIntros[kind])+'</p><div id="auth-step" aria-live="polite"></div></form>',
    {kind,connection,stage:"loading"},'<div class="dialog-footer auth-footer">'+manual+'<button form="auth-form" type="submit" class="btn primary" id="auth-submit" disabled>Checking setup…</button></div>');
}
async function openSignIn(kind,connection) {
  showSignIn(kind,connection);
  const ctx=dialogState;
  try {
    const info=kind==="slack"?await authRequest("auth_info",{kind}):{};
    if (!authOpen(ctx)) return;
    ctx.stage="start";
    ctx.registration=info;
    if (kind==="slack") { credentialFields(ctx); return; }
    authButton("Continue with "+signInNames[kind]);
    if (kind==="email") await submitSignIn($("#auth-form"));
  } catch(e) {
    if (authOpen(ctx)) signInFailed(ctx,e.message);
  }
}
async function checkSignIn(ctx) {
  if (!authOpen(ctx)) return;
  try {
    const result=await authRequest("auth_status",{flow:ctx.flow});
    if (!authOpen(ctx)) return;
    $("#form-error").hidden=true;
    if (result.phase==="error") { signInFailed(ctx,result.message||"Sign-in failed."); return; }
    if (result.phase==="ready") { await finishSignIn(ctx,result.account); return; }
    showSignInStep(ctx,result);
  } catch(e) {
    if (!authOpen(ctx)) return;
    if (e.status>=400 && e.status<500 && e.status!==429) { signInFailed(ctx,e.message); return; }
    showError(e.message+" Checking again…");
  }
  ctx.timer=setTimeout(()=>void checkSignIn(ctx),1500);
}
function finishSignIn(ctx,account) {
  const payload={op:"auth_finish",flow:ctx.flow};
  if (ctx.kind==="slack") return mutate(payload,"Slack workspace connected.");
  if (ctx.kind==="github") return mutate(payload,"Connected GitHub as @"+account+".");
  return mutate({...payload,value:account},"Connected "+account+".");
}
function showSignInStep(ctx,result) {
  const instructions=ctx.kind==="slack" && result.url
    ?"In your browser, check the workspace and select Allow. If Slack requires admin approval, request it from your workspace admin, then retry. Return here after approval."
    :result.message||"Waiting for sign-in. Return here after authorizing access.";
  setIfChanged($("#auth-step"),'<p>'+esc(instructions)+'</p>'+
    (result.code?'<p>Device code <strong class="device-code">'+esc(result.code)+'</strong></p>':"")+
    sourceReference(result.url,"Open "+signInNames[ctx.kind]+" in browser"));
}
function slackCredentials(fields) {
  const token=fields.refresh_token, renewal=token?.trim()?{refresh_token:token,client_id:fields.client_id?.trim(),client_secret:fields.client_secret}:{};
  return {method:"slack_token",secret:fields.secret,...renewal};
}
async function submitSignIn(form) {
  const ctx=dialogState;
  if ($("#auth-submit").disabled) return;
  if (ctx.stage==="retry") { restartSignIn(ctx); return; }
  const fields=Object.fromEntries(new FormData(form)); // Before the controls are off: a disabled field has no value here.
  const previous=$("#auth-submit").textContent;
  authButton("Starting sign-in…",true);
  const controls=[...form.querySelectorAll("input,textarea,select,button")];
  controls.forEach(el=>el.disabled=true);
  $("#form-error").hidden=true;
  try {
    const result=await authRequest("auth_start",{kind:ctx.kind,id:ctx.connection?.id,...(ctx.stage==="slack_token"?slackCredentials(fields):{})});
    if (!authOpen(ctx)) {void authRequest("auth_cancel",{flow:result.flow}).catch(()=>{});return;}
    ctx.flow=result.flow;ctx.stage="waiting";$("#auth-step").replaceChildren();
    authButton("Waiting for sign-in…",true);
    await checkSignIn(ctx);
  } catch(e) {
    if (!authOpen(ctx)) return;
    controls.forEach(el=>el.disabled=false);
    authButton(ctx.stage==="start"?"Continue with "+signInNames[ctx.kind]:previous);
    showError(e.message);
  }
}
function restartSignIn(ctx) { cancelSignIn(ctx);void openSignIn(ctx.kind,ctx.connection); }
