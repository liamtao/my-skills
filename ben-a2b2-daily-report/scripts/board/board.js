"use strict";
const $ = s => document.querySelector(s);
const node = (tag,cls="",text="") => {
  const el=document.createElement(tag);
  el.className=cls;
  el.textContent=text;
  return el;
};
const labels={today:"今日工作",next:"明日重点"};
const other=g=>g==="today"?"next":"today";
let state, groups, cards, filter="", tab="pool", drag, timer;
let pending=0, queue=Promise.resolve(), failed=false, busy=false;
const inLane=(c,lane)=>c.lane===lane&&(lane!=="open"||!state.linear?.at||c.live);
const prepareOn=c=>c.live&&state.linear?.preparation?.[c.issues[0]];
const futurePoster=c=>!!prepareOn(c)&&prepareOn(c)>state.day;
const count=lane=>state.cards.filter(c=>inLane(c,lane)).length;
const both=id=>cards.get(id).state==="In Progress"||state.progress.includes(id);
const selected=id=>Object.keys(labels).filter(g=>groups[g].includes(id));
function toast(msg){
  clearTimeout(timer);
  $("#toast").textContent=msg;
  $("#toast").hidden=false;
  timer=setTimeout(()=>$("#toast").hidden=true,3500);
}
async function api(path,body){
  const res=await fetch(path,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),keepalive:true}:{});
  const data=await res.json();
  if(!res.ok) throw Error(data.error||"本地服务暂不可用");
  return data;
}
function status(){
  const s=$("#save");
  s.classList.toggle("error",failed);
  s.textContent=failed?"保存失败，请重新载入":pending?"正在保存…":busy?"正在确认…":state.confirmed?"已确认选题 · 点击查看回执":"已在本机保存";
  if(!state.revision&&!pending&&!failed) s.textContent=state.version?"已载入当日定稿顺序":"已载入系统推荐";
  $("#confirm").disabled=failed||busy||pending>0||!(groups.today.length+groups.next.length);
  $("#reset").disabled=busy||failed;
  $("#syncLinear").disabled=busy||failed||pending>0||!state.linear?.canRefresh;
  $("#confirm").textContent=state.confirmed?"查看回执":"确认选题 →";
}
function error(e){
  failed=true;
  $("#hint").textContent=e.message;
  if(state) status();
  else $("#save").textContent="读取失败，请重启工作台";
  toast(e.message);
}
function change(next,marked=state.progress){
  if(failed||busy) return;
  const progress=next.today.filter(id=>marked.includes(id));
  state.progress=progress;
  groups=next;
  state.confirmed=null;
  pending++;
  render();
  queue=queue.then(async()=>{
    if(failed)return;
    const r=await api("save",{revision:state.revision,snapshot:state.snapshot,groups:next,progress});
    state.revision=r.revision;
  }).catch(error).finally(()=>{pending--;status()});
}
function toggleProgress(id){
  if(failed||busy)return;
  const n=structuredClone(groups);
  if(state.progress.includes(id)){
    n.next=n.next.filter(k=>k!==id);
    change(n,state.progress.filter(k=>k!==id));
    toast("已取消进行中，仅保留今日工作");
  }else{
    if(!n.next.includes(id))n.next.push(id);
    change(n,[...state.progress,id]);
    toast("已设为进行中，并加入明日重点");
  }
  Array.from(document.querySelectorAll(".mark-progress")).find(el=>el.closest(".row").dataset.id===id)?.focus({preventScroll:true});
}
function toggle(c){
  const n=structuredClone(groups);
  if(selected(c.id).length){
    for(const g in labels)n[g]=n[g].filter(i=>i!==c.id);
  }else{
    if(c.conflicts.some(i=>selected(i).length)){
      toast("同一事项已选入，请先移除另一张卡片");
      return render();
    }
    const dest=both(c.id)||c.lane==="finding"?"today":"next";
    n[dest].push(c.id);
    if(both(c.id))n.next.push(c.id);
    toast(both(c.id)?"已加入今日工作和明日重点":"已加入"+labels[dest]);
  }
  change(n);
  if(selected(c.id).length) reveal(c.id,selected(c.id)[0]);
}
function reveal(id,g){
  const list=$('[data-group="'+g+'"] .list');
  const row=Array.from(list.children).find(r=>r.dataset.id===id);
  if(row&&$("#chosen").scrollHeight>$("#chosen").clientHeight)row.scrollIntoView({block:"nearest"});
}
function move(id,from,to,before=null,copy=false){
  if(to==="next"&&cards.get(id).lane==="finding")return toast("UI/UX 发现仅可放在今日工作");
  if(to!==from&&to&&groups[to].includes(id))return toast("目标组已有此任务");
  if(id===before||copy&&!both(id))return;
  const n=structuredClone(groups);
  if(!copy)n[from]=n[from].filter(i=>i!==id);
  if(to){
    const i=n[to].indexOf(before);
    n[to].splice(i<0?n[to].length:i,0,id);
  }
  if(JSON.stringify(n)!==JSON.stringify(groups)){
    change(n);
    if(to)reveal(id,to);
  }
}
function button(label,run,cls="",title=label){
  const b=node("button",cls,label);
  b.title=title;
  b.setAttribute("aria-label",title);
  b.onclick=run;
  return b;
}
function content(c,group){
  const box=node("div","content");
  const title=!group&&c.linearTitle?c.linearTitle:group==="next"&&c.action?c.action:c.title;
  box.append(node("div","title",title));
  const m=node("div","meta");
  const tag=(text,cls="")=>m.append(node("span","tag "+cls,text));
  function link(text,url){
    const a=node("a","",text);
    a.href=url;
    a.target="_blank";
    a.rel="noopener noreferrer";
    a.draggable=false;
    a.onclick=e=>e.stopPropagation();
    m.append(a);
  }
  for(const issue of c.issues)if(/^[A-Z][A-Z0-9]*-\d+$/.test(issue))link(issue,"https://linear.app/a2b2/issue/"+issue);
  for(const pr of c.prs)if(Number.isInteger(pr))link("#"+pr,"https://github.com/Equoragroup/a2b2/pull/"+pr);
  if(c.lane==="finding")tag("UX 发现","finding");
  else if(c.state==="In Progress"||group==="next"&&state.progress.includes(c.id))tag("进行中","progress");
  else if(!group)tag(c.state,c.lane==="pool"?"done":"");
  else if(c.ux&&group==="today")tag("UI/UX 改进");
  if(c.urgent)tag(c.urgent,"urgent");
  if(!group&&prepareOn(c))tag("开始准备 "+prepareOn(c),"due");
  if(!group&&c.due)tag("截止 "+c.due,"due");
  if(group&&state.linear?.at&&c.lane==="open"&&!c.live)tag("日报候选");
  if(c.carry){
    tag("上期明日重点","carry");
    m.lastChild.title=state.previous+" 日报 · 明日重点";
  }
  if(!group){
    if(state.progress.includes(c.id))tag("日报进行中","progress");
    if(c.lane==="pool"&&c.stamp)m.append(node("span","",c.stamp+" · 等待 "+c.days+" 天"));
    if(c.lane==="finding")m.append(node("span","",c.stamp));
    for(const g of selected(c.id))tag(g==="today"?"已选今日":"已选明日","included");
  }
  box.append(m);
  return box;
}
function sourceCard(c){
  const row=node("div","card"+(selected(c.id).length?" checked":""));
  const pick=node("label","pick");
  const input=node("input");
  input.type="checkbox";
  input.checked=!!selected(c.id).length;
  input.setAttribute("aria-label",c.title);
  input.onchange=()=>toggle(c);
  pick.append(input,content(c));
  row.append(pick);
  if(c.lane==="pool"){
    const more=button("…",()=>openActions(c,more),"more","更多操作 · "+c.title);
    more.setAttribute("aria-controls","poolActions");
    more.setAttribute("aria-expanded","false");
    row.append(more);
  }
  return row;
}
const menu=$("#poolActions"), dialog=$("#deleteDialog");
let targetCard, trigger;
function openActions(c,button){
  if(busy||failed)return;
  targetCard=c;
  trigger=button;
  menu.showPopover();
  const box=button.getBoundingClientRect();
  menu.style.left=Math.max(8,box.right-menu.offsetWidth)+"px";
  menu.style.top=(box.bottom+menu.offsetHeight+8<innerHeight?box.bottom+4:box.top-menu.offsetHeight-4)+"px";
  button.setAttribute("aria-expanded","true");
  $("#removePool").focus();
}
menu.ontoggle=()=>{
  if(!menu.matches(":popover-open"))trigger?.setAttribute("aria-expanded","false");
};
$("#pool").onscroll=()=>menu.hidePopover();
window.addEventListener("resize",()=>menu.hidePopover());
$("#removePool").onclick=()=>{
  menu.hidePopover();
  $("#deleteTask").textContent=[...targetCard.issues,targetCard.title].join(" · ");
  const inGroup=selected(targetCard.id).map(g=>labels[g]).join("、");
  $("#deleteInfo").textContent=(inGroup?"此任务也会从本次「"+inGroup+"」中移除。":"")+
    "以后不会再进入日报缓冲池，恢复系统推荐也不会找回。Linear 原票和历史定稿会保留。";
  dialog.showModal();
};
$("#cancelDelete").onclick=()=>dialog.close();
dialog.onclose=()=>trigger?.focus({preventScroll:true});
$("#deleteForever").onclick=async()=>{
  if(busy||failed)return;
  busy=true;
  $(".board").inert=true;
  dialog.close();
  status();
  try{
    await queue;
    if(failed)return;
    const result=await api("remove",{id:targetCard.id,confirmed:true,snapshot:state.snapshot,revision:state.revision});
    loadState(result);
    toast("已从日报缓冲池永久删除");
  }catch(e){error(e)}
  finally{busy=false;$(".board").inert=false;status()}
};
function reportCard(id,g){
  const c=cards.get(id);
  const row=node("div","row");
  row.dataset.id=id;
  row.draggable=true;
  row.tabIndex=0;
  row.title="拖动排序 · Alt + 上下键排序，左右键换组";
  row.addEventListener("dragstart",e=>{
    drag={id,g};
    e.dataTransfer.effectAllowed="move";
    e.dataTransfer.setData("text/plain","日报选题");
    row.classList.add("dragging");
  });
  row.ondragend=clearDrag;
  row.onkeydown=e=>{
    if(!e.altKey||!e.key.startsWith("Arrow"))return;
    e.preventDefault();
    const i=groups[g].indexOf(id);
    if(e.key==="ArrowUp"&&i>0)move(id,g,g,groups[g][i-1]);
    if(e.key==="ArrowDown")move(id,g,g,groups[g][i+2]);
    if(["ArrowRight","ArrowLeft"].includes(e.key))move(id,g,other(g));
    Array.from(document.querySelectorAll(".row")).find(r=>r.dataset.id===id)?.focus();
  };
  const info=content(c,g);
  if(g==="today"&&c.lane!=="finding"&&c.state!=="In Progress"){
    const active=state.progress.includes(id);
    const control=button(active?"进行中":"设为进行中",()=>toggleProgress(id),"mark-progress",
      active?"取消进行中，仅保留今日工作":"设为进行中并加入明日重点，仅影响本期日报");
    control.setAttribute("aria-pressed",String(active));
    info.lastChild.append(control);
  }
  const tools=node("div","tools");
  tools.append(button("×",()=>move(id,g,null),"remove","移除 "+c.title));
  if(c.lane!=="finding"&&!groups[other(g)].includes(id)){
    tools.append(button(g==="today"?"↓":"↑",()=>move(id,g,other(g)),"","移到"+labels[other(g)]));
    if(both(id))info.lastChild.append(button(g==="today"?"+ 同列明日":"+ 同列今日",()=>move(id,g,other(g),null,true),"extra"));
  }
  row.append(node("span","grip"),info,tools);
  return row;
}
function clearMarks(){
  document.querySelectorAll(".target,.before,.end").forEach(el=>el.classList.remove("target","before","end"));
}
function clearDrag(){
  drag=null;
  clearMarks();
  document.querySelector(".dragging")?.classList.remove("dragging");
}
function insertion(list,y){
  if(y<list.getBoundingClientRect().top)y=-Infinity;
  return Array.from(list.children).find(el=>el.dataset.id&&el.dataset.id!==drag.id&&y<el.getBoundingClientRect().top+el.offsetHeight/2);
}
$("#chosen").ondragover=e=>{
  if(!drag)return;
  const pane=e.currentTarget,rect=pane.getBoundingClientRect();
  if(e.clientY>rect.bottom-40)pane.scrollTop+=16;
  if(e.clientY<rect.top+40)pane.scrollTop-=16;
};
for(const section of document.querySelectorAll(".group")){
  const g=section.dataset.group,list=section.querySelector(".list");
  section.ondragover=e=>{
    if(!drag)return;
    e.preventDefault();
    clearMarks();
    section.classList.add("target");
    const target=insertion(list,e.clientY);
    if(target)target.classList.add("before");else list.classList.add("end");
  };
  section.ondrop=e=>{
    if(!drag)return;
    e.preventDefault();
    const {id,g:from}=drag,before=insertion(list,e.clientY)?.dataset.id;
    clearDrag();
    move(id,from,g,before);
  };
}
function renderSources(){
  const query=$("#query").value.trim().toLowerCase();
  function tabs(sel,options,value,run){
    $(sel).replaceChildren(...Object.entries(options).map(([v,label])=>{
      const b=button(label,()=>{run(v);renderSources()});
      b.setAttribute("aria-pressed",String(v===value));
      return b;
    }));
  }
  const later=state.cards.filter(c=>inLane(c,"open")&&futurePoster(c)).length;
  const filters={"":"当前","In Progress":"进行中",Todo:"待办",Backlog:"待排期"};
  if(later)filters.future="未到准备期 "+later;
  else if(filter==="future")filter="";
  tabs("#filters",filters,filter,v=>{filter=v;$("#open").scrollTop=0});
  tabs("#tabs",{pool:"待汇报 "+count("pool"),finding:"UI/UX 发现 "+count("finding")},tab,v=>tab=v);
  for(const lane of ["open",tab]){
    const el=lane==="open"?$("#open"):$("#pool");
    const choices=state.cards.filter(c=>inLane(c,lane)&&(lane!=="open"||
      (filter==="future"?futurePoster(c):!futurePoster(c)&&(!filter||filter===c.state)))&&
      [c.title,c.linearTitle,c.action,...c.issues,...c.prs.map(n=>"#"+n)].join(" ").toLowerCase().includes(query));
    if(lane==="open"){
      if(filter==="future")choices.sort((a,b)=>prepareOn(a).localeCompare(prepareOn(b)));
      $("#openCount").textContent=state.linear?.error&&!state.linear.at&&state.noDaily?"未知":choices.length;
    }
    el.replaceChildren(...choices.map(sourceCard));
    if(!choices.length)el.append(node("div","empty",query?"无匹配任务":"暂无候选"));
  }
}
function render(){
  renderSources();
  for(const g in labels){
    const area=$('[data-group="'+g+'"]');
    area.querySelector("b").textContent=groups[g].length;
    const list=area.querySelector(".list");
    list.replaceChildren(...groups[g].map(id=>reportCard(id,g)));
    if(!groups[g].length) list.append(node("div","empty","从候选勾选，或拖动右栏卡片到这里"));
  }
  $("#total").textContent=groups.today.length+groups.next.length;
  const ux=groups.today.filter(id=>cards.get(id).lane==="finding").length;
  const work=groups.today.length-ux;
  const warnings=[];
  if(work<3||work>5||ux<1||ux>2||work+ux<5)warnings.push("建议 3–5 项工作和 1–2 条发现，共至少 5 条");
  if(groups.next.length!==3)warnings.push("明日建议 3 项");
  if(JSON.stringify(groups)!==JSON.stringify(state.recommended))warnings.push("已偏离推荐，将以当前顺序为准");
  $("#hint").textContent=warnings.join(" · ")||(state.chat?"确认后回原对话生成中文草稿，不会定稿或发送邮件":"独立模式 · 确认后复制指令到日报对话");
  status();
}
function receipt(r){
  $("#result").textContent=r.accepted?"原对话已接收请求":"选题已保存在本机";
  $("#description").textContent=r.accepted?"请回到原对话查看中文草稿。此次确认仅用于选题。":"请复制以下指令并粘贴到日报对话。若对话已收到请求，无需重复提交。";
  $("#message").hidden=$("#copy").hidden=r.accepted;
  $("#copy").textContent="复制回传指令";
  $("#message").value=r.message;
  $("#receipt").showModal();
}
$("#dismiss").onclick=()=>$("#receipt").close();
$("#copy").onclick=async()=>{
  try{await navigator.clipboard.writeText($("#message").value);$("#copy").textContent="已复制"}
  catch{$("#message").select();$("#copy").textContent="请手动复制"}
};
$("#confirm").onclick=async()=>{
  if(state.confirmed)return receipt(state.confirmed);
  busy=true;
  $(".board").inert=true;
  status();
  try{
    const r=await api("confirm",{snapshot:state.snapshot,revision:state.revision,groups,progress:state.progress});
    state.revision=r.revision;
    state.confirmed=r.confirmed;
    receipt(r.confirmed);
  }catch(e){error(e)}
  finally{busy=false;$(".board").inert=false;status()}
};
$("#reset").onclick=()=>{if(confirm("用本次系统推荐替换选题和顺序，并清除手动进行中标记？"))change(structuredClone(state.recommended),[])};
$("#stop").onclick=async()=>{
  if(busy||!confirm("关闭本机服务？已保存的选择会保留。"))return;
  await queue;
  try{await api("stop",{});document.body.replaceChildren(node("h2","","服务已关闭，可关闭此页面。"))}catch(e){error(e)}
};
$("#query").oninput=()=>{if(state)renderSources()};
$("#syncLinear").onclick=async()=>{
  if(busy||pending||failed)return;
  busy=true;
  $(".board").inert=true;
  status();
  $("#save").textContent="正在读取 Linear…";
  $("#syncLinear").textContent="刷新中…";
  try{
    const data=await api("refresh-linear",{});
    loadState(data);
    if(!data.linear.error&&!data.changed)toast("Linear 待办已刷新");
  }catch(e){
    $("#linearInfo").textContent="刷新失败，已保留上次列表";
    $("#linearInfo").classList.add("warning");
  }finally{
    busy=false;
    $(".board").inert=false;
    $("#syncLinear").textContent="刷新 Linear";
    status();
  }
};
window.onbeforeunload=e=>{if(pending||busy){e.preventDefault();e.returnValue=true}};
function loadState(data){
  state=data;
  state.progress??=[];
  groups=data.groups;
  cards=new Map(data.cards.map(c=>[c.id,c]));
  $("#day").textContent=state.day;
  $("#version").textContent=state.version?"已定稿 "+state.version+" · 仅调整新草稿":"";
  const stamp=state.linear?.at;
  const problem=state.linear?.error;
  $("#linearInfo").classList.toggle("warning",!!problem);
  $("#linearInfo").textContent=(problem?problem+" · ":"")+(stamp?
    (problem?"上次成功 ":"Linear · 分配给我 · ")+stamp.slice(5,16).replace("T"," "):
    state.noDaily?"暂无完整数据":"当前仅显示日报快照");
  $("#poolCount").textContent=count("pool");
  $("#summary").textContent=(state.noDaily?"本期尚无日报候选":"日报快照 "+state.cutoff+"（新加坡）")+" · "+(state.chat?"已连接原对话":"独立模式")+
    (state.review.length?" · 待核实 "+state.review.join("、")+"（暂不选入）":"");
  $("#query").disabled=false;
  if(state.changed)toast("候选有更新，请复核保留的选择和当前分组");
  render();
}
api("state").then(loadState).catch(error);
