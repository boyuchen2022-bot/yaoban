'use strict';
function modal(title,html,ok,label='保存'){
  const dlg=$('#dialog');
  if(dlg.open)dlg.close();
  dlg.innerHTML=`<div class="title"><h2>${esc(title)}</h2><button class="icon" aria-label="关闭" id="close">${ico('close')}</button></div><form id="form"><div class="body">${html}</div><p class="error" hidden></p>
    ${ok?`<div class="modal-actions"><button class="outline" type="button" id="cancel">取消</button><button type="submit" class="solid">${esc(label)}</button></div>`:''}</form>`;
  $('#close').onclick=()=>dlg.close();
  if(ok)$('#cancel').onclick=()=>dlg.close();
  const form=$('#form');
  form.onsubmit=e=>{
    e.preventDefault();
    if(!ok)return;
    busy($('#form [type=submit]'),async()=>{
      const result=await ok(Object.fromEntries(new FormData(form)));
      if(result!==false&&form.isConnected)dlg.close();
    });
  };
  dlg.showModal();
}
async function saved(msg,id=ui.profile){
  $('#dialog').close();
  ui.profile=id;
  await load();say(msg);
}
function login(register=false){
  modal(register?'注册药伴账号':'登录药伴',`<p class="muted">个人档案与首页的虚构样例分开保存。请使用体验资料。</p>
    <label>用户名<input name="username" required minlength="3" maxlength="32" autocomplete="username" placeholder="3–32 个字符"></label>
    <label>密码<input type="password" name="password" required minlength="8" maxlength="128" autocomplete="${register?'new':'current'}-password" placeholder="至少 8 个字符"></label>
    <button class="link" type="button" id="swap">${register?'已有账号，去登录':'创建新账号'}</button>`,async f=>{
      const data=await api('/auth/'+(register?'register':'login'),'POST',f);
      clearSession();
      ui.user=data.user;ui.token=data.token;
      sessionStorage.setItem('yb.user',JSON.stringify(ui.user));
      sessionStorage.setItem('yb.token',ui.token);
      await load();
      say(register?'注册成功，已创建本人档案':'登录成功');
    },register?'注册并登录':'登录');
  $('#swap').onclick=()=>login(!register);
}
function account(){
  modal('个人账号',`<p>${esc(ui.user.username)} · ${groups[ui.user.role]}</p>
  <button type="button" id="quit" class="outline">退出登录并清除本机副本</button>`);
  $('#quit').onclick=()=>busy($('#quit'),async()=>{
    try{await api('/auth/logout','POST')}finally{clearSession();await load()}
  });
}
function editProfile(p){
  modal(p?'编辑档案':'添加家人',`<label>称呼<input name="name" required maxlength="24" value="${esc(p?.name)}" placeholder="如妈妈、爸爸"></label>
    ${p?'<button id="delete" type="button" class="danger">删除此档案</button>':''}`,async f=>{
    const r=await api('/profiles'+(p?'/'+p.id:''),p?'PATCH':'POST',f);
    ui.day=null;
    await saved('已保存档案',r.id);
  });
  if(p)$('#delete').onclick=()=>modal('删除家庭档案',`<p>确定删除「${esc(p.name)}」及其药品与记录？删除后无法撤销。</p>`,async()=>{
    await api('/profiles/'+p.id,'DELETE');
    localStorage.removeItem(cacheKey());
    await saved('档案已删除',null);
  },'确认删除');
}
function family(){
  modal('家庭档案',ui.data.profiles.map(p=>`<div class="row"><b>${esc(p.name)}</b><button type="button" data-switch="${p.id}" class="light">查看</button><button type="button" data-rename="${p.id}" class="outline">编辑</button></div>`).join('')+'<button type="button" class="solid" id="addFamily">添加家人</button>');
  $('#addFamily').onclick=()=>busy(null,()=>member(()=>editProfile()));
  $('#form').querySelectorAll('[data-rename]').forEach(b=>b.onclick=()=>busy(b,()=>member(()=>editProfile(ui.data.profiles.find(p=>p.id===Number(b.dataset.rename))))));
  $('#form').querySelectorAll('[data-switch]').forEach(b=>b.onclick=()=>busy(b,async()=>{await profile(Number(b.dataset.switch));$('#dialog').close();goto('today')}));
}
function editMed(m){
  const read=ui.offline||!ui.user||ui.user.role==='viewer';
  const kinds=['处方药','非处方药','补剂'];
  const number=(label,name,value,min=0,step='0.001',max=1000000)=>`<label>${label}<input type="number" name="${name}" min="${min}" max="${max}" step="${step}" value="${value}" required></label>`;
  const save=async f=>{
    const times=[...document.querySelectorAll('#slots input')].map(el=>el.value);
    for(const key of ['interval','stock','dose','threshold'])f[key]=Number(f[key]);
    if(times.length&&f.dose<=0)throw Error('安排了服用时间，请填写每次用量');
    if(new Set(times).size!==times.length)throw Error('服用时间重复了');
    f.times=times;
    if(!m)f.profile_id=ui.profile;
    else for(const key of Object.keys(f))if(JSON.stringify(m[key])===JSON.stringify(f[key]))delete f[key];
    if(m&&!Object.keys(f).length)return;
    await api('/medicines'+(m?'/'+m.id:''),m?'PATCH':'POST',f);
    ui.filter='all';ui.search='';
    await saved(m?'药品信息已更新':'药品已入库');
  };
  modal((m?(read?'药品详情':'编辑药品'):'添加药品')+' · '+curr().name,`
    <fieldset ${read?'disabled':''}>
    <div class="pair"><label>药品名称<input name="name" required maxlength="60" value="${esc(m?.name)}" placeholder="按包装填写"></label>
    <label>类型<select name="kind">${field(Object.fromEntries(kinds.map(k=>[k,k])),m?.kind)}</select></label></div>
    <div class="pair">${number('现有库存','stock',m?.stock??'')}<label>库存与用量单位<input name="unit" maxlength="12" required value="${esc(m?.unit)}" placeholder="片、粒、毫升等"></label></div>
    <div class="pair"><label>开始日期<input type="date" name="start" required value="${m?.start||ui.data.today}"></label><label>有效期至<input type="date" name="expiry" required value="${m?.expiry||''}"></label></div>
    <div class="pair">${number('每次用量','dose',m?.dose??0)}${number('服用间隔（天）','interval',m?.interval??1,1,1,365)}</div>
    <div class="row"><b>服用时间</b><button type="button" class="link" id="timeAdd">${ico('plus')}增加时间</button></div>
    <div id="slots"></div><p class="muted">按已有安排填写，留空只管理库存。补货提醒按平均每日用量估算。</p>
    ${number('剩余天数不高于此值时提醒补货','threshold',m?.threshold??7,0,1,3650)}
    ${m&&!read?'<button type="button" id="removeMed" class="danger">删除药品</button>':''}</fieldset>
    ${!ui.user?'<button type="button" class="solid" id="wantLogin">登录管理我的药箱</button>':''}`,read?null:save,m?'保存修改':'确认入库');
  function addTime(value){
    const chip=document.createElement('span');
    chip.innerHTML=`<input type="time" value="${value}" required><button aria-label="移除时间" type="button">${ico('close')}</button>`;
    chip.querySelector('button').onclick=()=>chip.remove();
    $('#slots').append(chip);
  }
  (m?.times||[]).forEach(addTime);
  $('#timeAdd').onclick=()=>addTime('');
  if($('#wantLogin'))$('#wantLogin').onclick=()=>login();
  if($('#removeMed'))$('#removeMed').onclick=()=>modal('删除药品',`<p>确认从「${esc(curr().name)}」的药箱中删除「${esc(m.name)}」？历史打卡会保留。</p>`,async()=>{
    await api('/medicines/'+m.id,'DELETE');
    await saved('药品已删除');
  },'确认删除');
}
function restock(m){
  modal('补货入库',`<p>${esc(m.name)} · 现有 ${m.stock} ${esc(m.unit)}</p>
    <label>本次增加（${esc(m.unit)}）<input required type="number" min="0.001" max="1000000" step="0.001" name="amount"></label>
    <p class="muted">仅合并有效期相同的库存。有效期不同的批次请单独添加。</p>`,async f=>{
    await api('/medicines/'+m.id+'/restock','POST',{amount:Number(f.amount)});
    await saved('已增加库存');
  },'确认补货');
}
async function admin(){
  const users=await api('/admin/users');
  modal('账号权限',`<p class="muted">管理员可分配角色，不能读取其他家庭的药箱。角色变更会使该账号的现有登录失效。</p>`+
    users.map(u=>`<div class="role"><b>${esc(u.username)}</b><select aria-label="${esc(u.username)} 的角色" ${u.id===ui.user.id?'disabled':''}>${field(groups,u.role)}</select><button class="light" type="button" data-uid="${u.id}" ${u.id===ui.user.id?'disabled':''}>保存</button></div>`).join(''));
  document.querySelectorAll('[data-uid]').forEach(b=>b.onclick=()=>busy(b,async()=>{
    await api('/admin/users/'+b.dataset.uid,'PATCH',{role:b.previousElementSibling.value});
    say('角色已保存');
  }));
}
async function exportAll(){
  const data=await api('/backup');
  const a=document.createElement('a');
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
  a.href=url;a.download='药伴备份-'+ui.data.today+'.json';a.click();
  setTimeout(()=>URL.revokeObjectURL(url),5000);
}
async function restore(file){
  $('#restoreFile').value='';
  if(file.size>4194304)throw Error('请选择不超过 4 MB 的备份文件');
  let data;
  try{data=JSON.parse(await file.text())}catch{throw Error('请选择正确的 JSON 备份文件')}
  if(data?.format!=='yaoban-v1'||![data.profiles,data.medicines,data.checkins].every(Array.isArray))throw Error('这不是药伴导出的完整备份');
  modal('恢复全部家庭档案',`<p>备份含 ${data.profiles.length} 份档案、${data.medicines.length} 条药品和 ${data.checkins.length} 条打卡。</p><p>恢复会覆盖当前账号的全部药箱和记录。建议先导出当前数据。</p>`,async()=>{
    const r=await api('/restore','POST',data);
    localStorage.removeItem(cacheKey());ui.day=null;
    await saved('备份已恢复',r.profile_id);
  },'确认覆盖');
}
function localCopy(){
  const allowed=ui.user&&localStorage.getItem('yb.allow.'+ui.user.id)==='yes';
  modal('安装与离线查看',`<p>在浏览器菜单选择「安装应用」或「添加到主屏幕」。请在首次联网时打开应用。</p>
    <p>开启后，本设备会保存当前登录期间访问过的家庭成员的当日清单、库存与统计，用于断网查看。离线不能打卡或修改。退出登录将清除此设备上的副本。</p>
    <p class="muted">请只在私人设备开启。关闭标签页后可能需联网重新登录。当前${allowed?'已开启':'未开启'}。</p>`,ui.user?()=>{
      if(allowed){localStorage.removeItem(cacheKey());localStorage.removeItem('yb.allow.'+ui.user.id)}
      else{localStorage.setItem('yb.allow.'+ui.user.id,'yes');if(ui.data.date===ui.data.today)remember(ui.data)}
      $('#dialog').close();say(allowed?'已删除本机副本':'已允许离线查看');
    }:null,allowed?'关闭并清除副本':'在此设备开启');
}
