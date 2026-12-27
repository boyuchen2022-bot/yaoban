'use strict';
const $=s=>document.querySelector(s);
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths={
  home:'M3 10 12 3l9 7v10H3zM9 20v-7h6v7', box:'M3 7h18v13H3zM8 7V4h8v3M9 13h6m-3-3v6',
  chart:'M3 20h18M6 16v-5m6 5V4m6 12V8',person:'M15.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0ZM4 21c0-10 16-10 16 0',
  date:'M3 6h18v15H3zM7 3v5m10-5v5M3 11h18M7 15h2m4 0h4',arrow:'M5 12h14m-5-5 5 5-5 5',left:'m15 6-6 6 6 6',right:'m9 6 6 6-6 6', down:'m6 9 6 6 6-6',
  plus:'M5 12h14M12 5v14', check:'m4 13 5 5L20 6', close:'M6 6l12 12M6 18 18 6',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2',
  bell:'M4 17h16l-2-3V9a6 6 0 0 0-12 0v5zM10 20q2 3 4 0M12 2v1',
  smile:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM8 14q4 5 8 0m-7-4V9m6 1V9',
  ai:'M10 3Q9 11 2 12q7 1 8 9 1-8 8-9-7-1-8-9ZM19 2v6m-3-3h6m-3 11v5m-2.5-2.5h5',
  file:'M14 2H5v20h14V7zM14 2v6h5M9 13h6m-6 4h4',send:'M3 10 21 3l-7 18-3-8zM11 13 21 3',
  clip:'m20 12-8 8a6 6 0 0 1-8-8l9-9a4 4 0 0 1 6 6l-9 9a2 2 0 0 1-3-3l8-8',
  more:'M4 12h.5M12 12h.5M20 12h.5',edit:'m4 15-1 6 6-1L21 8l-5-5zM13 6l5 5',
  shield:'M12 2 3 6v5c0 5 4 9 9 11q9-5 9-11V6zM8 12l3 3 5-6',
  folder:'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v11H3zM3 10h18',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6'
};
const ico=k=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
const ui={user:null,data:null,token:sessionStorage.getItem('yb.token')||'',offline:false,profile:null,day:null,view:'today',period:'week',filter:'all',search:'',ver:0};
const navs={today:['今日计划','home'],meds:['家庭药箱','box'],stats:['服用统计','chart'],backup:['备份与设置','folder']};
const groups={admin:'管理员',member:'家庭成员',viewer:'只读用户'};
const field=(map,chosen)=>Object.entries(map).map(([k,v])=>`<option value="${esc(k)}" ${k===String(chosen)?'selected':''}>${esc(v)}</option>`).join('');
const dayAt=(day,delta=0)=>new Date(Date.parse(day+'T12:00:00Z')+86400000*delta).toISOString().slice(0,10);
const dayName=day=>new Date(day+'T12:00:00Z').toLocaleDateString('zh-CN',{month:'long',day:'numeric',weekday:'long',timeZone:'Asia/Shanghai'});
const eDate=s=>s.slice(5).replace('-','/');
const curr=()=>ui.data.profiles.find(p=>p.id===ui.data.profile_id);
const alerts=()=>ui.data.medicines.filter(m=>m.low||m.expiry_status!=='normal');
const medImg=m=>`<img alt="" class="drug" src="/static/${m.kind==='补剂'?'bottle':m.kind==='处方药'?'tablet':'pill'}.svg">`;
const empty=t=>`<div class="empty">${ico('box')}<p>${esc(t)}</p></div>`;
const remaining=m=>m.days_left==null?'仅库存':`约 ${m.days_left} 天`;
const roll=s=>`<div class="ring" style="--pct:${s.total?Math.round(100*s.taken/s.total):0}%"><div><b>${s.total?Math.round(s.rate)+'%':'—'}</b><small>完成率</small></div></div>`;
let timer;
function say(text,bad=false){
  const n=$('dialog[open] .error')||$('#toast');
  n.textContent=text;
  n.hidden=false;
  n.classList.toggle('bad',bad);
  if(n.id==='toast'){clearTimeout(timer);timer=setTimeout(()=>n.hidden=true,3500)}
}
async function busy(btn,fn){
  if(btn?.disabled)return;
  if(btn)btn.disabled=true;
  try{await fn()}catch(e){say(e.message,true)}finally{if(btn)btn.disabled=false}
}
async function api(path,method='GET',body){
  let r;
  const h={}, token=ui.token;
  if(token)h.Authorization='Bearer '+token;
  if(body&&!(body instanceof FormData)){h['Content-Type']='application/json';body=JSON.stringify(body)}
  try{r=await fetch('/api'+path,{method,body,headers:h,cache:'no-store'})}
  catch{throw Object.assign(new Error('无法连接到服务器，请检查网络'),{network:true})}
  if(token!==ui.token)throw Error('已切换登录状态');
  const data=await r.json().catch(()=>({}));
  if(!r.ok){
    if(r.status===401&&token){clearSession();busy(null,load)}
    throw Error(typeof data.detail==='string'?data.detail:'请求失败，请检查输入');
  }
  return data;
}
function clearSession(){
  ui.ver++;
  sessionStorage.removeItem('yb.token');
  sessionStorage.removeItem('yb.user');
  for(const k of Object.keys(localStorage))if(k.startsWith('yb.cache.'))localStorage.removeItem(k);
  for(const q of ['#dialog','#chat']){$(q).close();$(q).replaceChildren()}
  Object.assign(ui,{user:null,token:'',data:null,profile:null,day:null,filter:'all',search:'',view:'today'});
  $('#content').replaceChildren();$('#toolbar').replaceChildren();$('#userbox').replaceChildren();
}
function cacheKey(){return 'yb.cache.'+(ui.user?.id||'sample')+'.'+ui.token.slice(-8)}
function cached(){try{return JSON.parse(localStorage.getItem(cacheKey())||'{}')}catch{return {}}}
function remember(d){
  if(ui.user&&localStorage.getItem('yb.allow.'+ui.user.id)!=='yes')return;
  const items=cached();
  items[d.profile_id]={saved:new Date().toLocaleString('zh-CN'),data:d};
  for(const id of Object.keys(items))if(!d.profiles.some(p=>String(p.id)===id))delete items[id];
  try{localStorage.setItem(cacheKey(),JSON.stringify(items))}catch{say('本机空间不足，无法保存离线记录',true)}
}
async function load(){
  const id=++ui.ver;
  const qs=new URLSearchParams();
  if(ui.profile)qs.set('profile_id',ui.profile);
  if(ui.day)qs.set('date',ui.day);
  try{
    const d=await api((ui.user?'/state':'/showcase')+'?'+qs);
    if(id!==ui.ver)return;
    ui.offline=false;
    ui.data=d;ui.profile=d.profile_id;
    if(d.date===d.today)remember(d);
  }catch(e){
    if(id!==ui.ver)return;
    if(!e.network)throw e;
    const items=cached(),item=ui.profile?items[ui.profile]:Object.values(items)[0];
    if(!item){if(!ui.data)$('#content').innerHTML=empty('没有可用的离线副本，请联网后重试');throw e}
    ui.offline=true;ui.data=item.data;ui.profile=ui.data.profile_id;ui.day=null;
    $('#offline').textContent='离线只读 · 上次同步 '+item.saved;
  }
  render();
}
function render(){
  const d=ui.data;
  $('#offline').hidden=!ui.offline;
  $('#demo').textContent=ui.user?'':'当前为虚构样例，登录后管理自己的记录。';
  $('#nav').innerHTML=Object.entries(navs).map(([k,[name,icon]])=>`<button data-page="${k}" class="${ui.view===k?'active':''}">${ico(icon)}${name}</button>`).join('');
  $('#userbox').innerHTML=`<button id="ask">${ico('ai')}<span>记录助手</span></button>`+(ui.user?`<button id="account"><i>${esc(ui.user.username[0])}</i><span>${esc(ui.user.username)}</span>${ico('down')}</button>`:'<button id="login" class="solid">登录 / 注册</button>');
  $('#toolbar').innerHTML=`<div class="switch">${d.profiles.map(p=>`<button data-profile="${p.id}" class="${p.id===d.profile_id?'chosen':''}">${ico('person')}${esc(p.name)}</button>`).join('')}<button id="addPerson" title="添加家庭成员" aria-label="添加家庭成员">${ico('plus')}</button></div><button id="add" class="solid">${ico('plus')}添加药品</button>`;
  $('#content').innerHTML=({today:home,meds:cabinet,stats:statistics,backup:settings})[ui.view]();
  if(ui.view==='meds')showMeds();
  document.title=navs[ui.view][0]+' · 药伴';
}
function goto(view){ui.view=view;ui.filter='all';ui.search='';render();window.scrollTo(0,0)}
function home(){
  const d=ui.data,done=d.schedule.filter(s=>s.taken).length,total=d.schedule.length;
  const relative=d.date===d.today, rate=total?Math.round(100*done/total):0;
  const head=relative?'今日服用计划':eDate(d.date)+' 服用计划';
  const picks=alerts().sort((a,b)=>(b.expiry_status==='expired')-(a.expiry_status==='expired'));
  return `<div class="layout"><div class="left">
    <section class="hero">
      <div class="hero-copy"><div class="hero-day">${ico('date')}${dayName(d.date)}<span>${ui.user?esc(curr().name):'演示档案'}</span></div>
      <h1>${head}</h1><p>${total?`已记录 <b>${done}</b> / ${total} 次 <em>·</em> ${done===total?'全部完成':`还有 ${total-done} 次未记录`}`:'当天还没有安排'}</p>
      <div class="progress"><div><i style="width:${rate}%"></i></div><b>${rate}%</b></div></div>
      <img src="/static/hero.svg" alt=""></section>
    <article class="card checklist"><div class="title"><h2>服用清单</h2><div class="dates"><button id="prev" aria-label="前一天">${ico('left')}</button>
    <button id="today">${relative?'今天':'回今天'}</button><button id="next" aria-label="后一天">${ico('right')}</button>
    <label>${ico('date')}<input id="date" aria-label="指定日期" type="date" value="${d.date}"></label></div></div>
    ${d.schedule.map((m,i)=>`<div class="dose ${m.taken?'done':''}">
    <time>${m.time}</time><span class="rail"><i></i></span>${medImg(m)}<div class="drugcopy"><b>${esc(m.name)}</b><small>${esc(m.kind)} <em>·</em> 每次 ${m.dose} ${esc(m.unit)}</small></div>
    <button class="take" data-take="${i}" ${ui.offline||d.date>d.today||ui.user?.role==='viewer'?'disabled':''} title="${m.taken?'撤销打卡':'记录已服'}">${ico(m.taken?'check':'plus')}${m.taken?'已服用':d.date>d.today?'未到日期':'记录已服'}</button></div>`).join('')||empty('暂无安排，可添加药品或切换日期')}</article></div>
    <div class="right"><article class="card alerts"><div class="title"><h2>${ico('bell')}药箱提醒 <small>${picks.length}</small></h2><button data-page="meds" class="link">查看药箱 ${ico('right')}</button></div>
    ${picks.map(m=>`<button data-med="${m.id}" class="alert">${medImg(m)}<span><b>${esc(m.name)}</b><small>${m.expiry_status==='expired'?'有效期至 '+m.expiry:m.low?`剩 ${m.stock} ${esc(m.unit)} · ${remaining(m)}`:m.expiry+' 到期'}</small></span>${tag(m)}</button>`).join('')||empty('目前没有补货或效期提醒')}</article>
    <article class="card summary"><div class="title"><h2>近 7 天记录</h2><button data-page="stats" class="link">统计详情 ${ico('right')}</button></div>
    <div class="weekly">${roll(d.week)}<div><p><i></i>已记录<b>${d.week.taken} 次</b></p><p><i></i>未记录<b>${d.week.missed} 次</b></p></div></div>${bars(d.week)}</article>
    <button class="helper" id="askCard"><span>${ico('ai')}</span><div><b>药伴记录助手</b><small>查库存、整理清单或导入附件</small></div>${ico('arrow')}</button></div></div>`;
}
function tag(m){
  const [c,t]=m.expiry_status==='expired'?['red','已过期']:m.low?['orange','需补货']:m.expiry_status==='soon'?['orange','临近到期']:['green','库存正常'];
  return `<span class="tag ${c}">${t}</span>`;
}
function bars(s){
  return `<div class="bars">${s.days.map((v,i)=>`<div title="${v.date} · 已记录 ${v.taken}/${v.total}" aria-label="${v.date} 已记录 ${v.taken} 共 ${v.total} 次">
    <div><span style="height:${v.total?100*v.taken/v.total:0}%"></span></div><small>${s.days.length===7?(i===6?'今天':eDate(v.date)):i%5===0?eDate(v.date):''}</small></div>`).join('')}</div>`;
}
function cabinet(){
  return `<article class="card"><div class="title"><h2>我的药箱 <small>${ui.data.medicines.length}</small></h2><label class="search">${ico('search')}<input id="search" type="search" value="${esc(ui.search)}" placeholder="搜索药品"></label></div>
  <div class="filters">${Object.entries({all:'全部',low:'需补货',soon:'临近到期',expired:'已过期'}).map(([k,v])=>`<button data-filter="${k}" class="${ui.filter===k?'chosen':''}">${v}</button>`).join('')}</div><div id="medGrid"></div></article>`;
}
function showMeds(){
  const items=ui.data.medicines.filter(m=>m.name.toLowerCase().includes(ui.search.toLowerCase())&&(ui.filter==='all'||(ui.filter==='low'?m.low:m.expiry_status===ui.filter)));
  $('#medGrid').innerHTML=items.map(m=>`<article class="meditem"><div class="row">${medImg(m)}<div class="drugcopy"><b>${esc(m.name)}</b><small>${m.kind}</small></div>${tag(m)}</div>
  <dl><dt>现有库存</dt><dd>${m.stock} ${esc(m.unit)} · ${remaining(m)}</dd><dt>每次用量</dt><dd>${m.times.length?m.dose+' '+esc(m.unit):'未设计划'}</dd><dt>服用时间</dt><dd>${m.times.length?(m.interval===1?'每天':'每 '+m.interval+' 天')+' '+m.times.join(' / '):'—'}</dd>
  <dt>有效期至</dt><dd class="${m.expiry_status}">${m.expiry}</dd></dl>
  <div class="row"><button data-med="${m.id}" class="outline">${ico('edit')}详情与编辑</button><button data-stock="${m.id}" class="light">${ico('plus')}补货</button></div></article>`).join('')||empty('没有符合条件的药品');
}
function statistics(){
  const s=ui.data[ui.period];
  return `<article class="card stats"><div class="title"><h2>服用记录统计</h2><div class="filters"><button data-period="week" class="${ui.period==='week'?'chosen':''}">近 7 天</button><button data-period="month" class="${ui.period==='month'?'chosen':''}">近 30 天</button></div></div>
  <div class="numbers">${Object.entries({'已到计划':s.total+' 次','已记录':s.taken+' 次','漏服 / 未记录':s.missed+' 次','记录依从率':s.total?s.rate+'%':'暂无数据'}).map(([k,v])=>`<div>${k}<b>${v}</b></div>`).join('')}</div>
  <h3>每日完成比例</h3>${bars(s)}<p class="muted">截至当前时间，统计已到时点或已打卡的计划。未记录不代表实际漏服。</p>
  ${s.days.slice().reverse().map(v=>`<div class="statline"><b>${v.date}</b><span>已记录 ${v.taken} / ${v.total}</span><span>未记录 ${v.missed}</span><button data-day="${v.date}" class="link">清单 ${ico('right')}</button></div>`).join('')}</article>`;
}
function settings(){
  const options=[['family','person','家庭档案','管理家庭成员、切换或重命名档案'],['save','file','导出 JSON','备份自己的全部档案、计划、库存和打卡记录'],['restore','folder','导入备份','校验后覆盖当前账号的家庭药箱'],['local','shield','离线查看','管理这台设备的只读副本和安装方式']];
  if(ui.user?.role==='admin')options.push(['members','shield','账号权限','分配管理员、家庭成员或只读角色']);
  return `<article class="card"><div class="title"><h2>备份与设置</h2></div>${options.map(([id,ic,t,d])=>`<button class="setting" id="${id}">${ico(ic)}<span><b>${t}</b><small>${d}</small></span>${ico('right')}</button>`).join('')}<input type="file" id="restoreFile" accept=".json" hidden></article>`;
}
async function member(fn,write=true){
  if(ui.offline)throw Error('当前处于离线只读模式');
  if(!ui.user){login();return}
  if(write&&ui.user.role==='viewer')throw Error('当前为只读账号');
  return fn();
}
async function moveDay(day){
  if(ui.offline)throw Error('离线仅可查看已保存的当日计划');
  const orig=ui.day;
  ui.day=day;
  ui.view='today';
  try{await load()}catch(e){ui.day=orig;throw e}
}
async function profile(id){
  const before=ui.profile;
  ui.profile=id;
  ui.day=null;
  ui.search='';ui.filter='all';
  try{await load()}catch(e){ui.profile=before;throw e}
}
async function clicked(b){
  const {page,period,day,take,med,stock,filter}=b.dataset;
  if(!ui.data)return;
  if(page)return goto(page);
  if(b.dataset.profile)return profile(Number(b.dataset.profile));
  if(period){ui.period=period;render();return}
  if(day)return moveDay(day);
  if(filter){ui.filter=filter;render();return}
  if(take!==undefined){
    const m=ui.data.schedule[Number(take)];
    return member(async()=>{
      const date=ui.data.date;
      await api('/checkins','POST',{date,medicine_id:m.medicine_id,time:m.time,taken:!m.taken});
      await load();
      say(m.taken?'已撤销打卡，库存已恢复':'记录成功，已更新库存');
    });
  }
  const item=ui.data.medicines.find(x=>x.id===Number(med||stock));
  if(med)return editMed(item);
  if(stock)return member(()=>restock(item));
  switch(b.id){
    case 'account':return account();
    case 'login':return login();
    case 'ask':case 'askCard':return member(openChat,false);
    case 'prev':return moveDay(dayAt(ui.data.date,-1));
    case 'next':return moveDay(dayAt(ui.data.date,1));
    case 'today':return moveDay(null);
    case 'add':return member(()=>editMed());
    case 'addPerson':return member(()=>editProfile());
    case 'family':return family();
    case 'members':return member(admin);
    case 'save':return member(exportAll,false);
    case 'restore':return member(()=>$('#restoreFile').click());
    case 'local':return localCopy();
  }
}
document.addEventListener('click',e=>{
  const b=e.target.closest('button');
  if(b&&!b.closest('dialog'))busy(b,()=>clicked(b));
});
document.addEventListener('input',e=>{if(e.target.id==='search'){ui.search=e.target.value;showMeds()}});
document.addEventListener('change',e=>{
  if(e.target.id==='date'&&e.target.value)busy(null,()=>moveDay(e.target.value));
  if(e.target.id==='restoreFile'&&e.target.files[0])busy(null,()=>restore(e.target.files[0]));
});
async function start(){
  if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>say('离线功能未启用',true));
  if(ui.token){
    try{ui.user=await api('/auth/me');sessionStorage.setItem('yb.user',JSON.stringify(ui.user))}
    catch(e){if(e.network)ui.user=JSON.parse(sessionStorage.getItem('yb.user')||'null');else clearSession()}
  }
  await load();
}
window.addEventListener('online',()=>busy(null,load));
window.addEventListener('offline',()=>{ui.offline=true;$('#offline').hidden=false;$('#offline').textContent='网络已断开，当前显示上次读取的记录。';if(ui.data)render()});
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!$('dialog[open]'))busy(null,load)});
setInterval(()=>{if(!ui.offline&&!document.hidden&&!$('dialog[open]')&&ui.view==='today')busy(null,load)},60000);
busy(null,start);
