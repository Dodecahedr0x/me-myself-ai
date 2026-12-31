"use strict";

// Projects, their order, and what is ignored.

function projectSelect(id, value) {
  const names = [...new Set([...state.projects.map(p=>p.name),...state.tasks.map(t=>t.project),...(state.activity_meta?.projects||[]),value].filter(Boolean))].sort();
  return '<select aria-label="Filter by project" id="'+id+'">'+selectOptions([["","All projects"],...names.map(n=>[n,n])],value)+'</select>';
}
function instanceSelect() {
  const inst=state.instances;
  if (!inst?.peers?.length) return "";
  const names=[...new Set([inst.name,...inst.peers.map(p=>p.name),...state.tasks.map(t=>t.owner)].filter(Boolean))];
  return '<select aria-label="Filter by instance" id="task-instance">'+selectOptions([["","All instances"],...names.map(n=>[n,n+(n===inst.name?" (here)":"")])],instanceFilter)+'</select>';
}
function includesProject(group,project) {
  if (!group || !project) return false;
  if (group.global) return true;
  for (let current=project;current;current=state.projects.find(p=>p.name===current.parent)) {
    if (current.name===group.name) return true;
  }
  return false;
}
function inProject(filter,name) {
  if (!filter || filter===name) return true;
  const group=state.projects.find(p=>p.name===filter);
  return !group?.global && includesProject(group,state.projects.find(p=>p.name===name));
}
const canExclude=(scope,value,project)=>!!value && (scope!=="project" || !!project && !project.global);
const repositoryKey=path=>path.startsWith("/")?path:path.toLowerCase();
function exclusionButton(scope,value,{inherited=false}={}) {
  const project=scope==="project"?state.projects.find(p=>p.name===value):null;
  if (!canExclude(scope,value,project)) return "";
  const list=state.ignorelist||{projects:[],repositories:[]};
  const direct=project?list.projects.includes(value):list.repositories.includes(repositoryKey(value));
  const control=(label,action)=>button(label,action,"ignore","quiet",
    'data-scope="'+scope+'" data-value="'+esc(value)+'" data-ignored="'+(!direct)+'" title="'+esc(label+" · "+value)+'"');
  if (direct) return control("Unignore "+scope,"set_exclusion");
  const parent=project && list.projects.find(name=>name!==value && inProject(name,value));
  if (parent) return control("Ignored via "+parent,"ignorelist");
  return inherited?control("Manage exclusions","ignorelist"):control("Ignore "+scope,"set_exclusion");
}
function taskExclusions(t) {
  return exclusionButton("project",t.project)+exclusionButton("repository",taskRepository(t));
}
function projectControls(p) {
  const top=projectOrder(), at=top.indexOf(p.name);
  const arrow=(step,way,title)=>'<button type="button" class="iconbtn" data-action="project-move" data-project="'+esc(p.name)+'" data-step="'+step+'" aria-label="Move '+esc(p.name)+' '+way+'" title="'+title+'">'+icon(way,15)+'</button>';
  const move=at<0?"":'<span class="project-move">'+(at>0?arrow(-1,"up","More important"):"")+(at<top.length-1?arrow(1,"down","Less important"):"")+'</span>';
  return move+button("Edit","project",null,"secondary",'data-project="'+esc(p.name)+'"')+exclusionButton("project",p.name);
}
function parentField(project) {
  if (project?.global) return "";
  const options=state.projects.filter(p=>!includesProject(project,p)).map(p=>[p.name,p.name]);
  const global=state.projects.find(p=>p.global);
  return selectField("parent","Parent project",options,project?.parent||global?.name);
}
// Top-level projects in the user's order, each followed by its children.
function listedProjects() {
  const order=projectOrder(), root=p=>{let at=p; for (let i=0;i<20&&at?.parent;i++) at=state.projects.find(x=>x.name===at.parent); return at?.name;};
  return state.projects.map((p,i)=>[p,i]).sort(([a,i],[b,j])=>order.indexOf(root(a))-order.indexOf(root(b))||i-j).map(([p])=>p);
}
function projectsPage() {
  return section("Projects",button("Manage ignore list","ignorelist","ignore"),'<p class="section-note">Projects higher up come first in the inbox and get agents first. Use the arrows to reorder.</p>'+listedProjects().map(p=>entry("projects",p.name,[p.global?"Workspace-wide":p.parent?"Under "+p.parent:null,...(p.repos||[])].filter(Boolean).join(" · ")||"No linked repositories",projectControls(p))).join("")||empty("No projects yet."));
}
// Project order decides which work comes first, ahead of any task's own tag. Child projects follow their parent.
function projectOrder() {
  const top=state.projects.filter(p=>!p.parent);
  const place=p=>Number.isInteger(p.rank)?p.rank:10000;
  return top.map((p,i)=>[p,i]).sort(([a,i],[b,j])=>place(a)-place(b)||i-j).map(([p])=>p.name);
}
async function moveProject(name,step) {
  const order=projectOrder(), at=order.indexOf(name), to=at+step;
  if (at<0 || to<0 || to>=order.length) return;
  [order[at],order[to]]=[order[to],order[at]];
  await mutate({op:"rank_projects",names:order},name+" moved "+(step<0?"up":"down")+".");
}
